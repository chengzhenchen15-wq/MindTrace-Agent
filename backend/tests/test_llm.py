"""模型适配层测试：默认关闭时不发请求；用本地 stub 服务验证请求格式与失败回退。"""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mindtrace import config
from mindtrace.llm import LLMClient


class _Stub(BaseHTTPRequestHandler):
    last_request: dict = {}
    status: int = 200
    content: str = "改写后的追问"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length))
        type(self).last_request = {"body": body, "auth": self.headers.get("Authorization")}
        if type(self).status != 200:
            self.send_response(type(self).status)
            self.end_headers()
            return
        payload = {"choices": [{"message": {"content": type(self).content}}]}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args) -> None:
        return


class LLMTest(unittest.TestCase):
    def setUp(self):
        self._flag = config.LLM_ENABLED
        self._stub = _Stub
        _Stub.status = 200
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        config.LLM_ENABLED = self._flag
        self.httpd.shutdown()
        self.httpd.server_close()

    def test_disabled_by_default_makes_no_request(self):
        config.LLM_ENABLED = False
        client = LLMClient(base_url="http://127.0.0.1:1/v1", api_key="k", model="m")
        self.assertFalse(client.enabled)
        self.assertIsNone(client.complete([{"role": "user", "content": "hi"}]))
        self.assertIsNone(client.polish_probe("过拟合", "问题"))
        self.assertFalse(client.status()["enabled"])

    def test_enabled_calls_stub_with_auth(self):
        config.LLM_ENABLED = True
        client = LLMClient(base_url=f"http://127.0.0.1:{self.port}/v1",
                           api_key="test-key", model="stub-model")
        self.assertTrue(client.enabled)
        text = client.complete([{"role": "user", "content": "你好"}])
        self.assertEqual(text, "改写后的追问")
        self.assertEqual(_Stub.last_request["auth"], "Bearer test-key")
        self.assertEqual(_Stub.last_request["body"]["model"], "stub-model")
        self.assertIn("messages", _Stub.last_request["body"])

    def test_server_error_returns_none(self):
        _Stub.status = 500
        config.LLM_ENABLED = True
        client = LLMClient(base_url=f"http://127.0.0.1:{self.port}/v1", api_key="k", model="m")
        self.assertIsNone(client.complete([{"role": "user", "content": "你好"}]))

    def test_polish_probe_uses_stub(self):
        config.LLM_ENABLED = True
        client = LLMClient(base_url=f"http://127.0.0.1:{self.port}/v1", api_key="k", model="m")
        self.assertEqual(client.polish_probe("过拟合", "你会怎样验证？"), "改写后的追问")


if __name__ == "__main__":
    unittest.main()
