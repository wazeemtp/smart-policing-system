// AI assistant chat: streams the model's explanation; computed facts are shown separately.
import { streamNdjson, api, ApiError } from "./api.js";
import { h, icon, toast } from "./dom.js";
import { state, apiFilters, on } from "./state.js";
import { requireCloudConsent } from "./incident_ui.js";

const EXAMPLES = [
  "Summarize the incidents recorded this week.",
  "Which calculated hotspot has the highest incident count?",
  "Compare the selected date range with the previous period.",
  "Explain the limitations of this heatmap.",
  "Suggest additional analyses for this data.",
];
const STORE = "sps-chat-history";
let history = [];
let busy = false, controller = null, currentRequest = null;

export function initChat() {
  const log = document.getElementById("chat-log");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("chat-input");
  document.getElementById("chat-examples").replaceChildren(...exampleButtons());
  try { history = JSON.parse(sessionStorage.getItem(STORE) || "[]"); } catch { history = []; }
  renderHistory(log);
  form.addEventListener("submit", (e) => { e.preventDefault(); send(); });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  document.getElementById("chat-stop").addEventListener("click", stop);
  document.getElementById("chat-clear").addEventListener("click", () => {
    history = []; sessionStorage.removeItem(STORE); renderHistory(log);
  });
  on("llm", updateProviderTag);
  updateProviderTag(state.llm);
}

function exampleButtons() {
  const input = document.getElementById("chat-input");
  return EXAMPLES.map((q) => {
    const b = h("button", { type: "button" }, q);
    b.addEventListener("click", () => { input.value = q; send(); });
    return b;
  });
}

function updateProviderTag(llm) {
  const tag = document.getElementById("chat-provider");
  if (!tag || !llm) return;
  const ok = llm.reachable !== false && !llm.error;
  tag.textContent = `${llm.kind === "cloud" ? "Cloud" : "Local"} · ${llm.model || "no model"}`;
  tag.className = `provider-tag ${llm.kind === "cloud" ? "cloud" : ""} ${ok ? "" : "off"}`;
  tag.title = llm.error || `${llm.label} at ${llm.host}`;
}

function persist() {
  sessionStorage.setItem(STORE, JSON.stringify(history.slice(-20)));
}

function renderHistory(log) {
  log.replaceChildren();
  document.getElementById("chat-examples").classList.toggle("hidden", !history.length);
  if (!history.length) {
    log.appendChild(h("div", { class: "chat-intro" },
      "Ask about the records in the current dashboard filter. Figures are computed by the application; the AI model only explains them.",
      h("div", { class: "chat-examples" }, exampleButtons())));
    return;
  }
  for (const m of history) {
    if (m.role === "user") log.appendChild(userMsg(m.content));
    else {
      const view = aiMsg();
      view.setMeta(m.meta);
      view.setText(m.content);
      if (m.error) view.setError(m.error);
      view.finish();
      log.appendChild(view.el);
    }
  }
  log.scrollTop = log.scrollHeight;
}

function userMsg(text) { return h("div", { class: "msg user" }, text); }

function aiMsg() {
  const facts = h("div", { class: "facts hidden" });
  const title = h("div", { class: "ai-title" }, icon("i-ai"), "AI interpretation");
  const typing = h("span", { class: "typing" }, h("i"), h("i"), h("i"));
  const text = h("div", { class: "ai-text" });
  const meta = h("div", { class: "ai-meta" });
  const el = h("div", { class: "msg ai" }, facts, title, text, typing, meta);
  let content = "";
  return {
    el,
    setMeta(m) {
      if (!m) return;
      facts.classList.remove("hidden");
      const lines = (m.headline && m.headline.length ? m.headline : []);
      const more = h("details", null, h("summary", { class: "small muted", style: { cursor: "pointer" } }, `All computed facts sent to the model (${m.facts?.length || 0})`),
        h("ul", { class: "plain small" }, (m.facts || []).map((f) => h("li", null, f))));
      facts.replaceChildren(h("div", { class: "facts-title" }, icon("i-database"), "Computed by application"),
        lines.length ? h("div", null, lines.map((l) => h("div", null, l))) : h("div", { class: "small muted" }, "See the computed facts below."), more);
      meta.textContent = `${m.provider_label}${m.model ? " · " + m.model : ""} (${m.kind}) · ${m.records_in_context} record lines in context${m.kind === "cloud" && !m.narratives_shared ? ", narratives withheld" : ""} · AI-generated, not an official instruction`;
    },
    append(t) { content += t; text.textContent = content; },
    setText(t) { content = t || ""; text.textContent = content; },
    setError(message) {
      el.classList.add("error-msg");
      text.textContent = (content ? content + "\n\n" : "") + `AI interpretation unavailable: ${message}`;
    },
    finish() { typing.remove(); if (!content && !el.classList.contains("error-msg")) title.remove(); },
    get content() { return content; },
  };
}

function setBusy(on) {
  busy = on;
  document.getElementById("chat-send").classList.toggle("hidden", on);
  document.getElementById("chat-stop").classList.toggle("hidden", !on);
  document.getElementById("chat-input").disabled = on;
}

async function stop() {
  if (controller) controller.abort();
  if (currentRequest) api.post("/api/ai/cancel", { request_id: currentRequest }).catch(() => {});
}

async function send() {
  const input = document.getElementById("chat-input");
  const log = document.getElementById("chat-log");
  const question = input.value.trim();
  if (!question || busy) return;
  const consent = await requireCloudConsent("chat");
  if (consent === null) return;
  if (!history.length) { log.replaceChildren(); document.getElementById("chat-examples").classList.remove("hidden"); }
  const priorHistory = history.filter((m) => !m.error).map((m) => ({ role: m.role, content: m.content })).slice(-6);
  history.push({ role: "user", content: question });
  log.appendChild(userMsg(question));
  input.value = "";
  const view = aiMsg();
  log.appendChild(view.el);
  log.scrollTop = log.scrollHeight;
  const record = { role: "assistant", content: "", meta: null };
  setBusy(true);
  controller = new AbortController();
  currentRequest = Math.random().toString(36).slice(2) + Date.now().toString(36);
  let errored = null;
  try {
    await streamNdjson("/api/ai/chat", { question, history: priorHistory, filters: apiFilters(), request_id: currentRequest, cloud_consent: consent === true },
      (ev) => {
        if (ev.type === "meta") { record.meta = ev; view.setMeta(ev); }
        else if (ev.type === "delta") { view.append(ev.text); log.scrollTop = log.scrollHeight; }
        else if (ev.type === "error") { errored = ev.message; }
      }, controller.signal);
  } catch (err) {
    if (err.name === "AbortError") errored = "Stopped by user.";
    else if (err instanceof ApiError && err.fields) errored = Object.values(err.fields).join(" ");
    else errored = err.message;
  } finally {
    setBusy(false); controller = null; currentRequest = null;
  }
  record.content = view.content;
  if (errored) { view.setError(errored); record.error = errored; }
  view.finish();
  history.push(record);
  persist();
  log.scrollTop = log.scrollHeight;
  if (errored && errored !== "Stopped by user.") toast("AI assistant: " + errored, "warn");
}
