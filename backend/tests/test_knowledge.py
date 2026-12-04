"""知识库与检索单元测试。"""
from __future__ import annotations

import unittest

from mindtrace.knowledge import KnowledgeBase, tokenize


class KnowledgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kb = KnowledgeBase()

    def test_kb_has_eight_concepts(self):
        self.assertEqual(len(self.kb.concepts), 8)
        self.assertEqual(self.kb.version, "kb-1.1.0")

    def test_every_concept_has_sources_and_probe(self):
        for concept in self.kb.concepts:
            with self.subTest(concept=concept.id):
                self.assertTrue(concept.sources)
                self.assertTrue(concept.probe_question)
                self.assertGreaterEqual(len(concept.probe_expect), 3)
                self.assertTrue(concept.fixes)

    def test_tokenize_uses_cjk_bigrams(self):
        tokens = tokenize("过拟合")
        self.assertEqual(tokens, ["过拟", "拟合"])
        self.assertIn("dropout", tokenize("使用 Dropout"))

    def test_search_ranks_overfitting_first(self):
        hits = self.kb.search("模型过拟合了，训练集表现好验证集差", k=3)
        self.assertEqual(hits[0].concept.id, "overfitting")
        self.assertGreater(hits[0].score, hits[1].score)
        self.assertTrue(hits[0].spans)

    def test_negated_cue_does_not_count(self):
        hits = self.kb.search("这不是过拟合，只是数据划分有问题", k=8)
        by_id = {h.concept.id: h for h in hits}
        self.assertEqual(by_id["overfitting"].spans, [])
        self.assertEqual(by_id["overfitting"].score, 0.0)
        self.assertGreater(by_id["split_error"].score, 0.0)

    def test_no_cue_means_zero_score(self):
        hits = self.kb.search("我觉得模型有点问题，可能需要再训练一下", k=8)
        self.assertEqual(hits[0].score, 0.0)
        self.assertLess(hits[0].score, 0.30)

    def test_evidence_spans_are_bound_to_original_text(self):
        text = "我判断是过拟合，因为它记住了训练集。"
        hits = self.kb.search(text, k=1)
        for span in hits[0].spans:
            self.assertEqual(text[span.start:span.end], span.text)
            self.assertEqual(span.text, span.term)

    def test_summary_reports_digest(self):
        summary = self.kb.summary()
        self.assertEqual(len(summary["concepts"]), 8)
        self.assertEqual(len(summary["digest"]), 12)

    def test_unknown_concept_raises(self):
        with self.assertRaises(KeyError):
            self.kb.concept("not-exist")


if __name__ == "__main__":
    unittest.main()
