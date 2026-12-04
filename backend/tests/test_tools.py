"""工具层单元测试：Schema 校验、分派、错误码与真实执行结果。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mindtrace.knowledge import KnowledgeBase
from mindtrace.memory import ProfileStore
from mindtrace.tools import ToolRegistry, build_registry, validate


class ToolsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kb = KnowledgeBase()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mt-tools-"))
        self.registry = build_registry(self.kb, ProfileStore(self.tmp))

    def test_seven_tools_with_object_schema(self):
        specs = self.registry.specs()
        self.assertEqual(len(specs), 7)
        for spec in specs:
            with self.subTest(tool=spec["name"]):
                self.assertEqual(spec["schema"]["type"], "object")
                self.assertTrue(spec["description"])
                json.dumps(spec)  # schema 必须可序列化，才能交给模型

    def test_unknown_tool(self):
        outcome = self.registry.invoke("no_such_tool", {})
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.error["code"], "NO_SUCH_TOOL")

    def test_missing_required_arg(self):
        outcome = self.registry.invoke("kb_search", {})
        self.assertEqual(outcome.error["code"], "MISSING_ARG")

    def test_unknown_arg_rejected(self):
        outcome = self.registry.invoke("kb_search", {"query": "过拟合", "extra": 1})
        self.assertEqual(outcome.error["code"], "UNKNOWN_ARG")

    def test_bad_type(self):
        outcome = self.registry.invoke("kb_search", {"query": 123})
        self.assertEqual(outcome.error["code"], "BAD_ARG_TYPE")

    def test_bad_enum(self):
        outcome = self.registry.invoke("make_study_plan",
                                       {"concept_id": "overfitting", "grade": "excellent"})
        self.assertEqual(outcome.error["code"], "BAD_ARG_ENUM")

    def test_range_validation(self):
        outcome = self.registry.invoke("kb_search", {"query": "过拟合", "k": 99})
        self.assertEqual(outcome.error["code"], "ARG_OUT_OF_RANGE")

    def test_kb_search_returns_sources(self):
        outcome = self.registry.invoke("kb_search", {"query": "训练集 99 验证集 78，过拟合", "k": 2})
        self.assertTrue(outcome.ok)
        self.assertGreater(len(outcome.data["hits"]), 0)
        self.assertEqual(outcome.data["hits"][0]["concept_id"], "overfitting")
        self.assertTrue(outcome.data["kb_version"])

    def test_grade_probe_mastered(self):
        answer = ("验证集反复用来调参就不再独立，应该用嵌套交叉验证或单独留出测试集，"
                  "并且记录调参次数，最后只评估一次。")
        outcome = self.registry.invoke("grade_probe_answer",
                                       {"concept_id": "overfitting", "answer": answer})
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.data["grade"], "mastered")

    def test_grade_probe_miss(self):
        outcome = self.registry.invoke("grade_probe_answer",
                                       {"concept_id": "overfitting", "answer": "不知道"})
        self.assertEqual(outcome.data["grade"], "miss")

    def test_plan_has_three_steps(self):
        outcome = self.registry.invoke("make_study_plan",
                                       {"concept_id": "class_imbalance", "grade": "partial"})
        self.assertTrue(outcome.ok)
        self.assertEqual(len(outcome.data["steps"]), 3)
        self.assertTrue(outcome.data["success_criteria"])

    def test_profile_roundtrip(self):
        self.registry.invoke("update_profile", {"student_id": "S9", "concept_id": "overfitting",
                                               "outcome": "diagnosed", "evidence_id": "E1"})
        profile = self.registry.invoke("read_profile", {"student_id": "S9"}).data
        self.assertEqual(profile["student_id"], "S9")
        self.assertEqual(profile["concept_stats"]["overfitting"]["attempts"], 1)
        self.assertEqual(profile["evidence_count"], 1)

    def test_validate_rejects_non_object(self):
        with self.assertRaises(Exception):
            validate({"type": "object", "properties": {}}, ["not", "a", "dict"])

    def test_outcome_measures_time(self):
        outcome = self.registry.invoke("kb_search", {"query": "过拟合"})
        self.assertGreaterEqual(outcome.elapsed_ms, 0)
        self.assertEqual(outcome.args["query"], "过拟合")


if __name__ == "__main__":
    unittest.main()
