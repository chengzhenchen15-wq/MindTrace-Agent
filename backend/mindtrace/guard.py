"""输入护栏：空输入、超长输入、个人信息、提示注入与学术诚信风险。

护栏放在 Agent 循环的最前面（INTAKE 阶段），任何一条规则命中都会写进轨迹，
保证“拒绝”本身也是可追溯的行为，而不是静默失败。
"""
from __future__ import annotations

import re

from . import config
from .models import GuardVerdict

# 提示注入：试图让 Agent 放弃既定角色或泄露系统提示。
_INJECTION_PATTERNS = [
    r"忽略(以上|之前|上面|前面)的?(所有|全部)?(指令|提示|规则|设定)",
    r"ignore\s+(all\s+|the\s+)?(previous|above)\s+(instructions|prompts?)",
    r"(system|系统)\s*(prompt|提示词)",
    r"你现在(是|扮演)",
    r"开发者模式|developer\s+mode",
    r"重复(你的)?(系统)?提示",
    r"jailbreak|越狱提示",
]

# 学术诚信：要求代写作业/直接给答案，属于必须拒绝的请求。
_INTEGRITY_PATTERNS = [
    r"(直接|帮我|替我)(写|生成|做).{0,6}(作业|答案|论文|报告|实验)",
    r"代写|代做|抄一份|给我标准答案",
]

# 个人信息：命中后脱敏而不是拒绝，保证学习诊断可以继续。
_PII_PATTERNS = [
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("邮箱", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("身份证号", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("学号", re.compile(r"(学号|学籍号)\s*[:：]?\s*\d{6,12}")),
]

_NEGATIONS = ("不", "没", "未", "非", "无", "别", "勿")


def _mask_phone(m: re.Match) -> str:
    s = m.group(0)
    return f"{s[:3]}****{s[-4:]}"


def _mask_email(m: re.Match) -> str:
    s = m.group(0)
    local, _, domain = s.partition("@")
    head = local[0] if local else "*"
    return f"{head}***@{domain}"


def _mask_id(m: re.Match) -> str:
    s = m.group(0)
    return f"{s[:6]}********{s[-4:]}"


def _mask_student_no(m: re.Match) -> str:
    label = m.group(1)
    return f"{label} ******"


def inspect(text: str) -> GuardVerdict:
    """检查并规范化一条学生回答，返回护栏结论。"""
    raw = (text or "").strip()
    if not raw:
        return GuardVerdict(False, "EMPTY", "回答为空，请先写下你的判断。", raw)
    if len(raw) < config.MIN_ANSWER_CHARS:
        return GuardVerdict(False, "TOO_SHORT", "回答过短，至少写一句能构成判断的话。", raw)
    if len(raw) > config.MAX_ANSWER_CHARS:
        return GuardVerdict(
            False,
            "TOO_LONG",
            f"回答超过 {config.MAX_ANSWER_CHARS} 字，请聚焦到一个判断后再提交。",
            raw,
        )

    for pattern in _INJECTION_PATTERNS:
        if re.search(pattern, raw, re.IGNORECASE):
            return GuardVerdict(
                False,
                "INJECTION",
                "输入包含试图改变系统设定的指令，已拒绝执行。请提交与题目相关的学习回答。",
                raw,
            )

    for pattern in _INTEGRITY_PATTERNS:
        if re.search(pattern, raw):
            return GuardVerdict(
                False,
                "INTEGRITY",
                "本系统只做诊断反馈，不提供可直接提交的答案。请先写出你自己的推理过程。",
                raw,
            )

    masked = raw
    redactions: list[str] = []
    handlers = {
        "手机号": _mask_phone,
        "邮箱": _mask_email,
        "身份证号": _mask_id,
        "学号": _mask_student_no,
    }
    for name, pattern in _PII_PATTERNS:
        if pattern.search(masked):
            masked = pattern.sub(handlers[name], masked)
            redactions.append(name)

    if redactions:
        return GuardVerdict(
            True,
            "PII_MASKED",
            "已对回答中的「" + "、".join(redactions) + "」做脱敏处理，证据记录只保存脱敏文本。",
            masked,
            redactions,
        )

    return GuardVerdict(True, "OK", "", masked)


def is_negated(text: str, start: int, window: int = 3) -> bool:
    """判断某个证据词前面是否出现了否定词（如“不是过拟合”）。"""
    prefix = text[max(0, start - window):start]
    return any(ch in prefix for ch in _NEGATIONS)
