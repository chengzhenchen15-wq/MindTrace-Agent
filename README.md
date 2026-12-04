# MindTrace-Agent：可追溯证据的学习诊断智能体

面向“训练准确率 99%、验证准确率 78%”这一过拟合案例，把学生的一段自然语言解释
转化为**有依据、可复核、可执行**的学习反馈：

```
学生解释 → 输入护栏 → 错因知识检索 → 诊断与置信度 → 四项证据校验
        → 证据不足则追问 → 生成三步学习计划 → 证据落盘（含轨迹哈希） → 教师复核
```

本项目是人工智能课程设计作品，在原 `MindTrace-Agent` 脚手架（Vue 3 + 单函数规则）基础上重写：
Agent 核心、知识库、工具层、评测与前端均为本次实现，原脚手架保留在 `legacy/frontend-vue/` 作为基线对照。

## 一分钟启动

无需安装任何依赖（Python 3.11+ 标准库即可，实验机无外网/无 pip）：

```powershell
cd backend
python -m mindtrace.server --port 8765
```

浏览器打开 <http://127.0.0.1:8765/>。命令行同样可用：

```powershell
cd backend
python -m mindtrace.cli run --student S01 --answer "这是过拟合，训练集 99% 验证集 78%，模型记住了噪声。"
```

## 验证

```powershell
cd backend
python -m unittest discover -s tests -t .      # 67 项单元测试
python -m eval.benchmark                        # 60 条标注集评测，输出到 eval/results/
```

当前结果（kb-1.1.0）：覆盖率 70.0%，承诺后准确率 97.6%，证据接地率 100%，
工具调用 265 次 0 失败，P95 延迟 4ms，护栏用例 12/12，确定性重放 6/6。
详见 `docs/TEST_REPORT.md`。

## 目录

| 路径 | 作用 |
|---|---|
| `backend/mindtrace/` | Agent 核心：`agent.py` 主循环、`tools.py` 工具契约、`knowledge.py` 检索、`verify.py` 校验、`guard.py` 护栏、`planner.py` 策略、`memory.py` 存储、`server.py` HTTP、`llm.py` 可选模型适配 |
| `backend/knowledge/misconceptions.json` | 8 条错因条目（判据词、追问、来源），含 v1.0.0 留档 |
| `backend/eval/` | 标注集 60 条、原规则基线移植、评测脚本与结果 |
| `backend/tests/` | 67 项单元测试（护栏/知识库/工具/Agent/存储/API/模型适配） |
| `web/` | 原生 ES Module 前端：学生轨迹 + 教师证据视图（零构建） |
| `data/` | 运行期证据、学习档案、会话、请求日志（不提交敏感数据） |
| `legacy/frontend-vue/` | 原 Vue 脚手架，仅作基线对照，不参与运行 |

## 设计要点

1. **可弃权**：四项校验（概念、原文证据、置信度、与次优差距）任一不通过就追问，
   而不是降低标准给结论；12 条模糊回答全部未下结论。
2. **证据可核验**：每条证据记录含 `trace_hash`（轨迹与结论的 SHA-256），
   篡改任一字段后重算哈希即不一致（有单测覆盖）。
3. **知识可追溯**：每条错因带教材/官方文档来源，界面直接展示。
4. **诚实标注**：外部大模型未实测（无网络/无密钥），`llm.py` 默认关闭，
   仅用本地 stub 验证请求格式；演示学生与标注集均为自建，不含真实学生数据。

## 边界

- 不给出分数或等级，诊断结论仅表示“判据词命中 + 置信度”，语义判断仍需教师复核。
- 标注集为自建合成数据，且知识库 v1.1.0 的扩充参考了同一批表述，指标存在乐观偏差。
- 无 Git 提交记录（实验环境未安装 git），版本证据以文件指纹、版本号与评测结果留存。
