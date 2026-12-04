/* MindTrace-Agent 前端：原生 ES Module，无构建步骤。
   职责：调用本地 API、渲染 Agent 轨迹、证据高亮、追问与教师复核。 */

const $ = (sel) => document.querySelector(sel);
const state = { sessionId: null, busy: false, current: null };

const esc = (value) => String(value ?? "")
  .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;").replaceAll("'", "&#39;");

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  let data;
  try { data = await response.json(); } catch { data = { ok: false, error: { message: "响应不是 JSON" } }; }
  if (!response.ok || data.ok === false) {
    throw new Error((data.error && data.error.message) || `请求失败（HTTP ${response.status}）`);
  }
  return data;
}

function setBusy(busy) {
  state.busy = busy;
  $("#submit").disabled = busy;
  $("#probe-submit").disabled = busy;
  $("#submit").textContent = busy ? "Agent 运行中…" : "提交并获得诊断";
}

/* ---------------------------------- 视图 ---------------------------------- */
function setView(view) {
  $("#student-view").hidden = view === "teacher";
  $("#teacher-view").hidden = view !== "teacher";
  $("#tab-student").classList.toggle("active", view !== "teacher");
  $("#tab-teacher").classList.toggle("active", view === "teacher");
  if (view === "teacher") loadTeacher();
}

/* -------------------------------- 轨迹渲染 -------------------------------- */
const PHASE_LABEL = {
  INTAKE: "接入", MEMORY: "档案", PLAN: "策略", RETRIEVE: "检索",
  ACT: "工具", VERIFY: "校验", RESPOND: "回复", PERSIST: "落盘",
};

function stepResultHtml(step) {
  if (!step.result) return "";
  const result = step.result;
  if (step.phase === "INTAKE") return "";
  if (Array.isArray(result.checks)) {
    const rows = result.checks.map((check) =>
      `<span class="chip ${check.passed ? "ok" : "bad"}">${check.passed ? "✓" : "✗"} ${esc(check.label)}${
        check.value !== null && check.value !== undefined ? " " + esc(check.value) : ""}</span>`
    ).join("");
    return `<div class="chips">${rows}</div>`;
  }
  if (step.tool === "kb_search" && Array.isArray(result.hits)) {
    const rows = result.hits.map((hit) =>
      `<span class="chip">${esc(hit.name)} · ${hit.score.toFixed(2)} ${hit.matched_terms.length ? "· " + esc(hit.matched_terms.join("/")) : ""}</span>`
    ).join("");
    return `<div class="chips">${rows}</div>`;
  }
  return `<pre>${esc(JSON.stringify(result, null, 1)).slice(0, 700)}</pre>`;
}

function renderTrace(trace) {
  const list = $("#trace");
  list.innerHTML = "";
  for (const step of trace) {
    const li = document.createElement("li");
    li.className = "step";
    const tool = step.tool ? `<span class="tool"><code>${esc(step.tool)}</code></span>` : "";
    li.innerHTML = `
      <div class="step-head">
        <span class="phase ${esc(step.phase)}">${esc(PHASE_LABEL[step.phase] || step.phase)}</span>
        <b>${esc(step.title)}</b><time>+${step.t_ms}ms</time>
      </div>
      ${step.detail ? `<p class="detail">${esc(step.detail)}</p>` : ""}
      ${tool}
      ${stepResultHtml(step)}`;
    list.appendChild(li);
  }
  const tools = trace.filter((s) => s.tool).length;
  $("#trace-status").textContent = `共 ${trace.length} 步 · ${tools} 次工具调用`;
}

/* ------------------------------ 证据高亮渲染 ------------------------------ */
function highlightAnswer(text, spans) {
  if (!spans || !spans.length) return `<p class="answer">${esc(text)}</p>`;
  const ordered = [...spans].sort((a, b) => a.start - b.start);
  let cursor = 0, html = "";
  for (const span of ordered) {
    if (span.start < cursor) continue;
    html += esc(text.slice(cursor, span.start));
    html += `<mark title="${esc(span.term)}">${esc(text.slice(span.start, span.end))}</mark>`;
    cursor = span.end;
  }
  html += esc(text.slice(cursor));
  return `<p class="answer">${html}</p>`;
}

