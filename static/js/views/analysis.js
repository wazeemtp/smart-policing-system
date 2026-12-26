// AI complaint analysis: extraction -> validated result -> explicit review & save.
import { api, ApiError } from "../api.js";
import { fill, h, icon, chip, toast, field, select, showFieldErrors, nowLocalInput } from "../dom.js";
import { state, on, dataChanged } from "../state.js";
import { requireCloudConsent, openIncidentForm, openFirEditor } from "../incident_ui.js";

const SAMPLES = [
  ["Phone snatching", "Yesterday at about 8:30 pm the complainant was walking near the Riverside Market gate when two unidentified persons on a black scooter snatched a mobile phone from the complainant's hand and drove towards the bridge. The phone was worth about 15000 rupees. The complainant was not injured but was shaken."],
  ["House break-in", "The complainant returned home on Sunday evening and found the front door lock broken. A laptop, a gold chain and some cash were missing from the bedroom. A neighbour said she heard a loud noise around 3 pm but did not see anyone."],
  ["Online fraud", "The complainant received a call from someone claiming to be from a bank and was asked to share a one-time password to stop a card being blocked. After sharing it, 24000 rupees were debited from the account in two transactions. The caller's number is not known."],
];
let lastResult = null, running = false, controller = null;

export function initAnalysis() {
  const ta = document.getElementById("an-narrative");
  const count = document.getElementById("an-chars");
  ta.addEventListener("input", () => { count.textContent = `${ta.value.length} / 8000`; });
  document.getElementById("an-samples").replaceChildren(h("span", { class: "muted small" }, "Fictional samples:"),
    ...SAMPLES.map(([label, text]) => {
      const b = h("button", { class: "btn btn-sm", type: "button" }, label);
      b.addEventListener("click", () => { ta.value = text; ta.dispatchEvent(new Event("input")); });
      return b;
    }));
  document.getElementById("an-run").addEventListener("click", run);
  document.getElementById("an-manual").addEventListener("click", () => {
    openIncidentForm(null, { prefill: { narrative: ta.value }, title: "Create incident manually" });
  });
  on("llm", updateTag);
  updateTag(state.llm);
}

export function onShowAnalysis() { updateTag(state.llm); }

function updateTag(llm) {
  const tag = document.getElementById("an-provider");
  if (!tag || !llm) return;
  tag.textContent = `${llm.label} · ${llm.model || "no model selected"}`;
  tag.className = `provider-tag ${llm.kind === "cloud" ? "cloud" : ""} ${llm.error || llm.reachable === false ? "off" : ""}`;
  tag.title = llm.error || `${llm.kind} provider at ${llm.host}`;
}

async function run() {
  if (running) { if (controller) controller.abort(); return; }
  const ta = document.getElementById("an-narrative");
  const status = document.getElementById("an-status");
  const btn = document.getElementById("an-run");
  const narrative = ta.value.trim();
  if (narrative.length < 20) { status.className = "status-line err"; status.textContent = "Enter a narrative of at least 20 characters."; return; }
  const consent = await requireCloudConsent("analysis");
  if (consent === null) return;
  running = true; controller = new AbortController();
  btn.replaceChildren(icon("i-stop"), "Cancel");
  btn.classList.replace("btn-primary", "btn-danger");
  const started = Date.now();
  status.className = "status-line";
  status.replaceChildren(h("span", { class: "spinner" }), h("span", { id: "an-elapsed" }, `Analyzing with ${state.llm?.label || "AI"} (${state.llm?.model || "?"})… small local models can take a minute.`));
  const timer = setInterval(() => {
    const el = document.getElementById("an-elapsed");
    if (el) el.textContent = `Analyzing with ${state.llm?.label || "AI"} (${state.llm?.model || "?"})… ${Math.round((Date.now() - started) / 1000)} s`;
  }, 1000);
  try {
    const result = await api.post("/api/ai/analyze", { narrative, cloud_consent: consent === true }, { signal: controller.signal });
    lastResult = { result, narrative };
    status.className = "status-line";
    status.replaceChildren(icon("i-check"), `Extraction validated in ${(result.elapsed_ms / 1000).toFixed(1)} s. Review every field before saving.`);
    renderResult(result, narrative);
  } catch (err) {
    status.className = "status-line err";
    if (err.name === "AbortError") { status.textContent = "Cancelled. (The model may finish in the background; nothing was saved.)"; }
    else {
      status.replaceChildren(icon("i-alert"), h("span", null, err.message));
      renderError(err);
    }
  } finally {
    clearInterval(timer);
    running = false; controller = null;
    btn.replaceChildren(icon("i-ai"), "Analyze narrative");
    btn.classList.replace("btn-danger", "btn-primary");
  }
}

function renderError(err) {
  const box = document.getElementById("an-result");
  const raw = err instanceof ApiError ? err.details.raw_output : null;
  fill(box, h("div", { class: "notice err" }, icon("i-alert"), h("div", null, h("strong", null, "No validated result"), h("div", null, err.message))),
    h("p", { class: "muted small" }, "AI functions are unavailable or the model output could not be validated. You can retry, choose a different model in Settings, or create the incident manually."),
    raw ? h("details", null, h("summary", { class: "small muted" }, "Raw model output (not trusted, shown for diagnosis)"), h("pre", { class: "raw-output" }, raw)) : null);
}

function statusChipFor(s) {
  const label = { extracted: "Extracted", needs_review: "Needs review", unknown: "Unknown" }[s] || s;
  return chip(label, `st-${s}`);
}

function fieldCard(label, f, { wide, valueText } = {}) {
  if (!f) return null;
  const val = valueText ?? f.label ?? f.value;
  return h("div", { class: `fcard ${wide ? "wide" : ""}` },
    h("div", { class: "fc-label" }, label, statusChipFor(f.status)),
    h("div", { class: `fc-value ${val ? "" : "unknown"}` }, val || "Not stated in the narrative"),
    f.evidence ? h("div", { class: "fc-evidence" }, `“${f.evidence}”`, h("span", { class: "muted" }, f.evidence_source === "application" ? "  — located by application" : "  — quoted by model")) : null,
    f.notes && f.notes.length ? h("ul", { class: "fc-notes" }, f.notes.map((n) => h("li", null, n))) : null);
}

function renderResult(r, narrative) {
  const box = document.getElementById("an-result");
  const f = r.fields;
  const v = r.validation;
  const pr = f.priority;
  fill(box,
    h("div", { class: "result-head" }, h("h2", null, "Structured extraction"), chip(r.schema), chip(`${r.provider_label} · ${r.model}`),
      v.attempts > 1 ? chip("Repair retry used", "st-needs_review") : null, v.repaired_json ? chip("JSON repaired", "st-needs_review") : null),
    h("div", { class: "notice warn" }, icon("i-alert"), h("span", null, r.disclaimer)),
    v.warnings.length ? h("div", { class: "notice warn" }, icon("i-info"), h("div", null, v.warnings.map((w) => h("div", null, w)))) : null,
    h("div", { class: "field-cards", style: { marginTop: "10px" } },
      fieldCard("Incident summary", f.summary, { wide: true }),
      fieldCard("Reported category", f.category),
      fieldCard("Provisional priority (triage suggestion)", pr, { valueText: pr.value ? `${pr.value}${pr.reason ? " — " + pr.reason : ""}` : null }),
      fieldCard("Location mentioned", f.location),
      fieldCard("Date / time mentioned", f.date_time)),
    h("div", { class: "section-title" }, "Persons / roles mentioned"),
    r.persons.length ? h("ul", { class: "plain" }, r.persons.map((p) => h("li", null, h("strong", null, p.role), p.description ? ` — ${p.description}` : "", " ", statusChipFor(p.status),
      p.notes.length ? h("div", { class: "muted small" }, p.notes.join(" ")) : null))) : h("div", { class: "muted small" }, "None extracted."),
    h("div", { class: "section-title" }, "Property / items mentioned"),
    r.property.length ? h("ul", { class: "plain" }, r.property.map((p) => h("li", null, p.item, p.value ? ` (value stated: ${p.value})` : "", " ", statusChipFor(p.status),
      p.notes.length ? h("div", { class: "muted small" }, p.notes.join(" ")) : null))) : h("div", { class: "muted small" }, "None extracted."),
    h("div", { class: "section-title" }, "Missing information"),
    r.missing_information.length ? h("ul", { class: "plain" }, r.missing_information.map((t) => h("li", null, t))) : h("div", { class: "muted small" }, "None listed."),
    h("div", { class: "section-title" }, "Uncertain or ambiguous statements"),
    r.uncertain_statements.length ? h("ul", { class: "plain" }, r.uncertain_statements.map((t) => h("li", null, t))) : h("div", { class: "muted small" }, "None listed."),
    v.removed_content.length ? h("details", null, h("summary", { class: "small muted" }, `Removed fragments (${v.removed_content.length})`),
      h("ul", { class: "plain small" }, v.removed_content.map((x) => h("li", null, `${x.field}: ${x.type} “${x.text}”`)))) : null,
    saveForm(r, narrative));
}

