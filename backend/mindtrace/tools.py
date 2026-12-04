"""工具层：结构化 Tool Schema、参数校验、分派与异常处理。

设计要点（对应报告的“实现点一”）：
- 每个工具都有 JSON Schema 风格的 schema，"模型/规划器"只能通过 registry.invoke 调用；
- 参数在进入业务函数之前先校验，非法参数返回结构化错误而不是抛栈；
- 每次调用都返回 ToolOutcome（含耗时、参数、结果或错误码），由 Agent 写进轨迹。

这样“工具真的被调用了”可以由轨迹和日志证实，而不是靠自然语言声称。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import config
from .knowledge import KnowledgeBase, ScoredConcept
from .memory import ProfileStore
from .models import Diagnosis, PlanStep, Probe, ProbeGrade, SourceRef, StudyPlan


class ToolError(Exception):
    """带错误码的工具异常，便于轨迹与前端区分失败类型。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ToolOutcome:
    tool: str
    ok: bool
    data: Any = None
    error: dict | None = None
    args: dict = field(default_factory=dict)
    elapsed_ms: int = 0

    def to_dict(self) -> dict:
        return {"tool": self.tool, "ok": self.ok, "args": self.args,
                "error": self.error, "elapsed_ms": self.elapsed_ms}


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict
    handler: Callable[[dict], Any]

    def public(self) -> dict:
        return {"name": self.name, "description": self.description, "schema": self.schema}


_TYPE_MAP = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "object": dict,
    "array": list,
}


def validate(schema: dict, args: dict) -> dict:
    """极简 JSON Schema 校验：type/required/enum/minimum/maximum/minLength/maxLength。"""
    if not isinstance(args, dict):
        raise ToolError("BAD_ARGS", "参数必须是对象")
    props: dict = schema.get("properties", {})
    required = schema.get("required", [])
    for key in required:
        if key not in args:
            raise ToolError("MISSING_ARG", f"缺少必需参数：{key}")
    unknown = set(args) - set(props)
    if unknown and schema.get("additionalProperties") is False:
        raise ToolError("UNKNOWN_ARG", "存在未定义参数：" + "、".join(sorted(unknown)))
    clean: dict = {}
    for key, value in args.items():
        spec = props.get(key)
        if not spec:
            continue
        expected = spec.get("type")
        if expected and not isinstance(value, _TYPE_MAP[expected]):
            raise ToolError("BAD_ARG_TYPE", f"参数 {key} 应为 {expected}")
        if expected == "integer" and isinstance(value, bool):
            raise ToolError("BAD_ARG_TYPE", f"参数 {key} 应为 integer")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError("BAD_ARG_ENUM", f"参数 {key} 取值不在允许范围")
        if expected in ("number", "integer"):
            if "minimum" in spec and value < spec["minimum"]:
                raise ToolError("ARG_OUT_OF_RANGE", f"参数 {key} 小于下限")
            if "maximum" in spec and value > spec["maximum"]:
                raise ToolError("ARG_OUT_OF_RANGE", f"参数 {key} 大于上限")
        if expected == "string":
            if "minLength" in spec and len(value.strip()) < spec["minLength"]:
                raise ToolError("ARG_TOO_SHORT", f"参数 {key} 过短")
            if "maxLength" in spec and len(value) > spec["maxLength"]:
                raise ToolError("ARG_TOO_LONG", f"参数 {key} 过长")
        clean[key] = value
    return clean


