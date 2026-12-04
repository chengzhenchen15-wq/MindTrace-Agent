# 本地 HTTP API

服务默认 `http://127.0.0.1:8765`，仅绑定本机回环地址，无鉴权，仅用于课程演示。

## 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 版本、知识库摘要、模型适配状态、阈值 |
| GET | `/api/kb` | 8 条错因条目与来源摘要 |
| POST | `/api/answer` | 提交学生回答，运行 Agent |
| POST | `/api/probe` | 提交追问回答，继续会话 |
| GET | `/api/evidence?limit=20` | 证据列表（含复核状态） |
| GET | `/api/evidence/{id}` | 单条证据（含完整轨迹） |
| POST | `/api/review` | 教师复核：approved / flagged |
| GET | `/api/teacher/summary` | 教师汇总：总数、待复核、接地率、P95 |

## 请求示例

```http
POST /api/answer
Content-Type: application/json

{"student_id": "S01", "answer": "这是过拟合，训练集 99% 验证集 78%，模型记住了噪声。"}
```

响应（节选）：

```json
{
  "ok": true,
  "state": "done",
  "diagnosis": {
    "concept_id": "overfitting",
    "concept_name": "过拟合",
    "confidence": 0.99,
    "margin": 1.0,
    "evidence": [{"term": "过拟合", "start": 2, "end": 5, "text": "过拟合"}],
    "sources": [{"label": "Goodfellow, Bengio & Courville. Deep Learning. MIT Press, 2016",
                 "locator": "第 7 章 Regularization（7.1 参数范数惩罚、7.8 早停）"}]
  },
  "plan": {"steps": ["…"], "success_criteria": "…"},
  "trace": [{"seq": 1, "phase": "INTAKE", "title": "接收并校验输入", "t_ms": 0}],
  "evidence_id": "E20261204-ABCDEF",
  "trace_hash": "…64 位十六进制…"
}
```

若校验未通过：

```json
{"ok": true, "state": "need_probe", "session_id": "S…",
 "probe": {"concept_id": "variance_uncertainty", "question": "同一个模型换三次随机种子…"},
 "trace": [{"phase": "VERIFY", "result": {"ok": false, "checks": [{"label": "置信度达到阈值", "passed": false}]}}]}
```

## 错误格式

```json
{"ok": false, "error": {"code": "MISSING_FIELD", "message": "请提供 student_id"}}
```

| 状态码 | code | 场景 |
|---|---|---|
| 400 | `BAD_REQUEST` / `MISSING_FIELD` / `BAD_STATUS` | 非法 JSON、缺字段、复核状态非法 |
| 404 | `NOT_FOUND` / `SESSION_NOT_FOUND` | 证据或会话不存在 |
| 413 | `BODY_TOO_LARGE` | 请求体超过 64KB |
| 500 | `INTERNAL` | 未预期异常（不返回栈信息） |