/* -------------------------------- 结果渲染 -------------------------------- */
function renderDiagnosis(data) {
  const diag = data.diagnosis;
  const box = $("#diagnosis");
  if (!diag) { box.innerHTML = ""; return; }
  const confidence = Math.round((diag.confidence || 0) * 100);
  const chips = (diag.evidence || []).map((e) => `<span class="chip">「${esc(e.text)}」</span>`).join("");
  const sources = (diag.sources || []).map((s) =>
    `<li>${esc(s.label)}<small>${esc(s.locator)}</small></li>`).join("");
  const fixes = (diag.remediation || []).map((f) => `<li>${esc(f)}</li>`).join("");
  box.innerHTML = `
    <div class="block" style="border-top:none;padding-top:0">
      <h4>你的回答（命中判据已高亮）</h4>
      ${highlightAnswer(data.answer ?? state.current?.answer ?? "", diag.evidence)}
    </div>
    <div class="block">
      <div class="diag-head"><h3>${esc(diag.concept_name || "未识别")}</h3></div>
      <div class="conf">置信度 ${(diag.confidence || 0).toFixed(2)} · 与次优差距 ${(diag.margin || 0).toFixed(2)}
        <div class="bar"><i style="width:${confidence}%"></i></div>
      </div>
      <p class="def">${esc(diag.definition || "")}</p>
      ${chips ? `<div class="chips">${chips}</div>` : ""}
    </div>
    ${sources ? `<div class="block"><h4>知识来源（可追溯）</h4><ol>${sources}</ol></div>` : ""}
    ${fixes ? `<div class="block"><h4>可检验的干预方向</h4><ul>${fixes}</ul></div>` : ""}`;
}

function renderPlan(plan) {
  const box = $("#plan");
  if (!plan) { box.innerHTML = ""; return; }
  const steps = plan.steps.map((s) =>
    `<li>${esc(s.title)}<small>${esc(s.action)} · 检查点：${esc(s.check)}</small></li>`).join("");
  box.innerHTML = `
    <div class="block">
      <h4>三步学习计划</h4>
      <ol>${steps}</ol>
      <p class="def" style="margin-top:8px">成功判据：${esc(plan.success_criteria)}</p>
    </div>`;
}

function renderProbe(probe, visible) {
  const box = $("#probe-box");
  box.hidden = !visible;
  if (!visible || !probe) return;
  $("#probe-question").textContent = probe.question;
  $("#probe-answer").value = "";
  $("#probe-error").textContent = "";
}

function renderMeta(data) {
  const box = $("#evidence-meta");
  if (!data.evidence_id) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `证据 <code>${esc(data.evidence_id)}</code> · 轨迹哈希 <code>${esc(data.trace_hash.slice(0, 16))}…</code><br>
    知识库 ${esc(data.kb_version || "")} · Agent ${esc(data.agent_version || "")} · 耗时 ${data.latency_ms}ms
    ${data.session_id ? `<br>会话 <code>${esc(data.session_id)}</code>` : ""}`;
}

function renderReply(data) {
  const box = $("#reply");
  const kind = data.state === "done" ? "ok" : (data.state === "rejected" || data.state === "error") ? "warn" : "";
  box.className = `reply ${kind}`;
  box.textContent = data.reply || "已完成。";
}

async function submitAnswer() {
  if (state.busy) return;
  const answer = $("#answer").value.trim();
  $("#form-error").textContent = "";
  if (!answer) { $("#form-error").textContent = "请先写下你的判断。"; return; }
  setBusy(true);
  try {
    const data = await api("/api/answer", { student_id: $("#student-id").value, answer });
    state.current = { answer, data };
    state.sessionId = data.session_id || null;
    $("#trace").innerHTML = "";
    renderTrace(data.trace);
    renderReply(data);
    if (data.state === "rejected" || data.state === "error") {
      $("#diagnosis").innerHTML = ""; $("#plan").innerHTML = "";
      renderProbe(null, false); $("#evidence-meta").hidden = true;
      return;
    }
    renderDiagnosis({ ...data, answer });
    renderPlan(data.state === "done" ? data.plan : null);
    renderProbe(data.probe, data.state !== "done");
    renderMeta(data);
    if (data.state === "done") state.sessionId = null;
  } catch (error) {
    $("#form-error").textContent = error.message;
  } finally {
    setBusy(false);
  }
}

async function submitProbe() {
  if (state.busy || !state.sessionId) return;
  const answer = $("#probe-answer").value.trim();
  $("#probe-error").textContent = "";
  if (!answer) { $("#probe-error").textContent = "请先回答追问。"; return; }
  setBusy(true);
  try {
    const data = await api("/api/probe", { session_id: state.sessionId, answer });
    renderTrace(data.trace);
    renderReply(data);
    renderDiagnosis({ ...data, answer: state.current?.answer || "" });
    renderPlan(data.plan);
    renderProbe(null, false);
    renderMeta(data);
    $("#probe-box").hidden = true;
    state.sessionId = null;
  } catch (error) {
    $("#probe-error").textContent = error.message;
  } finally {
    setBusy(false);
  }
}