class ToolRegistry:
    """工具注册表：schema 对外公开，invoke 负责校验、分派、计时与错误封装。"""

    def __init__(self, kb: KnowledgeBase, profiles: ProfileStore):
        self.kb = kb
        self.profiles = profiles
        self._tools: dict[str, ToolSpec] = {}
        self._register_all()

    # ---- 注册 ----
    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def specs(self) -> list[dict]:
        return [t.public() for t in self._tools.values()]

    def names(self) -> list[str]:
        return list(self._tools)

    # ---- 调用 ----
    def invoke(self, name: str, args: dict) -> ToolOutcome:
        started = time.perf_counter()
        spec = self._tools.get(name)
        if spec is None:
            return ToolOutcome(name, False, error={"code": "NO_SUCH_TOOL", "message": f"未注册工具 {name}"},
                               args=dict(args or {}),
                               elapsed_ms=int((time.perf_counter() - started) * 1000))
        try:
            clean = validate(spec.schema, args or {})
            data = spec.handler(clean)
            ok, error = True, None
        except ToolError as exc:
            data, ok, error = None, False, {"code": exc.code, "message": exc.message}
        except Exception as exc:  # 业务函数异常也不能让 Agent 崩溃
            data, ok, error = None, False, {"code": "TOOL_EXCEPTION", "message": str(exc)}
        return ToolOutcome(name, ok, data, error, dict(args or {}),
                           int((time.perf_counter() - started) * 1000))

    # ---- 工具实现 ----
    def _register_all(self) -> None:
        self.register(ToolSpec(
            name="kb_search",
            description="在错因知识库中检索与回答最相关的条目，返回带来源的候选。",
            schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "k": {"type": "integer", "minimum": 1, "maximum": 8},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            handler=self._kb_search,
        ))
        self.register(ToolSpec(
            name="diagnose_misconception",
            description="结合检索分数与证据词覆盖度给出错因判断及置信度。",
            schema={
                "type": "object",
                "properties": {"answer": {"type": "string", "minLength": 1, "maxLength": 2000}},
                "required": ["answer"],
                "additionalProperties": False,
            },
            handler=self._diagnose,
        ))
        self.register(ToolSpec(
            name="make_probe_question",
            description="当证据不足时，基于知识条目生成一个苏格拉底式追问。",
            schema={
                "type": "object",
                "properties": {"concept_id": {"type": "string", "minLength": 1}},
                "required": ["concept_id"],
                "additionalProperties": False,
            },
            handler=self._probe,
        ))
        self.register(ToolSpec(
            name="grade_probe_answer",
            description="按知识条目的评分要点给追问回答分级（mastered/partial/miss）。",
            schema={
                "type": "object",
                "properties": {
                    "concept_id": {"type": "string", "minLength": 1},
                    "answer": {"type": "string", "minLength": 1, "maxLength": 1000},
                },
                "required": ["concept_id", "answer"],
                "additionalProperties": False,
            },
            handler=self._grade,
        ))
        self.register(ToolSpec(
            name="make_study_plan",
            description="根据错因与追问表现，生成三步可检验的学习计划。",
            schema={
                "type": "object",
                "properties": {
                    "concept_id": {"type": "string", "minLength": 1},
                    "grade": {"type": "string", "enum": ["mastered", "partial", "miss", "none"]},
                },
                "required": ["concept_id"],
                "additionalProperties": False,
            },
            handler=self._plan,
        ))
        self.register(ToolSpec(
            name="read_profile",
            description="读取该学生的历史学习档案（概念命中统计与水平）。",
            schema={
                "type": "object",
                "properties": {"student_id": {"type": "string", "minLength": 1}},
                "required": ["student_id"],
                "additionalProperties": False,
            },
            handler=self._read_profile,
        ))
        self.register(ToolSpec(
            name="update_profile",
            description="把本次诊断结论写回学习档案。",
            schema={
                "type": "object",
                "properties": {
                    "student_id": {"type": "string", "minLength": 1},
                    "concept_id": {"type": "string"},
                    "outcome": {"type": "string",
                                "enum": ["diagnosed", "probe_mastered", "probe_partial",
                                         "probe_miss", "no_diagnosis"]},
                    "evidence_id": {"type": "string"},
                },
                "required": ["student_id", "outcome"],
                "additionalProperties": False,
            },
            handler=self._update_profile,
        ))

    # ---- 具体实现 ----
    def _kb_search(self, args: dict) -> dict:
        hits = self.kb.search(args["query"], int(args.get("k", config.TOP_K)))
        return {
            "kb_version": self.kb.version,
            "hits": [{
                "concept_id": h.concept.id,
                "name": h.concept.name,
                "score": round(h.score, 4),
                "bm25": round(h.bm25_norm, 4),
                "coverage": round(h.coverage, 4),
                "matched_terms": h.matched_terms,
                "evidence": [e.to_dict() for e in h.spans],
            } for h in hits],
        }

    def _diagnose(self, args: dict) -> dict:
        answer = args["answer"]
        scored = self.kb.score(answer)
        top = scored[0]
        second = scored[1] if len(scored) > 1 else None
        margin = top.score - (second.score if second else 0.0)
        if top.score < config.NONE_THRESHOLD:
            diag = Diagnosis(None, "未识别到明确错因", top.score, margin,
                             "回答尚未命中任一错因的判据词，需要进一步追问。",
                             [], [], [], [s.to_dict() for s in scored[:3]])
            return diag.to_dict()
        return self._as_diagnosis(top, margin, scored).to_dict()

    @staticmethod
    def _as_diagnosis(top: ScoredConcept, margin: float, scored: list[ScoredConcept]) -> Diagnosis:
        return Diagnosis(
            concept_id=top.concept.id,
            concept_name=top.concept.name,
            confidence=min(0.99, top.score),
            margin=margin,
            definition=top.concept.definition,
            evidence=list(top.spans),
            sources=list(top.concept.sources),
            remediation=list(top.concept.fixes),
            candidates=[s.to_dict() for s in scored[:3]],
        )

    def _probe(self, args: dict) -> dict:
        concept = self.kb.concept(args["concept_id"])
        return Probe(concept.id, concept.probe_question, concept.probe_expect,
                     concept.probe_hint).to_dict()

    def _grade(self, args: dict) -> dict:
        concept = self.kb.concept(args["concept_id"])
        answer_tokens = set(_tokens(args["answer"]))
        scores: list[float] = []
        matched: list[str] = []
        missing: list[str] = []
        for point in concept.probe_expect:
            expected = set(_tokens(point))
            if not expected:
                continue
            overlap = len(expected & answer_tokens) / len(expected)
            scores.append(min(1.0, overlap / 0.45))
            if overlap >= 0.30:
                matched.append(point)
            else:
                missing.append(point)
        coverage = sum(scores) / len(scores) if scores else 0.0
        if coverage >= 0.60:
            grade, feedback = "mastered", "要点基本说到，可以进入迁移练习。"
        elif coverage >= 0.30:
            grade, feedback = "partial", "抓住了一部分关键点，还缺少：" + (missing[0] if missing else "完整表述")
        else:
            grade, feedback = "miss", "还没有说到关键点，建议先回看概念卡再作答。"
        return ProbeGrade(concept.id, grade, round(coverage, 3), matched, missing,
                          feedback).to_dict()

    def _plan(self, args: dict) -> dict:
        concept = self.kb.concept(args["concept_id"])
        grade = args.get("grade", "none")
        steps: list[PlanStep] = []
        if grade == "miss":
            steps.append(PlanStep("回看概念卡", f"读“{concept.name}”的定义与判据：{concept.definition[:60]}…",
                                  "能用自己的话复述判据"))
        steps.append(PlanStep("做一次可检验的干预", concept.fixes[0],
                              "记录干预前后的验证指标"))
        steps.append(PlanStep("复核证据", concept.fixes[1] if len(concept.fixes) > 1 else concept.fixes[0],
                              "指标变化方向与波动范围一致"))
        if len(concept.fixes) > 2:
            steps.append(PlanStep("迁移到新情境", concept.fixes[2], "换一个数据集仍能解释现象"))
        criteria = ("能在独立验证集上复现干预前后差异，并说明该差异是否超过随机波动"
                    if grade != "mastered" else "能在新的案例中独立写出判据、干预与验证三要素")
        return StudyPlan(concept.id, concept.name, steps[:3], criteria).to_dict()

    def _read_profile(self, args: dict) -> dict:
        return self.profiles.get(args["student_id"])

    def _update_profile(self, args: dict) -> dict:
        return self.profiles.record(args["student_id"], args.get("concept_id"),
                                    args["outcome"], args.get("evidence_id"))


def _tokens(text: str) -> list[str]:
    from .knowledge import tokenize
    return tokenize(text)


def build_registry(kb: KnowledgeBase, profiles: ProfileStore) -> ToolRegistry:
    return ToolRegistry(kb, profiles)
