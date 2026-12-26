// Settings: provider selection, Ollama discovery, cloud credentials, map, data and system health.
import { api } from "../api.js";
import { h, icon, select, field, toast, fmtBytes, confirmDialog, download, showFieldErrors } from "../dom.js";
import { state, emit, dataChanged } from "../state.js";
import { openImportDialog } from "../import_ui.js";

let data = null;
let cloudTab = "anthropic";

export function initSettings() { load(); }
export function onShowSettings() { if (data) load(); }

async function load() {
  try {
    data = await api.get("/api/settings");
    render();
  } catch (err) {
    document.getElementById("settings-body").replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), err.message));
  }
}

async function saveSettings(changes, okMsg, root) {
  try {
    data = await api.put("/api/settings", changes);
    toast(okMsg || "Settings saved", "ok");
    emit("settings-changed");
    return true;
  } catch (err) {
    if (err.fields && root) showFieldErrors(root, err.fields);
    toast(err.fields ? Object.values(err.fields).join(" ") : err.message, "err");
    return false;
  }
}

function card(title, ic, ...children) {
  return h("section", { class: "panel set-card" }, h("h2", null, icon(ic), title), ...children);
}

function render() {
  const s = data.settings;
  document.getElementById("set-version").textContent = `Version ${data.system.version}`;
  document.getElementById("settings-body").replaceChildren(
    providerCard(s), ollamaCard(s), cloudCard(s), aiOptionsCard(s), dataCard(), mapCard(s), healthCard());
}

// ------------------------------------------------------------------ provider
function providerCard(s) {
  const active = data.active_provider;
  const sel = select(Object.entries(data.providers).map(([k, p]) => [k, `${p.label} (${p.kind})`]), s["llm.provider"]);
  const save = h("button", { class: "btn btn-primary", type: "button" }, "Activate provider");
  const status = h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Checking provider status…");
  save.addEventListener("click", async () => {
    const target = data.providers[sel.value];
    if (target.kind === "cloud") {
      const ok = await confirmDialog({ title: "Switch to a cloud provider?", confirmText: `Use ${target.label}`,
        message: h("div", null, h("p", null, `AI requests will be sent to ${target.host} instead of staying on this computer.`),
          h("p", { class: "muted small" }, "Each chat or analysis request will still ask for confirmation before data is sent.")) });
      if (!ok) { sel.value = s["llm.provider"]; return; }
    }
    if (await saveSettings({ "llm.provider": sel.value }, `Active provider: ${target.label}`)) render();
  });
  api.get("/api/llm/status").then((st) => {
    state.llm = st; emit("llm", st);
    const ok = st.reachable !== false && !st.error;
    status.className = `notice ${ok ? (st.reachable ? "ok" : "info") : st.reachable === false ? "err" : "warn"}`;
    status.replaceChildren(icon(ok ? "i-check" : "i-alert"), h("div", null,
      h("strong", null, `${st.label} — ${st.kind === "local" ? "LOCAL (data stays on this computer)" : "CLOUD (data leaves this computer)"}`),
      h("div", null, `Endpoint: ${st.host} · Model: ${st.model || "none selected"}${st.version ? ` · Ollama ${st.version}` : ""}`),
      st.error ? h("div", null, st.error) : st.kind === "cloud" && st.reachable === null ? h("div", null, "Connection not tested yet — use Test connection below.") : null));
  }).catch((err) => { status.className = "notice err"; status.textContent = err.message; });
  return card("Active AI provider", "i-ai",
    h("p", { class: "muted small" }, "Local Ollama is the default. The application never switches providers on its own; a failed cloud connection does not affect the local provider."),
    h("div", { class: "inline-field" }, sel, save), status,
    h("div", { class: "muted small" }, `Currently active: ${active.label} · ${active.model || "no model"}`));
}

// ------------------------------------------------------------------ ollama
function ollamaCard(s) {
  const url = h("input", { type: "url", value: s["ollama.url"], placeholder: "http://127.0.0.1:11434" });
  const modelSel = select([[s["ollama.model"] || "", s["ollama.model"] ? `${s["ollama.model"]} (saved)` : "— refresh to list installed models —"]], s["ollama.model"] || "");
  const saveUrl = h("button", { class: "btn", type: "button" }, "Save endpoint");
  const test = h("button", { class: "btn", type: "button" }, "Test connection");
  const refresh = h("button", { class: "btn", type: "button" }, icon("i-refresh"), "Refresh models");
  const saveModel = h("button", { class: "btn btn-primary", type: "button" }, "Use selected model");
  const out = h("div");
  const root = h("div");
  saveUrl.addEventListener("click", () => saveSettings({ "ollama.url": url.value }, "Ollama endpoint saved", root).then((ok) => ok && refreshModels()));
  test.addEventListener("click", () => testProvider("ollama", out));
  refresh.addEventListener("click", refreshModels);
  saveModel.addEventListener("click", async () => {
    if (!modelSel.value) { toast("Select an installed model first.", "warn"); return; }
    if (await saveSettings({ "ollama.model": modelSel.value }, `Ollama model set to ${modelSel.value}`)) refreshModels();
  });
  async function refreshModels() {
    out.replaceChildren(h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Contacting Ollama…"));
    try {
      const r = await api.get("/api/llm/models", { provider: "ollama" });
      const current = data.settings["ollama.model"];
      modelSel.replaceChildren(...(r.models.length ? r.models : []).map((m) => {
        const o = h("option", { value: m.name }, `${m.name}${m.parameter_size ? ` · ${m.parameter_size}` : ""}${m.size_bytes ? ` · ${fmtBytes(m.size_bytes)}` : ""}`);
        if (m.name === current) o.selected = true;
        return o;
      }));
      if (!r.models.length) {
        modelSel.appendChild(h("option", { value: "" }, "No models installed"));
        out.replaceChildren(h("div", { class: "notice warn" }, icon("i-alert"), h("div", null, "Ollama is running but has no models. In a Windows Command Prompt run for example ",
          h("code", null, "ollama pull llama3.2:3b"), " (model names and hardware needs vary), then press Refresh models.")));
      } else {
        const installed = r.models.some((m) => m.name === current);
        out.replaceChildren(h("div", { class: `notice ${installed ? "ok" : "warn"}` }, icon(installed ? "i-check" : "i-info"),
          `${r.count} model${r.count === 1 ? "" : "s"} installed.${current ? (installed ? ` Selected: ${current}.` : ` Saved model '${current}' is not installed — choose another.`) : " Select one and press Use selected model."}`));
        if (!current || !installed) modelSel.value = r.models[0].name;
      }
      emit("settings-changed");
    } catch (err) {
      out.replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), h("div", null, err.message,
        h("div", { class: "small" }, "Start Ollama on this computer (Start menu → Ollama, or run 'ollama serve'), then press Refresh models. The rest of the application keeps working without it."))));
    }
  }
  root.append(field("Ollama endpoint", h("div", { class: "inline-field" }, url, saveUrl), { name: "ollama.url", hint: "Default http://127.0.0.1:11434 (Ollama on this computer)." }),
    field("Installed model", h("div", { class: "inline-field" }, modelSel, refresh), {}),
    h("div", { class: "btn-row" }, saveModel, test), out);
  setTimeout(refreshModels, 0);
  return card("Local Ollama", "i-chip", root);
}

async function testProvider(name, out) {
  out.replaceChildren(h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Testing connection…"));
  try {
    const r = await api.post("/api/llm/test", { provider: name });
    out.replaceChildren(h("div", { class: `notice ${r.ok ? (r.model_listed === false ? "warn" : "ok") : "err"}` }, icon(r.ok ? "i-check" : "i-alert"),
      h("div", null, r.message, r.ok ? h("div", { class: "small" }, `${r.models_visible} models visible · ${r.latency_ms} ms${r.version ? ` · version ${r.version}` : ""}`) : null)));
    emit("settings-changed");
  } catch (err) { out.replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), err.message)); }
}

// ------------------------------------------------------------------ cloud
const CLOUD_HINTS = {
  openai: { model: "e.g. gpt-6-luna (any model ID your account can use)", url: "https://api.openai.com/v1 or another OpenAI-compatible base URL ending in /v1" },
  anthropic: { model: "e.g. claude-sonnet-5-5 or claude-haiku-5-5", url: "https://api.anthropic.com" },
  nvidia: { model: "e.g. meta/llama-3.3-70b-instruct", url: "https://integrate.api.nvidia.com/v1" },
};

function cloudCard(s) {
  const tabs = h("div", { class: "tabs" });
  const pane = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });
  const renderPane = () => {
    tabs.replaceChildren(...["openai", "anthropic", "nvidia"].map((p) => {
      const b = h("button", { type: "button", class: p === cloudTab ? "active" : "" }, data.providers[p].label.replace(" (OpenAI-compatible)", ""));
      b.addEventListener("click", () => { cloudTab = p; renderPane(); });
      return b;
    }));
    const p = cloudTab;
    const sec = data.secrets[p];
    const url = h("input", { type: "url", value: s[`${p}.base_url`] });
    const model = h("input", { type: "text", value: s[`${p}.model`], placeholder: CLOUD_HINTS[p].model, list: `models-${p}` });
    const dl = h("datalist", { id: `models-${p}` });
    const key = h("input", { type: "password", autocomplete: "off", placeholder: sec.configured ? `Stored: ${sec.masked}` : "Paste API key" });
    const saveCfg = h("button", { class: "btn btn-primary", type: "button" }, "Save URL and model");
    const saveKey = h("button", { class: "btn", type: "button" }, "Save key");
    const removeKey = h("button", { class: "btn btn-danger", type: "button", disabled: sec.source !== "file" }, "Remove stored key");
    const list = h("button", { class: "btn", type: "button" }, "List models");
    const test = h("button", { class: "btn", type: "button" }, "Test connection");
    const out = h("div");
    const root = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });
    saveCfg.addEventListener("click", async () => { if (await saveSettings({ [`${p}.base_url`]: url.value, [`${p}.model`]: model.value }, "Cloud provider settings saved", root)) renderPane(); });
    saveKey.addEventListener("click", async () => {
      if (!key.value.trim()) { toast("Paste an API key first.", "warn"); return; }
      try {
        const r = await api.post("/api/settings/secret", { provider: p, api_key: key.value.trim() });
        data.secrets = r.secrets; key.value = "";
        toast("API key stored on the server side (never sent back to the browser)", "ok");
        renderPane(); emit("settings-changed");
      } catch (err) { toast(err.fields ? Object.values(err.fields).join(" ") : err.message, "err"); }
    });
    removeKey.addEventListener("click", async () => {
      const ok = await confirmDialog({ title: "Remove API key", danger: true, confirmText: "Remove key", message: `Delete the stored ${data.providers[p].label} key from this computer?` });
      if (!ok) return;
      try {
        const r = await api.del(`/api/settings/secret/${p}`);
        data.secrets = r.secrets; toast(r.note || "API key removed", r.note ? "warn" : "ok"); renderPane(); emit("settings-changed");
      } catch (err) { toast(err.message, "err"); }
    });
    list.addEventListener("click", async () => {
      out.replaceChildren(h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Listing models…"));
      try {
        const r = await api.get("/api/llm/models", { provider: p });
        dl.replaceChildren(...r.models.map((m) => h("option", { value: m.name })));
        out.replaceChildren(h("div", { class: "notice ok" }, icon("i-check"), `${r.count} models available — start typing in the model field to pick one.`));
      } catch (err) { out.replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), err.message)); }
    });
    test.addEventListener("click", () => testProvider(p, out));
    root.append(
      field("API base URL", url, { name: `${p}.base_url`, hint: CLOUD_HINTS[p].url }),
      field("Model name", h("div", null, model, dl), { name: `${p}.model`, hint: "Type the provider's model identifier exactly. Use List models to see what your key can access." }),
      h("div", { class: "btn-row" }, saveCfg, list),
      field("API key", h("div", { class: "inline-field" }, key, saveKey), { hint: sec.source === "environment" ? `Provided by environment variable ${sec.env_var} (remove it there).` : sec.configured ? `A key is stored (${sec.masked}).` : `Not configured. Alternatively set ${sec.env_var}.` }),
      h("div", { class: "btn-row" }, test, removeKey), out);
    pane.replaceChildren(root);
  };
  renderPane();
  return card("Cloud LLM providers (optional)", "i-cloud",
    h("div", { class: "notice warn" }, icon("i-alert"), h("span", null, "Cloud providers receive the content you send (questions, statistics, record lines or complaint narratives). Use synthetic data only and check the provider's terms. Keys are stored only on this computer, outside the application folder, and are never shown again in full.")),
    tabs, pane);
}

// ------------------------------------------------------------------ AI options
function aiOptionsCard(s) {
  const timeout = h("input", { type: "number", min: 10, max: 900, value: s["ai.timeout_s"] });
  const temp = h("input", { type: "number", min: 0, max: 1.5, step: 0.1, value: s["ai.temperature"] });
  const narr = h("input", { type: "checkbox" }); narr.checked = !!s["cloud.include_narratives"];
  const save = h("button", { class: "btn btn-primary", type: "button" }, "Save AI options");
  const root = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
    h("div", { class: "set-row" }, field("Inference time limit (seconds)", timeout, { name: "ai.timeout_s" }), field("Temperature (Ollama / OpenAI-compatible)", temp, { name: "ai.temperature" })),
    h("label", { class: "toggle" }, narr, "Allow narrative excerpts in chat context for cloud providers (off by default)"),
    h("div", { class: "btn-row" }, save));
  save.addEventListener("click", () => saveSettings({ "ai.timeout_s": Number(timeout.value), "ai.temperature": Number(temp.value), "cloud.include_narratives": narr.checked }, "AI options saved", root));
  return card("AI options", "i-settings", root);
}

// ------------------------------------------------------------------ map
function mapCard(s) {
  const url = h("input", { type: "url", value: s["map.tile_url"] });
  const attr = h("input", { type: "text", value: s["map.tile_attribution"] });
  const save = h("button", { class: "btn btn-primary", type: "button" }, "Save map tiles");
  const check = h("button", { class: "btn", type: "button" }, "Check tile server");
  const out = h("div");
  const root = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
    field("Tile URL template", url, { name: "map.tile_url", hint: "Needs internet. Must contain {z}, {x}, {y}. Respect the tile provider's usage policy." }),
    field("Attribution", attr, { name: "map.tile_attribution" }), h("div", { class: "btn-row" }, save, check), out);
  save.addEventListener("click", async () => { if (await saveSettings({ "map.tile_url": url.value, "map.tile_attribution": attr.value }, "Map tile settings saved — reload the page to apply", root)) location.reload(); });
  check.addEventListener("click", () => {
    out.replaceChildren(h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Loading a test tile…"));
    const img = new Image();
    const timer = setTimeout(() => { img.src = ""; done(false, "Timed out"); }, 8000);
    const done = (ok, why) => {
      clearTimeout(timer);
      out.replaceChildren(h("div", { class: `notice ${ok ? "ok" : "warn"}` }, icon(ok ? "i-check" : "i-alert"),
        ok ? "Tile server reachable from this browser." : `Tile server not reachable (${why}). The map still shows incidents, heatmap and hotspots on a blank background.`));
    };
    img.onload = () => done(true);
    img.onerror = () => done(false, "load error");
    img.src = s["map.tile_url"].replace("{s}", "a").replace("{z}", "1").replace("{x}", "1").replace("{y}", "0").replace("{r}", "") + `?t=${Date.now()}`;
  });
  const status = window.__tileStatus === "failed" ? h("div", { class: "notice warn" }, icon("i-alert"), "The dashboard map could not load tiles in this session.")
    : window.__tileStatus === "ok" ? h("div", { class: "notice ok" }, icon("i-check"), "Map tiles loaded in this session.") : null;
  if (status) root.insertBefore(status, root.firstChild);
  return card("Map tiles", "i-pin", root);
}