/* -------------------------------- 教师视图 -------------------------------- */
function renderSummary(summary) {
  $("#summary-cards").innerHTML = `
    <div class="card"><small>证据总数</small><strong>${summary.total}</strong></div>
    <div class="card"><small>待复核</small><strong>${summary.pending_review}</strong></div>
    <div class="card"><small>已标记</small><strong>${summary.flagged}</strong></div>
    <div class="card"><small>证据接地率</small><strong>${(summary.grounded_rate * 100).toFixed(0)}%</strong></div>
    <div class="card"><small>P95 延迟</small><strong>${summary.latency_ms.p95}ms</strong></div>`;
  $("#teacher-pill").textContent = `${summary.total} 条记录`;
}

function renderEvidenceTable(items) {
  const body = $("#evidence-table tbody");
  body.innerHTML = items.map((item) => {
    const diag = item.diagnosis || {};
    const review = item.review || { status: "pending" };
    const statusText = { pending: "待复核", approved: "已通过", flagged: "已标记" }[review.status] || review.status;
    return `<tr>
      <td><code>${esc(item.evidence_id)}</code></td>
      <td>${esc(item.student_id)}</td>
      <td>${esc(diag.concept_name || "—")}<br><small class="muted">${(diag.confidence || 0).toFixed(2)}</small></td>
      <td>${(diag.confidence || 0).toFixed(2)}</td>
      <td><span class="status ${esc(review.status)}">${statusText}</span></td>
      <td>${esc(String(item.created_at || "").replace("T", " ").slice(5, 16))}</td>
      <td><code>${esc(String(item.trace_hash || "").slice(0, 8))}</code></td>
      <td>
        <button data-review="approved" data-id="${esc(item.evidence_id)}">通过</button>
        <button data-review="flagged" data-id="${esc(item.evidence_id)}">标记</button>
      </td>
    </tr>`;
  }).join("");
  body.querySelectorAll("button[data-review]").forEach((btn) => {
    btn.addEventListener("click", () => review(btn.dataset.id, btn.dataset.review));
  });
}

async function loadTeacher() {
  try {
    const [summary, listing] = await Promise.all([
      api("/api/teacher/summary"), api("/api/evidence?limit=50"),
    ]);
    renderSummary(summary);
    renderEvidenceTable(listing.items);
  } catch (error) {
    $("#teacher-pill").textContent = error.message;
  }
}

async function review(evidenceId, status) {
  try {
    await api("/api/review", { evidence_id: evidenceId, status, note: "教师视图操作" });
    await loadTeacher();
  } catch (error) {
    $("#teacher-pill").textContent = error.message;
  }
}

/* --------------------------------- 初始化 --------------------------------- */
const DEMO_ANSWERS = {
  overfit: "这是过拟合：训练集准确率 99%，验证集只有 78%，模型记住了训练样本里的噪声。我会用独立验证集比较加正则化前后的表现。",
  probe: "应该重复五次，比较均值和标准差再下结论。",
  leak: "可能是数据泄漏，预处理时用了全量数据算均值和方差，验证集也参与了标准化。",
};

async function init() {
  $("#submit").addEventListener("click", submitAnswer);
  $("#probe-submit").addEventListener("click", submitProbe);
  $("#tab-student").addEventListener("click", () => { location.hash = ""; setView("student"); });
  $("#tab-teacher").addEventListener("click", () => { location.hash = "teacher"; setView("teacher"); });
  $("#answer").addEventListener("input", (event) => {
    $("#char-count").textContent = `${event.target.value.length} / 2000`;
  });
  $("#fill-demo").addEventListener("click", () => {
    $("#answer").value = DEMO_ANSWERS.overfit;
    $("#char-count").textContent = `${DEMO_ANSWERS.overfit.length} / 2000`;
  });

  try {
    const health = await api("/api/health");
    $("#kb-pill").textContent = `知识库 ${health.kb.version} · ${health.kb.count} 条错因`;
    $("#footer-meta").textContent = `v${health.version} · ${health.kb.digest}`;
    $("#mode-tag").textContent = health.llm.enabled
      ? "● LLM 适配已启用" : "● 本地运行 · 确定性策略 · 无外部模型";
  } catch {
    $("#kb-pill").textContent = "服务未连接";
  }

  const params = new URLSearchParams(location.search);
  if (params.get("shot") === "1") document.body.classList.add("shot");
  if (location.hash === "#teacher") setView("teacher");
  const demo = params.get("demo");
  if (demo && DEMO_ANSWERS[demo]) {
    $("#answer").value = DEMO_ANSWERS[demo];
    $("#char-count").textContent = `${DEMO_ANSWERS[demo].length} / 2000`;
    await submitAnswer();
  }
}

init();
