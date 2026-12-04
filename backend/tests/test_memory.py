"""持久化单元测试：学习档案、证据追加、教师复核与汇总。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mindtrace.memory import EvidenceStore, ProfileStore


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mt-mem-"))

    def test_default_profile(self):
        profile = ProfileStore(self.tmp).get("S01")
        self.assertEqual(profile["student_id"], "S01")
        self.assertEqual(profile["level"], "beginner")
        self.assertEqual(profile["evidence_count"], 0)

    def test_profile_level_up_after_two_hits(self):
        store = ProfileStore(self.tmp)
        store.record("S01", "overfitting", "diagnosed", "E1")
        store.record("S01", "overfitting", "probe_mastered", "E2")
        profile = store.get("S01")
        self.assertEqual(profile["concept_stats"]["overfitting"]["attempts"], 2)
        self.assertEqual(profile["concept_stats"]["overfitting"]["hits"], 2)
        self.assertEqual(profile["level"], "intermediate")
        self.assertEqual(len(profile["recent"]), 2)

    def test_evidence_append_and_get(self):
        store = EvidenceStore(self.tmp)
        record = {"evidence_id": "E1", "task_id": "T1", "student_id": "S01",
                  "created_at": "2026-12-04T10:00:00+08:00", "state": "done",
                  "answer": "x", "diagnosis": {"concept_id": "overfitting", "grounded": True},
                  "trace": [], "latency_ms": 12, "trace_hash": "abc"}
        store.append(record)
        self.assertEqual(store.get("E1")["student_id"], "S01")
        self.assertEqual(len(store.list()), 1)
        self.assertIsNone(store.get("E404"))

    def test_review_and_summary(self):
        store = EvidenceStore(self.tmp)
        for i in range(2):
            store.append({"evidence_id": f"E{i}", "task_id": f"T{i}", "student_id": "S01",
                          "created_at": f"2026-12-0{i + 1}T10:00:00+08:00", "state": "done",
                          "answer": "x", "diagnosis": {"concept_id": "overfitting", "grounded": True},
                          "latency_ms": 10, "trace_hash": "h"})
        store.review("E0", "approved", "证据完整")
        summary = store.teacher_summary()
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["grounded_rate"], 1.0)
        self.assertEqual(summary["pending_review"], 1)
        self.assertEqual(summary["by_concept"]["overfitting"], 2)
        self.assertEqual(summary["by_state"]["done"], 2)

    def test_invalid_review_status_rejected(self):
        store = EvidenceStore(self.tmp)
        with self.assertRaises(ValueError):
            store.review("E1", "maybe")

    def test_corrupt_line_is_tolerated(self):
        store = EvidenceStore(self.tmp)
        store.append({"evidence_id": "E1", "student_id": "S01", "created_at": "2026-12-04",
                      "state": "done", "diagnosis": {}, "latency_ms": 1})
        with store.path.open("a", encoding="utf-8") as fh:
            fh.write("{半行中断的 JSON\n")
        rows = store.list()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["evidence_id"], "E1")

    def test_evidence_file_is_jsonl(self):
        store = EvidenceStore(self.tmp)
        store.append({"evidence_id": "E1", "student_id": "S01", "state": "done"})
        lines = store.path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("E1", json.loads(lines[0])["evidence_id"])


if __name__ == "__main__":
    unittest.main()
