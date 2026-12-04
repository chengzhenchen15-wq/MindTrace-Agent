# 与原脚手架的差异

原仓库：`MindTrace-Agent`（afountain/MindTrace-Agent），本机收到的是无 `.git` 的目录副本。
基线行为：单页 Vue 应用 + `analyse()` 三条正则，只输出三种固定反馈，无知识库、无工具、
无状态、无证据、无教师复核。

## 文件级对照

| 基线文件（SHA-256 前 16 位） | 处理 |
|---|---|
| `frontend/src/adapters/learning.ts`（7bc124bd8609a115） | 逻辑移植为 `backend/eval/baseline_rule.py` 作为评测基线；原文件移入 `legacy/` |
| `frontend/src/App.vue`（0c83612fd8055c87） | 界面结构参考，重写为 `web/index.html` + `app.js` + `styles.css` |
| `frontend/src/shell/WorkspaceShell.vue`（d65969db4bbdc106） | 顶部栏与卡片语法参考，重写为原生布局 |
| `README.md`（eb86694f71e692b4） | 重写为当前实现说明 |
| `docs/ARCHITECTURE.md` 等 5 个文档 | 保留来源说明（`docs/LICENSES_AND_PROVENANCE.md`、`MIGRATION_MANIFEST.md`），新增架构、决策、测试、API 文档 |

## 新增能力（本次实现）

| 能力 | 代码 | 与原实现的区别 |
|---|---|---|
| 7 个带 Schema 的工具 | `backend/mindtrace/tools.py` | 原实现无工具概念，正则直接写在函数里 |
| 有界 Agent 循环与轨迹 | `agent.py` | 原实现是一次函数调用，无状态、无轨迹 |
| 四项确定性校验与弃权 | `verify.py`、`agent.py` | 原实现总是输出一句反馈，不会“拒绝下结论” |
| 错因知识库（8 条、含来源） | `knowledge/misconceptions.json` | 原实现无知识来源 |
| BM25 + 判据词检索 | `knowledge.py` | 原实现只有 3 条正则 |
| 两轮追问与分级 | `agent.py`、`session.py` | 原实现无多轮 |
| 输入护栏与脱敏 | `guard.py` | 原实现只判断空输入 |
| 证据落盘与哈希 | `memory.py` | 原实现只写 localStorage，无哈希、无教师视图 |
| 教师复核 | `server.py`、`web/app.js` | 原实现有“教师记录”展示，但不能复核 |
| 评测与回归 | `eval/`、`tests/` | 原实现只有 2 条前端单测 |

## 当前文件指纹（SHA-256 前 16 位）

| 文件 | 指纹 |
|---|---|
| `backend/mindtrace/agent.py` | 0d4bc8d5de61199f |
| `backend/mindtrace/tools.py` | bc410dbc395e09b7 |
| `backend/mindtrace/knowledge.py` | 23561f5f0a9ef7bf |
| `backend/knowledge/misconceptions.json` | 33e34c781f801fec |
| `backend/eval/benchmark.py` | 725aa16a17af645e |
| `web/app.js` | 1fc8ed52ff3c3b23 |

> 环境未安装 git，无法提供 commit SHA。以上指纹与评测结果文件共同构成版本证据；
> 复核方式：`sha256sum <文件>` 取前 16 位比对。
