"""HTTP 服务层：标准库 http.server，不引入任何第三方框架。

设计说明：
- 只绑定 127.0.0.1，默认端口 8765，避免把未鉴权的本地服务暴露到局域网；
- 请求体上限 64KB、JSON 解析失败返回 400、未知路由返回 404；
- 每个请求记一行日志（data/requests.log），便于把“工具真的被调用了”坐实；
- 静态文件只允许读 web/ 目录内的文件，防止目录穿越。

启动：python -m mindtrace.server [--port 8765] [--data-dir D:\\path\\data]
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config
from .agent import Agent
from .llm import LLMClient
from .memory import EvidenceStore, now_iso

LOG_LOCK = threading.Lock()
MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Application:
    """把 Agent 与各存储组装成应用对象，便于测试时注入临时目录。"""

    def __init__(self, data_dir: str | Path | None = None, kb_path: str | Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else config.DATA_DIR
        config.ensure_data_dirs(self.data_dir)
        self.agent = Agent(kb_path=kb_path, data_dir=self.data_dir)
        self.evidence = self.agent.evidence
        self.llm = self.agent.llm
        self.log_path = self.data_dir / config.REQUEST_LOG

    def log(self, method: str, path: str, status: int, elapsed_ms: int) -> None:
        line = json.dumps({"at": now_iso(), "method": method, "path": path,
                           "status": status, "ms": elapsed_ms}, ensure_ascii=False)
        with LOG_LOCK:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")


def make_handler(app: Application):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MindTraceAgent/1.0"
        sys_version = ""

        # ---- 基础输出 ----
        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, payload: dict) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       MIME[".json"])

        def _error(self, status: int, code: str, message: str) -> None:
            self._json(status, {"ok": False, "error": {"code": code, "message": message}})

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError("请求体为空")
            if length > config.MAX_BODY_BYTES:
                raise OverflowError("请求体过大")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return data

        # ---- 路由 ----
        def do_GET(self) -> None:  # noqa: N802
            started = time.perf_counter()
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            status = 200
            try:
                if path.startswith("/api/"):
                    payload, status = self._api_get(path, parse_qs(parsed.query))
                    self._json(status, payload)
                else:
                    status = self._static(path)
            except Exception as exc:  # 兜底：服务端异常不泄露栈信息
                status = 500
                self._error(500, "INTERNAL", f"服务端异常：{type(exc).__name__}")
            finally:
                app.log("GET", self.path, status, int((time.perf_counter() - started) * 1000))

        def do_POST(self) -> None:  # noqa: N802
            started = time.perf_counter()
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            status = 200
            try:
                payload, status = self._api_post(path)
                self._json(status, payload)
            except OverflowError as exc:
                status = 413
                self._error(413, "BODY_TOO_LARGE", str(exc))
            except (ValueError, json.JSONDecodeError) as exc:
                status = 400
                self._error(400, "BAD_REQUEST", f"请求格式错误：{exc}")
            except Exception as exc:
                status = 500
                self._error(500, "INTERNAL", f"服务端异常：{type(exc).__name__}")
            finally:
                app.log("POST", self.path, status, int((time.perf_counter() - started) * 1000))

        # ---- API ----
        def _api_get(self, path: str, query: dict) -> tuple[dict, int]:
            if path == "/api/health":
                return {"ok": True, "version": config.AGENT_VERSION,
                        "kb": app.agent.kb.summary(), "llm": app.llm.status(),
                        "time": datetime.now().isoformat(timespec="seconds"),
                        "thresholds": {
                            "confidence": config.CONFIDENCE_THRESHOLD,
                            "margin": config.MARGIN_THRESHOLD,
                            "none": config.NONE_THRESHOLD,
                        }}, 200
            if path == "/api/kb":
                return {"ok": True, **app.agent.kb.summary()}, 200
            if path == "/api/evidence":
                limit = int((query.get("limit") or ["20"])[0])
                student = (query.get("student_id") or [None])[0]
                rows = app.evidence.list(limit=limit, student_id=student)
                reviews = app.evidence.reviews()
                items = []
                for row in rows:
                    items.append({
                        "evidence_id": row.get("evidence_id"),
                        "student_id": row.get("student_id"),
                        "created_at": row.get("created_at"),
                        "state": row.get("state"),
                        "answer": row.get("answer"),
                        "diagnosis": {k: v for k, v in (row.get("diagnosis") or {}).items()
                                      if k != "candidates"},
                        "probe_grade": row.get("probe_grade"),
                        "trace_hash": row.get("trace_hash"),
                        "latency_ms": row.get("latency_ms"),
                        "review": reviews.get(row.get("evidence_id"), {"status": "pending"}),
                    })
                return {"ok": True, "items": items, "total": len(items)}, 200
            if path.startswith("/api/evidence/"):
                evidence_id = path.rsplit("/", 1)[-1]
                record = app.evidence.get(evidence_id)
                if record is None:
                    return {"ok": False, "error": {"code": "NOT_FOUND", "message": "证据不存在"}}, 404
                return {"ok": True, "item": record}, 200
            if path == "/api/teacher/summary":
                return {"ok": True, **app.evidence.teacher_summary()}, 200
            return {"ok": False, "error": {"code": "NOT_FOUND", "message": "未知接口"}}, 404

        def _api_post(self, path: str) -> tuple[dict, int]:
            data = self._read_json()
            if path == "/api/answer":
                student_id = str(data.get("student_id") or "").strip()
                answer = str(data.get("answer") or "")
                if not student_id:
                    return {"ok": False, "error": {"code": "MISSING_FIELD",
                                                   "message": "请提供 student_id"}}, 400
                result = app.agent.run(student_id, answer)
                payload = {"ok": True, **result.to_dict()}
                return payload, 200 if result.state != "rejected" else 200
            if path == "/api/probe":
                session_id = str(data.get("session_id") or "").strip()
                answer = str(data.get("answer") or "")
                if not session_id:
                    return {"ok": False, "error": {"code": "MISSING_FIELD",
                                                   "message": "请提供 session_id"}}, 400
                try:
                    result = app.agent.continue_session(session_id, answer)
                except KeyError:
                    return {"ok": False, "error": {"code": "SESSION_NOT_FOUND",
                                                   "message": "会话不存在或已过期，请重新提交回答"}}, 404
                return {"ok": True, **result.to_dict()}, 200
            if path == "/api/review":
                evidence_id = str(data.get("evidence_id") or "").strip()
                status = str(data.get("status") or "pending")
                if not evidence_id:
                    return {"ok": False, "error": {"code": "MISSING_FIELD",
                                                   "message": "请提供 evidence_id"}}, 400
                if app.evidence.get(evidence_id) is None:
                    return {"ok": False, "error": {"code": "NOT_FOUND", "message": "证据不存在"}}, 404
                try:
                    record = app.evidence.review(evidence_id, status, str(data.get("note") or ""))
                except ValueError as exc:
                    return {"ok": False, "error": {"code": "BAD_STATUS", "message": str(exc)}}, 400
                return {"ok": True, "review": record}, 200
            return {"ok": False, "error": {"code": "NOT_FOUND", "message": "未知接口"}}, 404

        # ---- 静态文件 ----
        def _static(self, path: str) -> int:
            rel = "index.html" if path == "/" else path.lstrip("/")
            target = (config.WEB_DIR / rel).resolve()
            try:
                target.relative_to(config.WEB_DIR.resolve())
            except ValueError:
                self._error(403, "FORBIDDEN", "路径不合法")
                return 403
            if not target.is_file():
                self._error(404, "NOT_FOUND", "文件不存在")
                return 404
            body = target.read_bytes()
            self._send(200, body, MIME.get(target.suffix.lower(), "application/octet-stream"))
            return 200

        def log_message(self, fmt: str, *args) -> None:  # 关闭 stderr 噪声，改写入请求日志
            return

    return Handler


class Server:
    def __init__(self, host: str = config.HTTP_HOST, port: int = config.HTTP_PORT,
                 data_dir: str | Path | None = None, kb_path: str | Path | None = None):
        self.app = Application(data_dir=data_dir, kb_path=kb_path)
        self.httpd = ThreadingHTTPServer((host, port), make_handler(self.app))
        self.host, self.port = host, self.httpd.server_port
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def serve_forever(self) -> None:
        print(f"MindTrace-Agent 已启动：{self.url}  （Ctrl+C 停止）")
        print(f"数据目录：{self.app.data_dir}")
        try:
            self.httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n已停止。")
        finally:
            self.httpd.server_close()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="MindTrace-Agent 本地服务")
    parser.add_argument("--host", default=config.HTTP_HOST)
    parser.add_argument("--port", type=int, default=config.HTTP_PORT)
    parser.add_argument("--data-dir", default=str(config.DATA_DIR))
    parser.add_argument("--kb", default=str(config.KB_PATH))
    args = parser.parse_args()
    server = Server(args.host, args.port, args.data_dir, args.kb)
    print(json.dumps({"kb": server.app.agent.kb.summary()["version"],
                      "llm": server.app.llm.status()}, ensure_ascii=False))
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
