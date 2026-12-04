"""持久化：学习档案、证据记录与教师复核。

所有写操作都是“追加写 JSONL + 临时文件原子替换”，不依赖数据库，
便于课程设计在任意机器上复现；同时保留完整证据链（content hash 用于防篡改校验）。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class ProfileStore:
    """每个学生一份 JSON 档案：概念命中统计、当前水平、最近证据。"""

    def __init__(self, base_dir: str | Path | None = None):
        root = Path(base_dir) if base_dir else config.DATA_DIR
        self.dir = root / config.PROFILE_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, student_id: str) -> Path:
        safe = "".join(ch for ch in student_id if ch.isalnum() or ch in "-_") or "unknown"
        return self.dir / f"{safe}.json"

    @staticmethod
    def empty(student_id: str) -> dict:
        return {
            "student_id": student_id,
            "level": "beginner",
            "concept_stats": {},
            "evidence_count": 0,
            "recent": [],
            "updated_at": now_iso(),
        }

    def get(self, student_id: str) -> dict:
        path = self._path(student_id)
        if not path.exists():
            return self.empty(student_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return self.empty(student_id)
        data.setdefault("concept_stats", {})
        data.setdefault("recent", [])
        return data

    def record(self, student_id: str, concept_id: str | None, outcome: str,
               evidence_id: str | None = None) -> dict:
        """把一次诊断/追问结果写入档案，返回更新后的档案。"""
        with self._lock:
            profile = self.get(student_id)
            stats = profile["concept_stats"]
            if concept_id:
                item = stats.setdefault(concept_id, {"attempts": 0, "hits": 0, "last_outcome": ""})
                item["attempts"] += 1
                if outcome in ("diagnosed", "probe_mastered", "probe_partial"):
                    item["hits"] += 1
                item["last_outcome"] = outcome
                item["last_seen"] = now_iso()
            profile["evidence_count"] = int(profile.get("evidence_count", 0)) + 1
            recent = profile.get("recent", [])
            recent.insert(0, {"evidence_id": evidence_id, "concept_id": concept_id,
                              "outcome": outcome, "at": now_iso()})
            profile["recent"] = recent[:10]
            mastered = sum(1 for s in stats.values() if s.get("hits", 0) >= 2)
            profile["level"] = "beginner" if mastered == 0 else ("intermediate" if mastered < 3 else "advanced")
            profile["updated_at"] = now_iso()
            _atomic_write(self._path(student_id), json.dumps(profile, ensure_ascii=False, indent=2))
            return profile


class EvidenceStore:
    """证据记录：一次诊断一条，含轨迹哈希；教师复核单独追加。"""

    def __init__(self, base_dir: str | Path | None = None):
        root = Path(base_dir) if base_dir else config.DATA_DIR
        self.root = root
        self.path = root / config.EVIDENCE_FILE
        self.review_path = root / config.REVIEW_FILE
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    # ---- 读写 ----
    @staticmethod
    def new_id() -> str:
        return f"E{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"

    @staticmethod
    def trace_hash(payload: dict) -> str:
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    # 参与哈希的字段：顺序固定，便于复核时用同一规则重算
    HASH_FIELDS = ("task_id", "student_id", "answer", "state", "diagnosis",
                   "probe", "probe_grade", "plan", "trace")

    @staticmethod
    def compute_record_hash(record: dict) -> str:
        """按落盘字段重算哈希，用于核验证据是否被改动。"""
        payload = {key: record.get(key) for key in EvidenceStore.HASH_FIELDS}
        return EvidenceStore.trace_hash(payload)

    def append(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def _iter(self) -> list[dict]:
        if not self.path.exists():
            return []
        rows: list[dict] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # 容忍进程中断导致的半行
        return rows

    def list(self, limit: int = 50, student_id: str | None = None) -> list[dict]:
        rows = self._iter()
        if student_id:
            rows = [r for r in rows if r.get("student_id") == student_id]
        rows.sort(key=lambda r: r.get("created_at", ""), reverse=True)
        return rows[: max(1, min(limit, 200))]

    def get(self, evidence_id: str) -> dict | None:
        for row in self._iter():
            if row.get("evidence_id") == evidence_id:
                return row
        return None

    # ---- 教师复核 ----
    def reviews(self) -> dict[str, dict]:
        if not self.review_path.exists():
            return {}
        out: dict[str, dict] = {}
        for line in self.review_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            out[row["evidence_id"]] = row
        return out

    def review(self, evidence_id: str, status: str, note: str = "",
               reviewer: str = "teacher") -> dict:
        if status not in ("approved", "flagged", "pending"):
            raise ValueError("status 只能是 approved / flagged / pending")
        record = {"evidence_id": evidence_id, "status": status, "note": note,
                  "reviewer": reviewer, "reviewed_at": now_iso()}
        with self._lock:
            with self.review_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    # ---- 教师视图汇总 ----
    def teacher_summary(self, student_id: str | None = None) -> dict:
        rows = self.list(limit=200, student_id=student_id)
        reviews = self.reviews()
        by_concept: dict[str, int] = {}
        by_state: dict[str, int] = {}
        latencies: list[int] = []
        grounded = 0
        for row in rows:
            state = row.get("state", "unknown")
            by_state[state] = by_state.get(state, 0) + 1
            cid = (row.get("diagnosis") or {}).get("concept_id") or "none"
            by_concept[cid] = by_concept.get(cid, 0) + 1
            latencies.append(int(row.get("latency_ms", 0)))
            if (row.get("diagnosis") or {}).get("grounded"):
                grounded += 1
        for row in rows:
            review = reviews.get(row.get("evidence_id"), {})
            row["review"] = review or {"status": "pending"}
        latencies.sort()

        def pct(p: float) -> int:
            if not latencies:
                return 0
            idx = min(len(latencies) - 1, max(0, int(round(p * (len(latencies) - 1)))))
            return latencies[idx]

        return {
            "total": len(rows),
            "by_state": by_state,
            "by_concept": dict(sorted(by_concept.items(), key=lambda kv: -kv[1])),
            "grounded_rate": round(grounded / len(rows), 3) if rows else 0.0,
            "latency_ms": {"p50": pct(0.5), "p95": pct(0.95), "max": max(latencies) if latencies else 0},
            "pending_review": sum(1 for r in rows if not reviews.get(r.get("evidence_id"))),
            "flagged": sum(1 for v in reviews.values() if v.get("status") == "flagged"),
            "items": rows,
        }
