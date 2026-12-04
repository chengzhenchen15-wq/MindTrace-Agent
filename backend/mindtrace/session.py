"""会话存储：支持“先追问、再作答”的两轮交互。

一次会话落一个 JSON 文件，服务重启后仍可继续追问，
同时避免把学生回答只放在进程内存里（否则无法复现轨迹）。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

from . import config


class SessionStore:
    def __init__(self, base_dir: str | Path | None = None):
        root = Path(base_dir) if base_dir else config.DATA_DIR
        self.dir = root / config.SESSION_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def new_id(self) -> str:
        return "S" + uuid.uuid4().hex[:12]

    def _path(self, session_id: str) -> Path:
        safe = "".join(ch for ch in session_id if ch.isalnum())
        return self.dir / f"{safe}.json"

    def create(self, record: dict) -> str:
        session_id = record.get("session_id") or self.new_id()
        record["session_id"] = session_id
        record["updated_at"] = time.time()
        self._write(session_id, record)
        return session_id

    def get(self, session_id: str) -> dict | None:
        path = self._path(session_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def update(self, session_id: str, patch: dict) -> dict | None:
        record = self.get(session_id)
        if record is None:
            return None
        record.update(patch)
        self._write(session_id, record)
        return record

    def _write(self, session_id: str, record: dict) -> None:
        path = self._path(session_id)
        tmp = path.with_suffix(".tmp")
        with self._lock:
            tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)

    def purge_expired(self, ttl: int = config.SESSION_TTL_SECONDS) -> int:
        cutoff = time.time() - ttl
        removed = 0
        for path in self.dir.glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed
