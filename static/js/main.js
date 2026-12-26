// Application bootstrap: metadata, router, clock and status indicators.
import { api } from "./api.js";
import { h, icon, toast } from "./dom.js";
import { state, emit, on } from "./state.js";
import { initDashboard, onShowDashboard } from "./views/dashboard.js";
import { initIncidents, onShowIncidents } from "./views/incidents.js";
import { initAnalysis, onShowAnalysis } from "./views/analysis.js";
import { initHotspots, onShowHotspots } from "./views/hotspots.js";
import { initReports, onShowReports } from "./views/reports.js";
import { initSettings, onShowSettings } from "./views/settings.js";

const VIEWS = {
  dashboard: { init: initDashboard, show: onShowDashboard },
  incidents: { init: initIncidents, show: onShowIncidents },
  analysis: { init: initAnalysis, show: onShowAnalysis },
  hotspots: { init: initHotspots, show: onShowHotspots },
  reports: { init: initReports, show: onShowReports },
  settings: { init: initSettings, show: onShowSettings },
};
const initialised = new Set();

function route() {
  const name = (location.hash.replace(/^#\/?/, "").split("?")[0] || "dashboard");
  const view = VIEWS[name] ? name : "dashboard";
  for (const el of document.querySelectorAll(".view")) el.classList.toggle("hidden", el.dataset.view !== view);
  for (const a of document.querySelectorAll(".nav a")) {
    const active = a.dataset.nav === view;
    a.classList.toggle("active", active);
    if (active) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  if (!initialised.has(view)) {
    initialised.add(view);
    try { VIEWS[view].init(); } catch (e) { console.error(e); toast(`Could not initialise ${view}: ${e.message}`, "err"); }
  }
  try { VIEWS[view].show && VIEWS[view].show(); } catch (e) { console.error(e); }
  document.title = `${view[0].toUpperCase() + view.slice(1)} — SMART POLICING SYSTEM`;
}

function startClock() {
  const t = document.querySelector("#clock .clock-time");
  const d = document.querySelector("#clock .clock-date");
  const tick = () => {
    const now = new Date();
    t.textContent = now.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
    d.textContent = now.toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short", year: "numeric" });
  };
  tick();
  setInterval(tick, 1000);
}

function setPill(el, cls, label, title, kind) {
  el.querySelector(".dot").className = `dot ${cls}`;
  el.querySelector(".label").textContent = label;
  el.title = title || label;
  const k = el.querySelector(".kind");
  if (k) { k.textContent = kind ? kind.toUpperCase() : ""; k.className = `kind ${kind === "cloud" ? "cloud" : ""}`; }
}

let lastBackendOk = true;
async function refreshStatus() {
  const backend = document.getElementById("backend-status");
  const llmPill = document.getElementById("llm-status");
  const banner = document.getElementById("global-banner");
  try {
    const health = await api.get("/api/health");
    setPill(backend, health.status === "ok" ? "ok" : "warn", "Backend online", `Database ${health.components.database.ok ? "OK" : "unavailable"} · v${health.version}`);
    if (!lastBackendOk) { banner.classList.add("hidden"); document.body.classList.remove("has-banner"); }
    lastBackendOk = true;
  } catch (err) {
    setPill(backend, "err", "Backend offline", err.message);
    banner.className = "banner err"; banner.replaceChildren(icon("i-alert"), h("span", null, "The application server is not responding. Restart it with START_SMART_POLICING.bat, then reload this page."));
    document.body.classList.add("has-banner");
    lastBackendOk = false;
    return;
  }
  try {
    const llm = await api.get("/api/llm/status");
    state.llm = llm;
    let cls = "ok", label = `${llm.kind === "local" ? "Ollama" : llm.label.replace(" (OpenAI-compatible)", "")}: ${llm.model || "no model"}`;
    // Keep the pill label short; the full error is in the tooltip and on the Settings page.
    if (llm.kind === "local" && llm.reachable === false) { cls = "err"; label = "Ollama unreachable · AI off"; }
    else if (llm.kind === "local" && !llm.model) { cls = "warn"; label = "Ollama: no model selected"; }
    else if (llm.error) { cls = "warn"; label = llm.kind === "local" ? `Ollama: ${llm.error}` : `${llm.label}: ${llm.error}`; }
    else if (llm.kind === "cloud" && llm.reachable === null) { cls = "warn"; label = `${llm.label}: ${llm.model} (untested)`; }
    setPill(llmPill, cls, label, `${llm.label} at ${llm.host}${llm.error ? " — " + llm.error : ""}`, llm.kind);
    emit("llm", llm);
  } catch (err) {
    setPill(llmPill, "err", "AI status unknown", err.message);
  }
}

async function boot() {
  startClock();
  try {
    state.meta = await api.get("/api/meta");
  } catch (err) {
    document.getElementById("app").replaceChildren(h("div", { class: "panel pad", style: { maxWidth: "560px", margin: "40px auto" } },
      h("h1", null, "Cannot reach the application server"), h("p", null, err.message),
      h("p", { class: "muted" }, "Start the server with START_SMART_POLICING.bat and reload this page.")));
    return;
  }
  document.getElementById("backend-status").addEventListener("click", () => { location.hash = "#/settings"; });
  document.getElementById("llm-status").addEventListener("click", () => { location.hash = "#/settings"; });
  window.addEventListener("hashchange", route);
  on("settings-changed", refreshStatus);
  route();
  refreshStatus();
  setInterval(refreshStatus, 30000);
}

boot();
