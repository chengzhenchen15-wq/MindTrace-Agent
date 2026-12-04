"""Agent 主循环。

一次请求的固定骨架（每一步都写入轨迹）：
  INTAKE   护栏校验输入
  MEMORY   读取学习档案
  PLAN     显式记录“下一步做什么、为什么”
  RETRIEVE 调用 kb_search 检索知识库
  ACT      调用 diagnose_misconception 诊断
  VERIFY   四项确定性校验（见 verify.py）
  ACT      证据不足 → make_probe_question；充分 → make_study_plan
  PERSIST  写入证据记录（含轨迹哈希）
  RESPOND  返回结论

状态机只允许上述转移，步数上限 MAX_AGENT_STEPS，
任何工具失败都转成结构化错误并拒绝给出结论（不编造结果）。
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from . import config, guard, planner
from .knowledge import KnowledgeBase
from .llm import LLMClient
from .memory import EvidenceStore, ProfileStore, now_iso
from .models import (AgentResult, Diagnosis, EvidenceSpan, PlanStep, Probe, ProbeGrade,
                     SourceRef, StudyPlan, TraceStep)
from .session import SessionStore
from .tools import ToolRegistry, build_registry
from .verify import verify

CLARIFY_QUESTION = ("请先写一句判断：训练 99% 与验证 78% 的差距说明模型在什么数据上表现差？"
                    "再用一句话说明你会怎样验证这个判断。")


class Tracer:
    """记录轨迹：序号、阶段、标题、耗时偏移与工具参数/结果。"""

    def __init__(self) -> None:
        self.steps: list[TraceStep] = []
        self.t0 = time.perf_counter()

    def add(self, phase: str, title: str, detail: str = "", *, tool: str | None = None,
            args: dict | None = None, result: dict | None = None,
            sources: list[str] | None = None) -> TraceStep:
        step = TraceStep(
            seq=len(self.steps) + 1,
            phase=phase,
            title=title,
            detail=detail,
            tool=tool,
            args=args,
            result=result,
            sources=list(sources or []),
            t_ms=int((time.perf_counter() - self.t0) * 1000),
        )
        self.steps.append(step)
        return step


def _to_diagnosis(data: dict) -> Diagnosis:
    return Diagnosis(
        concept_id=data.get("concept_id"),
        concept_name=data.get("concept_name", ""),
        confidence=float(data.get("confidence", 0.0)),
        margin=float(data.get("margin", 0.0)),
        definition=data.get("definition", ""),
        evidence=[EvidenceSpan(**e) for e in data.get("evidence", [])],
        sources=[SourceRef(**s) for s in data.get("sources", [])],
        remediation=list(data.get("remediation", [])),
        candidates=list(data.get("candidates", [])),
    )


def _to_plan(data: dict) -> StudyPlan:
    return StudyPlan(
        concept_id=data.get("concept_id", ""),
        concept_name=data.get("concept_name", ""),
        steps=[PlanStep(**s) for s in data.get("steps", [])],
        success_criteria=data.get("success_criteria", ""),
    )


class Agent:
    def __init__(self, kb_path: str | Path | None = None,
                 data_dir: str | Path | None = None,
                 llm: LLMClient | None = None):
        self.kb = KnowledgeBase(kb_path)
        self.data_dir = Path(data_dir) if data_dir else config.DATA_DIR
        config.ensure_data_dirs(self.data_dir)
        self.profiles = ProfileStore(self.data_dir)
        self.evidence = EvidenceStore(self.data_dir)
        self.sessions = SessionStore(self.data_dir)
        self.tools: ToolRegistry = build_registry(self.kb, self.profiles)
        self.llm = llm or LLMClient()

    # ------------------------------------------------------------------ 首轮
    def run(self, student_id: str, answer: str) -> AgentResult:
        started = time.perf_counter()
        tracer = Tracer()
        created_at = now_iso()
        task_id = "T" + uuid.uuid4().hex[:10]
        student_id = (student_id or "unknown").strip() or "unknown"

        verdict = guard.inspect(answer)
        tracer.add("INTAKE", "接收并校验输入",
                   f"护栏结果：{verdict.code}；长度 {len(verdict.text)} 字",
                   result=verdict.to_dict())
        if not verdict.allowed:
            tracer.add("RESPOND", "拒绝并说明原因", verdict.message)
            return self._result(task_id, "", student_id, "rejected", None, None, None, None,
                                tracer, None, started, created_at, verdict, verdict.message)

        text = verdict.text

        # 读取档案
        profile = ProfileStore.empty(student_id)
        out = self.tools.invoke("read_profile", {"student_id": student_id})
        if out.ok:
            profile = out.data
        tracer.add("MEMORY", "读取学习档案",
                   f"水平 {profile.get('level')}；历史证据 {profile.get('evidence_count', 0)} 条",
                   tool="read_profile", args={"student_id": student_id},
                   result={"level": profile.get("level"),
                           "evidence_count": profile.get("evidence_count", 0),
                           "concept_count": len(profile.get("concept_stats", {}))})

        # 显式策略
        decision = planner.decide_initial(len(text))
        tracer.add("PLAN", "制定执行策略", decision.reason,
                   args=decision.to_dict(),
                   result={"policy": "deterministic",
                           "llm": self.llm.status()["reason"] or "enabled"})

        # 检索
        out = self.tools.invoke("kb_search", {"query": text, "k": config.TOP_K})
        if not out.ok:
            tracer.add("RETRIEVE", "检索知识库失败", out.error["message"] if out.error else "",
                       tool="kb_search", args=out.args, result=out.error)
            return self._result(task_id, "", student_id, "error", None, None, None, None,
                                tracer, None, started, created_at, verdict,
                                "知识库检索失败，本次不生成诊断结论。")
        hits = out.data["hits"]
        tracer.add("RETRIEVE", "检索错因知识库",
                   f"返回 {len(hits)} 条候选，最高分 {hits[0]['score']:.2f}" if hits else "无候选",
                   tool="kb_search", args={"query": text[:40] + "…", "k": config.TOP_K},
                   result={"kb_version": out.data["kb_version"],
                           "hits": [{"concept_id": h["concept_id"], "name": h["name"],
                                     "score": h["score"], "matched_terms": h["matched_terms"]}
                                    for h in hits]},
                   sources=[h["name"] for h in hits])

        # 诊断
        out = self.tools.invoke("diagnose_misconception", {"answer": text})
        if not out.ok:
            tracer.add("ACT", "诊断工具执行失败", out.error["message"] if out.error else "",
                       tool="diagnose_misconception", args={"answer": text[:40] + "…"},
                       result=out.error)
            return self._result(task_id, "", student_id, "error", None, None, None, None,
                                tracer, None, started, created_at, verdict,
                                "诊断工具执行失败，本次不生成结论。")
        diagnosis = _to_diagnosis(out.data)
        tracer.add("ACT", "诊断错因",
                   f"{diagnosis.concept_name}（置信度 {diagnosis.confidence:.2f}）" if diagnosis.concept_id
                   else "未命中明确错因",
                   tool="diagnose_misconception", args={"answer": text[:40] + "…"},
                   result={"concept_id": diagnosis.concept_id,
                           "confidence": round(diagnosis.confidence, 3),
                           "margin": round(diagnosis.margin, 3),
                           "evidence_terms": [e.term for e in diagnosis.evidence]},
                   sources=[s.label for s in diagnosis.sources])

        # 校验
        verdict_check = verify(diagnosis)
        tracer.add("VERIFY", "校验诊断证据",
                   "全部通过" if verdict_check.ok else "；".join(verdict_check.reasons),
                   result=verdict_check.to_dict())

        if not verdict_check.ok:
            candidate = diagnosis.candidates[0] if diagnosis.candidates else None
            if candidate and candidate.get("score", 0) >= config.NONE_THRESHOLD:
                concept_id = diagnosis.concept_id or candidate["concept_id"]
                out = self.tools.invoke("make_probe_question", {"concept_id": concept_id})
                probe = Probe(**out.data) if out.ok else Probe(concept_id, CLARIFY_QUESTION)
                tracer.add("ACT", "生成苏格拉底式追问",
                           f"针对「{probe.concept_id}」生成 1 个追问",
                           tool="make_probe_question", args={"concept_id": concept_id},
                           result={"concept_id": probe.concept_id, "question": probe.question})
                state = "need_probe"
            else:
                probe = Probe("", CLARIFY_QUESTION, [], "")
                tracer.add("ACT", "生成澄清追问",
                           "未命中任何知识条目，使用通用澄清模板（不猜测错因）")
                state = "need_clarification"

            evidence_id = EvidenceStore.new_id()
            tracer.add("RESPOND", "返回追问", probe.question)
            payload = self._payload(task_id, student_id, text, diagnosis, probe, None,
                                    None, tracer.steps, state)
            trace_hash = EvidenceStore.trace_hash(payload)
            self._persist(evidence_id, task_id, student_id, text, state, diagnosis, probe,
                          None, None, tracer.steps, trace_hash, started, created_at)
            session = self.sessions.create({
                "student_id": student_id, "answer": text, "state": state,
                "diagnosis": diagnosis.to_dict(), "probe": probe.to_dict(),
                "trace": [s.to_dict() for s in tracer.steps],
                "evidence_id": evidence_id, "task_id": task_id, "created_at": created_at,
            })
            return self._result(task_id, session, student_id, state, diagnosis, probe, None,
                                None, tracer, evidence_id, started, created_at, verdict,
                                f"这条回答的证据还不够（{('；'.join(verdict_check.reasons))[:60]}）。"
                                f"我先追问一个问题：{probe.question}")

        # 通过：生成计划
        out = self.tools.invoke("make_study_plan",
                               {"concept_id": diagnosis.concept_id, "grade": "none"})
        plan = _to_plan(out.data) if out.ok else None
        if plan:
            tracer.add("ACT", "生成三步学习计划",
                       f"{len(plan.steps)} 步；成功判据：{plan.success_criteria}",
                       tool="make_study_plan",
                       args={"concept_id": diagnosis.concept_id, "grade": "none"},
                       result={"steps": [s.title for s in plan.steps],
                               "success_criteria": plan.success_criteria})

        evidence_id = EvidenceStore.new_id()
        out = self.tools.invoke("update_profile", {"student_id": student_id,
                                                  "concept_id": diagnosis.concept_id,
                                                  "outcome": "diagnosed",
                                                  "evidence_id": evidence_id})
        if out.ok:
            tracer.add("MEMORY", "更新学习档案",
                       f"水平 {out.data.get('level')}；累计证据 {out.data.get('evidence_count')} 条",
                       tool="update_profile",
                       args={"student_id": student_id, "concept_id": diagnosis.concept_id,
                             "outcome": "diagnosed"},
                       result={"level": out.data.get("level"),
                               "evidence_count": out.data.get("evidence_count")})

        reply = self._done_reply(diagnosis, plan, evidence_id)
        tracer.add("RESPOND", "返回诊断与计划", reply)
        payload = self._payload(task_id, student_id, text, diagnosis, None, None,
                                plan, tracer.steps, "done")
        trace_hash = EvidenceStore.trace_hash(payload)
        self._persist(evidence_id, task_id, student_id, text, "done", diagnosis, None,
                      None, plan, tracer.steps, trace_hash, started, created_at)
        return self._result(task_id, "", student_id, "done", diagnosis, None, plan, None,
                            tracer, evidence_id, started, created_at, verdict, reply)

    # ------------------------------------------------------------------ 追问续答
    def continue_session(self, session_id: str, answer: str) -> AgentResult:
        started = time.perf_counter()
        tracer = Tracer()
        created_at = now_iso()
        task_id = "T" + uuid.uuid4().hex[:10]
        session = self.sessions.get(session_id)
        if session is None:
            raise KeyError("会话不存在或已过期")

        student_id = session["student_id"]
        text = session["answer"]
        diagnosis = _to_diagnosis(session["diagnosis"])
        probe = Probe(**session["probe"])

        verdict = guard.inspect(answer)
        tracer.add("INTAKE", "接收追问回答并校验",
                   f"护栏结果：{verdict.code}；长度 {len(verdict.text)} 字",
                   result=verdict.to_dict())
        if not verdict.allowed:
            tracer.add("RESPOND", "拒绝并说明原因", verdict.message)
            return self._result(task_id, session_id, student_id, "rejected", diagnosis, probe,
                                None, None, tracer, None, started, created_at, verdict,
                                verdict.message)

        if not probe.concept_id:
            # 澄清型追问：仍无法归因，给出通用学习计划（不猜测错因）
            tracer.add("PLAN", "澄清回答仍未指向条目",
                       "保持“不猜测错因”的原则，返回通用检查清单。")
            plan = StudyPlan("", "通用检查", [
                PlanStep("列出观察事实", "分别记录训练/验证的指标与样本量", "数据可核对"),
                PlanStep("写出候选解释", "至少写出两条可能原因并说明区分方法", "解释可被实验检验"),
                PlanStep("设计验证", "固定随机种子，比较干预前后验证指标", "差异方向可复现"),
            ], "能给出两条可区分的原因并说明验证方式")
            tracer.add("ACT", "生成通用学习计划", "3 步", result={"steps": [s.title for s in plan.steps]})
            evidence_id = EvidenceStore.new_id()
            reply = "这条回答还没有形成可诊断的判断，我先给出通用检查清单。"
            tracer.add("RESPOND", "返回通用计划", reply)
            payload = self._payload(task_id, student_id, text, diagnosis, probe, None,
                                    plan, tracer.steps, "done")
            trace_hash = EvidenceStore.trace_hash(payload)
            self._persist(evidence_id, task_id, student_id, text, "done", diagnosis, probe,
                          None, plan, tracer.steps, trace_hash, started, created_at)
            self.sessions.update(session_id, {"state": "done"})
            return self._result(task_id, session_id, student_id, "done", diagnosis, probe, plan,
                                None, tracer, evidence_id, started, created_at, verdict, reply)

        out = self.tools.invoke("grade_probe_answer",
                               {"concept_id": probe.concept_id, "answer": verdict.text})
        if not out.ok:
            tracer.add("ACT", "追问评分失败", out.error["message"] if out.error else "",
                       tool="grade_probe_answer", args={"concept_id": probe.concept_id},
                       result=out.error)
            return self._result(task_id, session_id, student_id, "error", diagnosis, probe,
                                None, None, tracer, None, started, created_at, verdict,
                                "评分工具执行失败，本次不生成计划。")
        grade = ProbeGrade(**out.data)
        tracer.add("ACT", "按要点给追问回答分级",
                   f"{grade.grade}（覆盖 {grade.coverage:.2f}）",
                   tool="grade_probe_answer",
                   args={"concept_id": probe.concept_id, "answer": verdict.text[:40] + "…"},
                   result={"grade": grade.grade, "coverage": grade.coverage,
                           "matched": len(grade.matched), "missing": len(grade.missing)})

        decision = planner.decide_after_grade(grade.grade, grade.coverage)
        tracer.add("PLAN", "根据追问表现调整计划", decision.reason, args=decision.to_dict())

        out = self.tools.invoke("make_study_plan",
                               {"concept_id": probe.concept_id, "grade": grade.grade})
        plan = _to_plan(out.data) if out.ok else None
        if plan:
            tracer.add("ACT", "生成三步学习计划", f"{len(plan.steps)} 步",
                       tool="make_study_plan",
                       args={"concept_id": probe.concept_id, "grade": grade.grade},
                       result={"steps": [s.title for s in plan.steps],
                               "success_criteria": plan.success_criteria})

        evidence_id = EvidenceStore.new_id()
        outcome = {"mastered": "probe_mastered", "partial": "probe_partial"}.get(grade.grade, "probe_miss")
        out = self.tools.invoke("update_profile", {"student_id": student_id,
                                                  "concept_id": probe.concept_id,
                                                  "outcome": outcome,
                                                  "evidence_id": evidence_id})
        if out.ok:
            tracer.add("MEMORY", "更新学习档案",
                       f"水平 {out.data.get('level')}；累计证据 {out.data.get('evidence_count')} 条",
                       tool="update_profile",
                       args={"student_id": student_id, "concept_id": probe.concept_id,
                             "outcome": outcome},
                       result={"level": out.data.get("level")})

        reply = (f"追问得分 {grade.coverage:.2f}（{grade.grade}）：{grade.feedback}"
                 + (f" 计划共 {len(plan.steps)} 步，成功判据是「{plan.success_criteria}」。" if plan else ""))
        tracer.add("RESPOND", "返回分级结果与计划", reply)
        payload = self._payload(task_id, student_id, text, diagnosis, probe, grade,
                                plan, tracer.steps, "done")
        trace_hash = EvidenceStore.trace_hash(payload)
        self._persist(evidence_id, task_id, student_id, text, "done", diagnosis, probe,
                      grade, plan, tracer.steps, trace_hash, started, created_at)
        self.sessions.update(session_id, {"state": "done", "answered": verdict.text})
        return self._result(task_id, session_id, student_id, "done", diagnosis, probe, plan,
                            grade, tracer, evidence_id, started, created_at, verdict, reply)

    # ------------------------------------------------------------------ 内部工具
    @staticmethod
    def _done_reply(diagnosis: Diagnosis, plan: StudyPlan | None, evidence_id: str) -> str:
        terms = "」「".join(e.term for e in diagnosis.evidence[:3])
        text = f"我判断这条回答指向「{diagnosis.concept_name}」，置信度 {diagnosis.confidence:.2f}。"
        if terms:
            text += f" 依据是你在回答里写到的「{terms}」。"
        if plan:
            text += f" 已生成 {len(plan.steps)} 步学习计划，成功判据是「{plan.success_criteria}」。"
        text += f" 证据编号 {evidence_id}，可在教师视图复核。"
        return text

    def _payload(self, task_id: str, student_id: str, text: str, diagnosis: Diagnosis | None,
                 probe: Probe | None, grade: ProbeGrade | None,
                 plan: StudyPlan | None, steps: list[TraceStep], state: str) -> dict:
        return {
            "task_id": task_id,
            "student_id": student_id,
            "answer": text,
            "state": state,
            "diagnosis": diagnosis.to_dict() if diagnosis else None,
            "probe": probe.to_dict() if probe else None,
            "probe_grade": grade.to_dict() if grade else None,
            "plan": plan.to_dict() if plan else None,
            "trace": [s.to_dict() for s in steps],
        }

    def _persist(self, evidence_id: str, task_id: str, student_id: str, text: str, state: str,
                 diagnosis: Diagnosis | None, probe: Probe | None, grade: ProbeGrade | None,
                 plan: StudyPlan | None, steps: list[TraceStep], trace_hash: str,
                 started: float, created_at: str) -> None:
        self.evidence.append({
            "evidence_id": evidence_id,
            "task_id": task_id,
            "student_id": student_id,
            "created_at": created_at,
            "state": state,
            "answer": text,
            "diagnosis": diagnosis.to_dict() if diagnosis else None,
            "probe": probe.to_dict() if probe else None,
            "probe_grade": grade.to_dict() if grade else None,
            "plan": plan.to_dict() if plan else None,
            "trace": [s.to_dict() for s in steps],
            "trace_hash": trace_hash,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "kb_version": self.kb.version,
            "agent_version": config.AGENT_VERSION,
            "review": {"status": "pending"},
        })

    def _result(self, task_id: str, session_id: str, student_id: str, state: str,
                diagnosis: Diagnosis | None, probe: Probe | None, plan: StudyPlan | None,
                grade: ProbeGrade | None, tracer: Tracer, evidence_id: str | None,
                started: float, created_at: str, verdict, reply: str) -> AgentResult:
        payload = {
            "task_id": task_id, "student_id": student_id, "state": state,
            "diagnosis": diagnosis.to_dict() if diagnosis else None,
            "probe": probe.to_dict() if probe else None,
            "probe_grade": grade.to_dict() if grade else None,
            "plan": plan.to_dict() if plan else None,
            "trace": [s.to_dict() for s in tracer.steps],
        }
        return AgentResult(
            task_id=task_id, session_id=session_id, student_id=student_id, state=state,
            diagnosis=diagnosis, probe=probe, plan=plan, probe_grade=grade,
            trace=tracer.steps, evidence_id=evidence_id,
            trace_hash=EvidenceStore.trace_hash(payload),
            latency_ms=int((time.perf_counter() - started) * 1000),
            created_at=created_at, guard=verdict, reply=reply,
            kb_version=self.kb.version,
            agent_version=config.AGENT_VERSION,
        )