// ------------------------------------------------------------------ data
function dataCard() {
  const c = data.system.counts;
  const imp = h("button", { class: "btn", type: "button" }, icon("i-upload"), "Import CSV / JSON");
  const csv = h("button", { class: "btn", type: "button" }, icon("i-download"), "Export all (CSV)");
  const json = h("button", { class: "btn", type: "button" }, "Export all (JSON)");
  const backup = h("button", { class: "btn", type: "button" }, icon("i-database"), "Download database backup");
  const load = h("button", { class: "btn btn-primary", type: "button", disabled: c.demo > 0 }, "Load demo data");
  const reset = h("button", { class: "btn", type: "button", disabled: c.demo === 0 }, "Reset demo data");
  const remove = h("button", { class: "btn btn-danger", type: "button", disabled: c.demo === 0 }, "Remove demo data");
  imp.addEventListener("click", openImportDialog);
  csv.addEventListener("click", () => download("/api/export?format=csv"));
  json.addEventListener("click", () => download("/api/export?format=json"));
  backup.addEventListener("click", () => download("/api/backup"));
  const run = async (path, msg) => {
    try { const r = await api.post(path); toast(msg(r), "ok"); dataChanged("demo"); load.disabled = true; await reloadAfter(); }
    catch (err) { toast(err.message, "err"); }
  };
  load.addEventListener("click", () => run("/api/demo/load", (r) => r.status === "loaded" ? `Loaded ${r.inserted} synthetic records` : "Demo data already loaded"));
  reset.addEventListener("click", async () => {
    if (await confirmDialog({ title: "Reset demo data", message: "Remove the synthetic demo records and load a fresh copy? Your own and imported records are not touched." }))
      run("/api/demo/reset", (r) => `Demo data reset (${r.removed} removed, ${r.inserted} loaded)`);
  });
  remove.addEventListener("click", async () => {
    if (await confirmDialog({ title: "Remove demo data", danger: true, confirmText: "Remove", message: "Delete all synthetic demo records? Your own and imported records are not touched." }))
      run("/api/demo/remove", (r) => `Removed ${r.removed} demo records`);
  });
  return card("Data", "i-database",
    h("div", { class: "muted small" }, `${c.total} records: ${c.user} user-created, ${c.imported} imported, ${c.ai_analysis} from AI analysis, ${c.demo} synthetic demo.`),
    h("div", { class: "btn-row" }, imp, csv, json, backup),
    h("div", { class: "section-title", style: { margin: "4px 0 0" } }, "Synthetic demo dataset"),
    h("div", { class: "notice info" }, icon("i-info"), h("span", null, state.meta.demo_label, " Loading or resetting it never changes user-created or imported records.")),
    h("div", { class: "btn-row" }, load, reset, remove));
}

async function reloadAfter() { await load(); }

// ------------------------------------------------------------------ health
function healthCard() {
  const sys = data.system;
  const rows = [
    ["Application version", sys.version],
    ["Database", sys.integrity_ok ? "OK (integrity check passed)" : "Integrity check FAILED — restore a backup"],
    ["Database file", sys.database_path],
    ["Database size", fmtBytes(sys.database_size_bytes)],
    ["Schema version", String(sys.schema_version)],
    ["Data folder", sys.data_dir],
    ["Log folder", sys.log_dir],
    ["Credential file", `${sys.secrets_file} (only if a key was saved)`],
    ["Python", sys.python],
    ["Platform", sys.platform],
  ];
  const healthOut = h("pre", { class: "raw-output hidden" });
  const btn = h("button", { class: "btn btn-sm", type: "button" }, "Show /api/health");
  btn.addEventListener("click", async () => {
    try { healthOut.textContent = JSON.stringify(await api.get("/api/health"), null, 2); healthOut.classList.remove("hidden"); }
    catch (err) { toast(err.message, "err"); }
  });
  return h("section", { class: "panel set-card span-2" }, h("h2", null, icon("i-info"), "System health"),
    h("table", { class: "data-table compact health-table" }, h("tbody", null, rows.map(([k, v]) => h("tr", { class: "static" }, h("td", null, k), h("td", { class: k.includes("folder") || k.includes("file") ? "mono small" : "" }, v))))),
    h("div", { class: "muted small" }, "Back up by copying the data folder while the application is stopped, or use Download database backup above."),
    h("div", { class: "btn-row" }, btn), healthOut);
}
