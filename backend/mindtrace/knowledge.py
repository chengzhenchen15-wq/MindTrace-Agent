"""错因知识库与检索。

检索算法：
1. 中文没有空格，这里采用「汉字二元组 + 英文单词」的轻量分词（无需 jieba 等第三方依赖）；
2. 用 BM25（k1=1.5, b=0.75）对 8 条错因条目打分，得到与提问字面相关的候选；
3. 再叠加“证据词覆盖度”：命中知识库预先标注的判据词才计分，且否定句（“不是过拟合”）不计分。

这样设计的原因：BM25 只解决“像不像”，而诊断需要“有没有说出判据”。
把两者线性加权后，模型既能召回改写表述，又不会因为几个常见词就下结论。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import config
from .guard import is_negated
from .models import EvidenceSpan, SourceRef

_CJK = r"\u4e00-\u9fff"
_TOKEN_RE = re.compile(rf"[A-Za-z][A-Za-z0-9_\-]+|[{_CJK}]+|\d+(?:\.\d+)?%?")


def tokenize(text: str) -> list[str]:
    """汉字二元组 + 英文/数字整体，作为 BM25 的检索词。"""
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(text):
        piece = match.group(0)
        if re.match(rf"[{_CJK}]", piece):
            if len(piece) == 1:
                tokens.append(piece)
            else:
                tokens.extend(piece[i:i + 2] for i in range(len(piece) - 1))
        else:
            tokens.append(piece.lower())
    return tokens


@dataclass
class Cue:
    term: str
    weight: float


@dataclass
class Concept:
    id: str
    name: str
    aliases: list[str]
    definition: str
    symptoms: list[str]
    cues: list[Cue]
    fixes: list[str]
    probe_question: str
    probe_expect: list[str]
    probe_hint: str
    sources: list[SourceRef]
    related: list[str] = field(default_factory=list)

    @property
    def search_text(self) -> str:
        parts = [self.name, self.name, " ".join(self.aliases), self.definition, " ".join(self.symptoms)]
        parts.extend(c.term for c in self.cues if c.weight >= 0.6)
        return "\n".join(parts)


@dataclass
class ScoredConcept:
    concept: Concept
    bm25: float
    bm25_norm: float
    coverage: float
    score: float
    spans: list[EvidenceSpan] = field(default_factory=list)
    matched_terms: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "concept_id": self.concept.id,
            "name": self.concept.name,
            "definition": self.concept.definition,
            "symptoms": list(self.concept.symptoms),
            "score": round(self.score, 4),
            "bm25": round(self.bm25, 4),
            "coverage": round(self.coverage, 4),
            "matched_terms": list(self.matched_terms),
            "evidence": [s.to_dict() for s in self.spans],
            "sources": [s.to_dict() for s in self.concept.sources],
            "remediation": list(self.concept.fixes),
        }


class KnowledgeBase:
    """加载 JSON 知识库，建立 BM25 索引，并提供带证据片的打分检索。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else config.KB_PATH
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.meta = raw.get("meta", {})
        self.concepts: list[Concept] = [self._parse(c) for c in raw["concepts"]]
        self.by_id: dict[str, Concept] = {c.id: c for c in self.concepts}
        self.version = str(self.meta.get("version", "kb-unknown"))
        self._digest = hashlib.sha256(self.path.read_bytes()).hexdigest()[:12]
        self._docs: list[list[str]] = [tokenize(c.search_text) for c in self.concepts]
        self._doc_len = [len(d) for d in self._docs]
        self._avgdl = sum(self._doc_len) / max(1, len(self._doc_len))
        self._df: dict[str, int] = {}
        for doc in self._docs:
            for token in set(doc):
                self._df[token] = self._df.get(token, 0) + 1
        self._n = len(self.concepts)

    # ---- 构建 ----
    @staticmethod
    def _parse(raw: dict) -> Concept:
        return Concept(
            id=raw["id"],
            name=raw["name"],
            aliases=list(raw.get("aliases", [])),
            definition=raw.get("definition", ""),
            symptoms=list(raw.get("symptoms", [])),
            cues=[Cue(c["t"], float(c["w"])) for c in raw.get("cues", [])],
            fixes=list(raw.get("fixes", [])),
            probe_question=raw.get("probe", {}).get("question", ""),
            probe_expect=list(raw.get("probe", {}).get("expect", [])),
            probe_hint=raw.get("probe", {}).get("hint", ""),
            sources=[SourceRef(s["label"], s.get("locator", ""), s.get("kind", "textbook"))
                     for s in raw.get("sources", [])],
            related=list(raw.get("related", [])),
        )

    def summary(self) -> dict:
        return {
            "version": self.version,
            "digest": self._digest,
            "count": len(self.concepts),
            "concepts": [{"id": c.id, "name": c.name, "symptoms": c.symptoms} for c in self.concepts],
        }

    # ---- BM25 ----
    def _idf(self, token: str) -> float:
        df = self._df.get(token, 0)
        return math.log(1 + (self._n - df + 0.5) / (df + 0.5))

    def _bm25(self, query_tokens: Iterable[str]) -> list[float]:
        k1, b = 1.5, 0.75
        q = list(query_tokens)
        scores = [0.0] * self._n
        for i, doc in enumerate(self._docs):
            tf: dict[str, int] = {}
            for token in doc:
                tf[token] = tf.get(token, 0) + 1
            dl = self._doc_len[i] or 1
            for token in q:
                if token not in tf:
                    continue
                freq = tf[token]
                denom = freq + k1 * (1 - b + b * dl / self._avgdl)
                scores[i] += self._idf(token) * freq * (k1 + 1) / denom
        return scores

    # ---- 证据词匹配 ----
    @staticmethod
    def _match_cues(text: str, concept: Concept) -> tuple[list[EvidenceSpan], list[str], float]:
        spans: list[EvidenceSpan] = []
        matched: list[str] = []
        weight = 0.0
        lowered = text.lower()
        occupied: list[tuple[int, int]] = []
        for cue in concept.cues:
            needle = cue.term.lower()
            start = 0
            best: tuple[int, int] | None = None
            while True:
                pos = lowered.find(needle, start)
                if pos < 0:
                    break
                if not is_negated(text, pos):
                    if best is None:
                        best = (pos, pos + len(cue.term))
                    if len(spans) < config.MAX_EVIDENCE_SPANS and not any(
                        s <= pos < e or s < pos + len(needle) <= e for s, e in occupied
                    ):
                        spans.append(EvidenceSpan(cue.term, pos, pos + len(cue.term),
                                                  text[pos:pos + len(cue.term)], cue.weight))
                        occupied.append((pos, pos + len(cue.term)))
                    break
                start = pos + len(needle)
            if best is not None:
                matched.append(cue.term)
                weight += cue.weight
        coverage = min(1.0, weight / config.COVERAGE_SATURATION)
        return spans, matched, coverage

    # ---- 对外接口 ----
    def score(self, text: str) -> list[ScoredConcept]:
        tokens = tokenize(text)
        bm25 = self._bm25(tokens)
        peak = max(bm25) if bm25 else 0.0
        results: list[ScoredConcept] = []
        for i, concept in enumerate(self.concepts):
            spans, matched, coverage = self._match_cues(text, concept)
            bm25_norm = (bm25[i] / peak) if peak > 0 else 0.0
            total = config.BM25_WEIGHT * bm25_norm + config.COVERAGE_WEIGHT * coverage
            # 没有任何判据词命中时，该条目不具备诊断资格：
            # 仅靠字面相似（如回答里出现“训练”）不足以指向某个错因。
            if coverage <= 0:
                total = 0.0
            results.append(ScoredConcept(concept, bm25[i], bm25_norm, coverage, total, spans, matched))
        results.sort(key=lambda r: r.score, reverse=True)
        return results

    def search(self, query: str, k: int = config.TOP_K) -> list[ScoredConcept]:
        return self.score(query)[:max(1, min(k, len(self.concepts)))]

    def concept(self, concept_id: str) -> Concept:
        if concept_id not in self.by_id:
            raise KeyError(f"未知知识条目：{concept_id}")
        return self.by_id[concept_id]

    # ---- 工具函数：把知识条目渲染成可读文本（供 CLI/日志使用）----
    @staticmethod
    def render_sources(concept: Concept) -> str:
        return "；".join(f"{s.label}（{s.locator}）" for s in concept.sources)
