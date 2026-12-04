"""命令行入口：不启动网页也能完整跑一遍 Agent，便于在实验报告中附文本证据。

用法：
    python -m mindtrace.cli run --student S01 --answer "这是过拟合……"
    python -m mindtrace.cli run --answer-file answer.txt --json
    python -m mindtrace.cli health
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .agent import Agent
from . import config


def _print_trace(result) -> None:
    print(f"任务 {result.task_id} | 学生 {result.student_id} | 状态 {result.state} | "
          f"耗时 {result.latency_ms}ms | 证据 {result.evidence_id or '-'}")
    print("-" * 88)
    for step in result.trace:
        tool = f" [{step.tool}]" if step.tool else ""
        print(f"{step.seq:>2}. {step.phase:<9}{step.title}{tool}  (+{step.t_ms}ms)")
        if step.detail:
            print(f"    {step.detail}")
        if step.args:
            print("    参数: " + json.dumps(step.args, ensure_ascii=False)[:160])
        if step.result:
            print("    结果: " + json.dumps(step.result, ensure_ascii=False)[:220])
    print("-" * 88)


def main() -> int:
    parser = argparse.ArgumentParser(description="MindTrace-Agent CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="运行一次诊断")
    run.add_argument("--student", default="S01")
    run.add_argument("--answer", default="")
    run.add_argument("--answer-file")
    run.add_argument("--json", action="store_true")
    run.add_argument("--data-dir", default=str(config.DATA_DIR))

    sub.add_parser("health", help="输出知识库与模型适配状态")

    args = parser.parse_args()
    if args.cmd == "health":
        agent = Agent()
        print(json.dumps({"kb": agent.kb.summary(), "llm": agent.llm.status()},
                         ensure_ascii=False, indent=2))
        return 0

    answer = args.answer
    if args.answer_file:
        answer = Path(args.answer_file).read_text(encoding="utf-8")
    if not answer.strip():
        print("请用 --answer 或 --answer-file 提供回答")
        return 2
    agent = Agent(data_dir=args.data_dir)
    result = agent.run(args.student, answer)
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_trace(result)
        print(result.reply)
    return 0 if result.state != "error" else 1


if __name__ == "__main__":
    raise SystemExit(main())
