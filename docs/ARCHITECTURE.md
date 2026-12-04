# 架构说明

## 分层

| 层 | 文件 | 职责 |
|---|---|---|
| 界面层 | `web/index.html`、`app.js`、`styles.css` | 学生工作区、教师证据视图、轨迹时间线、证据高亮 |
| 接口层 | `backend/mindtrace/server.py` | 5 个 JSON 接口、静态文件、请求日志、只绑定 127.0.0.1 |
| 控制层 | `agent.py`、`planner.py`、`verify.py`、`guard.py` | 有界状态机（≤10 步）、策略、四项校验、输入护栏 |
| 工具层 | `tools.py` | 7 个工具的 Schema、校验、分派、错误码、计时 |
| 知识层 | `knowledge.py` + `knowledge/misconceptions.json` | BM25 检索、判据词覆盖度、证据片、来源 |
| 状态层 | `memory.py`、`session.py` | 学习档案、证据 JSONL、教师复核、两轮会话 |
| 模型适配 | `llm.py` | OpenAI 兼容接口，默认关闭，仅改写追问措辞 |

## 一次请求（正常路径）

1. `POST /api/answer` → `Agent.run(student_id, answer)`；
2. `guard.inspect` 校验长度、注入、学术诚信，并对手机号/邮箱/身份证/学号脱敏；
3. 工具 `read_profile` 读取学习档案；
4. `planner.decide_initial` 记录策略：先检索再诊断，不直接下结论；
5. `kb_search` 返回 3 条候选（BM25 + 判据词）；
6. `diagnose_misconception` 给出概念、置信度、差距、证据片；
7. `verify` 四项检查：概念存在、证据来自原文、置信度 ≥0.55、与次优差距 ≥0.12；
8. 通过 → `make_study_plan` 生成三步计划 → `update_profile` → 写证据（含哈希）→ 返回；
   不通过 → `make_probe_question` 生成追问，落盘会话，返回 `need_probe`。

## 一次请求（异常路径）

| 情况 | 行为 |
|---|---|
| 空/过短/超长/注入/代写请求 | `state=rejected`，轨迹两步，**不写证据** |
| 工具返回失败 | `state=error`，记录错误码，**不生成诊断结论** |
| 会话不存在 | HTTP 404 `SESSION_NOT_FOUND` |
| 非法 JSON / 缺字段 | HTTP 400 `BAD_REQUEST` / `MISSING_FIELD` |
| 请求体 >64KB | HTTP 413 `BODY_TOO_LARGE` |

## 数据文件

```
data/
  evidence.jsonl   一次诊断一行：answer(脱敏)、diagnosis、probe、plan、trace、trace_hash
  reviews.jsonl    教师复核：approved / flagged / pending
  profiles/*.json  学习档案：概念命中统计、水平、最近证据
  sessions/*.json  两轮会话：用于追问续答，重启后仍可继续
  requests.log     每个 HTTP 请求一行（方法、路径、状态码、耗时）
```

## 为什么不用框架

实验机无外网、未安装 pip 与 npm，Flask/FastAPI/Vue 构建链均不可用。
改用标准库 `http.server` + 原生 ES Module，换来的是**零依赖、可复现**：
换一台装有 Python 3.11+ 的机器，解压即可运行，版本差异只来自本项目代码。
代价是少了 ORM、路由装饰器等便利，这在本项目规模（5 个接口、7 个工具）内可以接受。
