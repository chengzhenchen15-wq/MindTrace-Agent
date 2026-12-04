"""HTTP API 单元测试：起一个真实端口，验证接口契约与错误处理。"""
from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from mindtrace.server import Server


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="mt-api-"))
        cls.server = Server(host="127.0.0.1", port=0, data_dir=cls.tmp)
        cls.server.start_background()
        cls.base = cls.server.url

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def _get(self, path: str) -> tuple[int, dict]:
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health(self):
        status, payload = self._get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["kb"]["count"], 8)
        self.assertFalse(payload["llm"]["enabled"])

    def test_static_index(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as resp:
            body = resp.read().decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertIn("MindTrace", body)

    def test_answer_endpoint(self):
        status, payload = self._post("/api/answer", {
            "student_id": "S01",
            "answer": "这是过拟合，训练集 99% 验证集 78%，模型记住了噪声。"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["state"], "done")
        self.assertEqual(payload["diagnosis"]["concept_id"], "overfitting")
        self.assertTrue(payload["evidence_id"].startswith("E"))

    def test_answer_missing_student(self):
        status, payload = self._post("/api/answer", {"answer": "这是过拟合。"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "MISSING_FIELD")

    def test_probe_flow(self):
        _, first = self._post("/api/answer", {
            "student_id": "S02", "answer": "应该重复五次，比较均值和标准差再下结论。"})
        self.assertEqual(first["state"], "need_probe")
        status, second = self._post("/api/probe", {
            "session_id": first["session_id"],
            "answer": "要报告多次实验的均值与标准差，差异需要和波动范围比较，必要时做显著性检验。"})
        self.assertEqual(status, 200)
        self.assertEqual(second["state"], "done")
        self.assertIn(second["probe_grade"]["grade"], ("mastered", "partial"))

    def test_probe_unknown_session(self):
        status, payload = self._post("/api/probe", {"session_id": "S-none", "answer": "回答"})
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "SESSION_NOT_FOUND")

    def test_evidence_list_and_detail(self):
        _, created = self._post("/api/answer", {
            "student_id": "S03", "answer": "数据泄漏了，预处理用了全部数据算均值。"})
        evidence_id = created["evidence_id"]
        _, listing = self._get("/api/evidence?limit=10")
        self.assertTrue(any(item["evidence_id"] == evidence_id for item in listing["items"]))
        status, detail = self._get(f"/api/evidence/{evidence_id}")
        self.assertEqual(status, 200)
        self.assertIn("trace", detail["item"])

    def test_review_endpoint(self):
        _, created = self._post("/api/answer", {
            "student_id": "S04", "answer": "类别不平衡，正负样本比例 95 比 5。"})
        evidence_id = created["evidence_id"]
        status, payload = self._post("/api/review", {
            "evidence_id": evidence_id, "status": "approved", "note": "证据充分"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["review"]["status"], "approved")
        _, summary = self._get("/api/teacher/summary")
        self.assertGreaterEqual(summary["total"], 1)

    def test_review_bad_status(self):
        status, payload = self._post("/api/review", {
            "evidence_id": "E404", "status": "approved"})
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "NOT_FOUND")

    def test_unknown_api(self):
        status, payload = self._get("/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])

    def test_bad_json_body(self):
        request = urllib.request.Request(
            self.base + "/api/answer", data=b"{not json",
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(request, timeout=5)
            self.fail("应当返回 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            body = json.loads(exc.read().decode("utf-8"))
            self.assertEqual(body["error"]["code"], "BAD_REQUEST")

    def test_request_log_written(self):
        self._get("/api/health")
        log = self.tmp / "requests.log"
        self.assertTrue(log.exists())
        self.assertIn("/api/health", log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
