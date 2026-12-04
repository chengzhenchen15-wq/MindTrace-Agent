"""诊断结果的确定性校验。

把“能不能下结论”拆成四项显式检查，任何一项不通过都转成追问，
避免把一次 BM25 巧合命中当成诊断结论。这是本 Agent 与“关键词脚本”的主要区别之一。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import config
from .models import Diagnosis


@dataclass
class Check:
    name: str
    label: str
    passed: bool
    value: float | int | None
    threshold: float | int | None
    note: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "label": self.label, "passed": self.passed,
                "value": self.value, "threshold": self.threshold, "note": self.note}


@dataclass
class VerifyResult:
    ok: bool
    checks: list[Check] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "checks": [c.to_dict() for c in self.checks],
                "reasons": list(self.reasons)}


def verify(diagnosis: Diagnosis) -> VerifyResult:
    """四项检查：给出了概念、有原文证据、置信度达标、与第二名有差距。"""
    checks = [
        Check("concept_present", "识别出错因概念", diagnosis.concept_id is not None,
              None, None, "未命中任何错因条目" if diagnosis.concept_id is None else ""),
        Check("evidence_grounded", "证据来自学生原文", diagnosis.grounded,
              len(diagnosis.evidence), 1, "诊断必须能指回原句，否则不下结论"),
        Check("confidence", "置信度达到阈值", diagnosis.confidence >= config.CONFIDENCE_THRESHOLD,
              round(diagnosis.confidence, 3), config.CONFIDENCE_THRESHOLD,
              "低于阈值说明判据词不足"),
        Check("margin", "与次优候选存在差距", diagnosis.margin >= config.MARGIN_THRESHOLD,
              round(diagnosis.margin, 3), config.MARGIN_THRESHOLD,
              "差距过小说明回答可同时指向多个错因"),
    ]
    reasons = [f"{c.label}未通过（{c.value} vs {c.threshold}）" for c in checks if not c.passed]
    return VerifyResult(all(c.passed for c in checks), checks, reasons)
