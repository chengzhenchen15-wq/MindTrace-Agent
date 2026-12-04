"""领域数据模型。

原则：Agent 的每一步都落成结构化对象，而不是一段自然语言描述。
这样轨迹（trace）既能被前端渲染，也能被单元测试和评测脚本断言。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def _clean(value: Any) -> Any:
    """把 dataclass 递归转成可 JSON 序列化的结构。"""
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    return value


@dataclass
class SourceRef:
    """知识来源：label 是人读的文献标注，locator 是具体章节/页码，kind 区分类型。"""

    label: str
    locator: str
    kind: str = "textbook"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class EvidenceSpan:
    """学生原话中的证据片段，带字符区间，前端可直接高亮。"""

    term: str
    start: int
    end: int
    text: str
    weight: float = 1.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TraceStep:
    """Agent 轨迹的一步。phase 取 INTAKE/PLAN/ACT/OBSERVE/VERIFY/RESPOND 等。"""

    seq: int
    phase: str
    title: str
    detail: str = ""
    tool: str | None = None
    args: dict | None = None
    result: dict | None = None
    sources: list[str] = field(default_factory=list)
    t_ms: int = 0

    def to_dict(self) -> dict:
        data = asdict(self)
        data["args"] = _clean(self.args) if self.args else None
        data["result"] = _clean(self.result) if self.result else None
        return data


@dataclass
class GuardVerdict:
    allowed: bool
    code: str
    message: str
    text: str = ""
    redactions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Diagnosis:
    concept_id: str | None
    concept_name: str
    confidence: float
    margin: float
    definition: str = ""
    evidence: list[EvidenceSpan] = field(default_factory=list)
    sources: list[SourceRef] = field(default_factory=list)
    remediation: list[str] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)

    @property
    def grounded(self) -> bool:
        return bool(self.evidence)

    def to_dict(self) -> dict:
        return {
            "concept_id": self.concept_id,
            "concept_name": self.concept_name,
            "confidence": round(self.confidence, 3),
            "margin": round(self.margin, 3),
            "definition": self.definition,
            "evidence": [e.to_dict() for e in self.evidence],
            "sources": [s.to_dict() for s in self.sources],
            "remediation": list(self.remediation),
            "candidates": _clean(self.candidates),
            "grounded": self.grounded,
        }


@dataclass
class Probe:
    concept_id: str
    question: str
    expect: list[str] = field(default_factory=list)
    hint: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PlanStep:
    title: str
    action: str
    check: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StudyPlan:
    concept_id: str
    concept_name: str
    steps: list[PlanStep] = field(default_factory=list)
    success_criteria: str = ""

    def to_dict(self) -> dict:
        return {
            "concept_id": self.concept_id,
            "concept_name": self.concept_name,
            "steps": [s.to_dict() for s in self.steps],
            "success_criteria": self.success_criteria,
        }


@dataclass
class ProbeGrade:
    concept_id: str
    grade: str            # mastered / partial / miss
    coverage: float
    matched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    feedback: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AgentResult:
    task_id: str
    session_id: str
    student_id: str
    state: str                     # rejected / need_probe / done
    diagnosis: Diagnosis | None
    probe: Probe | None
    plan: StudyPlan | None
    probe_grade: ProbeGrade | None
    trace: list[TraceStep]
    evidence_id: str | None
    trace_hash: str
    latency_ms: int
    created_at: str
    guard: GuardVerdict | None = None
    reply: str = ""
    kb_version: str = ""
    agent_version: str = "1.0.0"

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "session_id": self.session_id,
            "student_id": self.student_id,
            "state": self.state,
            "diagnosis": self.diagnosis.to_dict() if self.diagnosis else None,
            "probe": self.probe.to_dict() if self.probe else None,
            "plan": self.plan.to_dict() if self.plan else None,
            "probe_grade": self.probe_grade.to_dict() if self.probe_grade else None,
            "trace": [s.to_dict() for s in self.trace],
            "evidence_id": self.evidence_id,
            "trace_hash": self.trace_hash,
            "latency_ms": self.latency_ms,
            "created_at": self.created_at,
            "guard": self.guard.to_dict() if self.guard else None,
            "reply": self.reply,
            "kb_version": self.kb_version,
            "agent_version": self.agent_version,
        }
