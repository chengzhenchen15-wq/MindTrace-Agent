"""策略层：把“下一步做什么、为什么”写成可测试的纯函数。

当前策略是确定性的（无外部模型）：先检索、再诊断、校验不通过则追问、
通过则生成计划。若将来接入 LLM，只需替换 decide_* 的实现，
Agent 循环与工具契约保持不变。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Decision:
    action: str
    reason: str
    args: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"action": self.action, "reason": self.reason, "args": dict(self.args)}


def decide_initial(answer_len: int) -> Decision:
    return Decision(
        "retrieve_then_diagnose",
        f"输入长度 {answer_len} 字，先检索知识库再按判据词诊断；不直接下结论。",
        {"k": 3},
    )


def decide_after_verify(ok: bool, failed: list[str]) -> Decision:
    if ok:
        return Decision("plan", "四项校验全部通过，可以给出诊断并生成学习计划。")
    return Decision("probe", "校验未通过（" + "；".join(failed) + "），改为追问补足证据。")


def decide_after_grade(grade: str, coverage: float) -> Decision:
    mapping = {
        "mastered": "追问回答覆盖了主要要点，计划转向迁移练习。",
        "partial": "追问回答覆盖部分要点，计划先补缺失要点。",
        "miss": "追问回答未命中要点，计划从概念卡重读开始。",
    }
    return Decision("plan", f"追问得分 {coverage:.2f}（{grade}）：{mapping.get(grade, mapping['miss'])}")