function saveForm(r, narrative) {
  const m = state.meta;
  const f = r.fields;
  const inputs = {
    category: select([["", "Select category…"], ...Object.entries(m.categories)], f.category.value || ""),
    priority: select(Object.entries(m.priorities), f.priority.value || "unassessed"),
    location_text: h("input", { type: "text", maxlength: 300, value: f.location.value || "" }),
    occurred_at: h("input", { type: "datetime-local" }),
    reported_at: h("input", { type: "datetime-local", value: nowLocalInput() }),
    latitude: h("input", { type: "number", step: "0.000001", placeholder: "Unknown" }),
    longitude: h("input", { type: "number", step: "0.000001", placeholder: "Unknown" }),
  };
  const grid = h("div", { class: "form-grid" },
    field("Category *", inputs.category, { name: "category" }),
    field("Priority (your decision)", inputs.priority, { name: "priority" }),
    field("Location description", inputs.location_text, { name: "location_text", full: true }),
    field("Occurred at", inputs.occurred_at, { name: "occurred_at", hint: f.date_time.value ? `Narrative says: “${f.date_time.value}”` : "Not stated" }),
    field("Reported at", inputs.reported_at, { name: "reported_at" }),
    field("Latitude (optional)", inputs.latitude, { name: "latitude" }),
    field("Longitude (optional)", inputs.longitude, { name: "longitude" }));
  const save = h("button", { class: "btn btn-primary", type: "button" }, icon("i-check"), "Save as incident");
  const out = h("div");
  save.addEventListener("click", async () => {
    const payload = { narrative };
    for (const [k, el] of Object.entries(inputs)) payload[k] = el.value === "" ? null : el.value;
    if (payload.latitude !== null) payload.latitude = Number(payload.latitude);
    if (payload.longitude !== null) payload.longitude = Number(payload.longitude);
    save.disabled = true;
    try {
      const created = await api.post("/api/ai/analysis/save", { incident: payload, analysis: r });
      toast(`Saved ${created.ref} (source: from AI analysis)`, "ok");
      dataChanged("create");
      const fir = h("button", { class: "btn", type: "button" }, icon("i-doc"), "Open FIR-style draft");
      fir.addEventListener("click", () => openFirEditor(created.id));
      out.replaceChildren(h("div", { class: "notice ok" }, icon("i-check"), h("span", null, `Saved as ${created.ref}. The original narrative and the validated analysis metadata are stored.`)), h("div", { class: "btn-row", style: { marginTop: "6px" } }, fir));
    } catch (err) {
      if (err.fields) showFieldErrors(grid, err.fields); else toast(err.message, "err");
      save.disabled = false;
    }
  });
  return h("div", { class: "save-form" }, h("h2", null, "Review and save"),
    h("p", { class: "muted small" }, "The narrative is stored verbatim. Choose the category and priority yourself; coordinates are only stored if you enter them."),
    grid, h("div", { class: "btn-row", style: { marginTop: "10px" } }, save), out);
}
