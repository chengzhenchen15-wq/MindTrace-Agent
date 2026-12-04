"""基线规则：原项目 frontend/src/adapters/learning.ts 中 analyse() 的忠实移植。

保留它的目的不是“继续使用”，而是给评测提供一个真实对照：
原实现只有 3 条正则，只能区分“提到过拟合 / 注意到差距 / 未指出差距”，
不会给出处、不会追问、也不会拒绝无证据输入。
"""
from __future__ import annotations

import re

OVERFIT_RE = re.compile(r"过拟合|overfit", re.IGNORECASE)
EVIDENCE_RE = re.compile(r"训练|验证|数据|泛化|差距|99|78")
ACTION_RE = re.compile(r"增强|正则|早停|交叉验证|更多数据|简化|dropout|检查", re.IGNORECASE)


def analyse(answer: str) -> dict:
    text = (answer or "").strip()
    if not text:
        raise ValueError("请先填写回答")
    overfit = bool(OVERFIT_RE.search(text))
    evidence = bool(EVIDENCE_RE.search(text))
    action = bool(ACTION_RE.search(text))
    if overfit:
        diagnosis = "已识别过拟合概念"
    elif evidence:
        diagnosis = "已注意到训练与验证的差距"
    else:
        diagnosis = "尚未指出训练与验证差距"
    if overfit and action:
        feedback = "你指出了过拟合并提出改进方向。下一步请说明如何用独立验证集比较干预前后表现。"
    elif overfit:
        feedback = "你识别了过拟合。请再提出至少一项可检验的干预，并说明验证方式。"
    elif evidence:
        feedback = "你观察到了表现差异。试着用“过拟合”和“泛化”解释这两个数字，再提出验证办法。"
    else:
        feedback = "先比较训练 99% 与验证 78%：模型在未见数据上表现如何？请说明可能原因。"
    return {
        "diagnosis": diagnosis,
        "feedback": feedback,
        "concept": "overfitting" if overfit else None,
    }
