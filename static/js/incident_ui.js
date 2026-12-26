// Incident dialogs: create/edit form (with coordinate picker), detail view, FIR draft editor, cloud consent.
/* global L */
import { api, ApiError } from "./api.js";
import { h, icon, field, select, openModal, confirmDialog, toast, showFieldErrors, fmtDateTime, chip,
  priorityChip, statusChip, nowLocalInput } from "./dom.js";
import { state, dataChanged, emit, catLabel } from "./state.js";

function opts(obj, { blank } = {}) {
  const list = Object.entries(obj || {});
  return blank ? [["", blank], ...list] : list;
}

function pickerMap(container, latInput, lonInput) {
  const center = state.meta?.map?.default_center || [20, 78];
  const map = L.map(container, { zoomControl: true }).setView(center, 12);
  container.classList.add("dark-tiles");
  L.tileLayer(state.meta?.map?.tile_url, { maxZoom: 19, attribution: state.meta?.map?.attribution, referrerPolicy: "strict-origin-when-cross-origin" }).addTo(map);
  let marker = null;
  const place = (lat, lon, pan) => {
    if (marker) marker.setLatLng([lat, lon]);
    else marker = L.marker([lat, lon], { icon: L.divIcon({ html: '<div class="inc-marker p-medium selected"></div>', className: "", iconSize: [14, 14], iconAnchor: [7, 7] }) }).addTo(map);
    if (pan) map.setView([lat, lon], Math.max(map.getZoom(), 15));
  };
  map.on("click", (e) => {
    latInput.value = e.latlng.lat.toFixed(6);
    lonInput.value = e.latlng.lng.toFixed(6);
    place(e.latlng.lat, e.latlng.lng, false);
  });
  const sync = () => {
    const lat = parseFloat(latInput.value), lon = parseFloat(lonInput.value);
    if (Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180) place(lat, lon, true);
    else if (marker) { marker.remove(); marker = null; }
  };
  latInput.addEventListener("change", sync); lonInput.addEventListener("change", sync);
  setTimeout(() => { map.invalidateSize(); sync(); }, 60);
  return { clear: () => { if (marker) { marker.remove(); marker = null; } } };
}

export function openIncidentForm(existing, { prefill, onSaved, saveHandler, title } = {}) {
  const v = { ...(prefill || {}), ...(existing || {}) };
  const m = state.meta;
  const inputs = {
    narrative: h("textarea", { rows: 5, maxlength: m.limits.narrative, required: true }, v.narrative || ""),
    category: select(opts(m.categories, { blank: "Select category…" }), v.category || ""),
    priority: select(opts(m.priorities), v.priority || "medium"),
    status: select(opts(m.statuses), v.status || "new"),
    occurred_at: h("input", { type: "datetime-local", value: (v.occurred_at || "").slice(0, 16) }),
    reported_at: h("input", { type: "datetime-local", value: (v.reported_at || nowLocalInput()).slice(0, 16) }),
    location_text: h("input", { type: "text", maxlength: 300, value: v.location_text || "", placeholder: "e.g. Near the market gate (fictional)" }),
    latitude: h("input", { type: "number", step: "0.000001", min: -90, max: 90, value: v.latitude ?? "", placeholder: "Unknown" }),
    longitude: h("input", { type: "number", step: "0.000001", min: -180, max: 180, value: v.longitude ?? "", placeholder: "Unknown" }),
    external_ref: h("input", { type: "text", maxlength: 64, value: v.external_ref || "" }),
  };
  const mapBox = h("div", { class: "picker-map" });
  const clearBtn = h("button", { class: "btn btn-sm", type: "button" }, "Clear coordinates");
  const form = h("form", { class: "form-grid", novalidate: true },
    field("Narrative / description *", inputs.narrative, { full: true, name: "narrative", hint: "Use fictional content only. Stored verbatim." }),
    field("Category *", inputs.category, { name: "category" }),
    field("Priority", inputs.priority, { name: "priority" }),
    field("Occurred at (if known)", inputs.occurred_at, { name: "occurred_at" }),
    field("Reported at", inputs.reported_at, { name: "reported_at" }),
    field("Location description", inputs.location_text, { full: true, name: "location_text" }),
    field("Latitude", inputs.latitude, { name: "latitude" }),
    field("Longitude", inputs.longitude, { name: "longitude" }),
    h("div", { class: "full" }, h("div", { class: "row-between", style: { marginTop: 0, marginBottom: "6px" } },
      h("span", { class: "muted small" }, "Click the map to set coordinates. Leave empty if the location is unknown — coordinates are never guessed."), clearBtn), mapBox),
    field("Status", inputs.status, { name: "status" }),
    field("External reference (optional)", inputs.external_ref, { name: "external_ref" }),
  );
  const save = h("button", { class: "btn btn-primary", type: "submit" }, existing ? "Save changes" : "Create incident");
  const cancel = h("button", { class: "btn", type: "button" }, "Cancel");
  const dlg = openModal({ title: title || (existing ? `Edit ${existing.ref}` : "Add incident"), body: form, footer: [cancel, save], size: "wide" });
  const picker = pickerMap(mapBox, inputs.latitude, inputs.longitude);
  clearBtn.addEventListener("click", () => { inputs.latitude.value = ""; inputs.longitude.value = ""; picker.clear(); });
  cancel.addEventListener("click", dlg.close);
  save.addEventListener("click", (e) => { e.preventDefault(); submit(); });
  form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });

  async function submit() {
    const payload = {};
    for (const [k, el] of Object.entries(inputs)) payload[k] = el.value === "" ? null : el.value;
    payload.latitude = payload.latitude === null ? null : Number(payload.latitude);
    payload.longitude = payload.longitude === null ? null : Number(payload.longitude);
    save.disabled = true;
    try {
      let saved;
      if (saveHandler) saved = await saveHandler(payload);
      else if (existing) saved = await api.patch(`/api/incidents/${existing.id}`, payload);
      else saved = await api.post("/api/incidents", payload);
      dlg.close();
      toast(`${existing ? "Saved" : "Created"} ${saved.ref}`, "ok");
      dataChanged(existing ? "update" : "create");
      if (onSaved) onSaved(saved);
    } catch (err) {
      if (err instanceof ApiError && err.fields) showFieldErrors(form, err.fields);
      else toast(err.message, "err");
    } finally { save.disabled = false; }
  }
  return dlg;
}

export async function openIncidentDetail(id) {
  let inc;
  try { inc = await api.get(`/api/incidents/${id}`); } catch (err) { toast(err.message, "err"); return; }
  const m = state.meta;
  const statusSel = select(opts(m.statuses), inc.status);
  const kv = h("dl", { class: "kv" },
    h("dt", null, "Reference"), h("dd", { class: "mono" }, inc.ref + (inc.external_ref ? ` (external: ${inc.external_ref})` : "")),
    h("dt", null, "Category"), h("dd", null, inc.category_label),
    h("dt", null, "Priority"), h("dd", null, priorityChip(inc.priority, inc.priority_label)),
    h("dt", null, "Status"), h("dd", null, h("div", { class: "inline-field" }, statusSel)),
    h("dt", null, "Occurred"), h("dd", null, inc.occurred_at ? fmtDateTime(inc.occurred_at) : "Unknown"),
    h("dt", null, "Reported"), h("dd", null, fmtDateTime(inc.reported_at)),
    h("dt", null, "Location"), h("dd", null, inc.location_text || "Not recorded"),
    h("dt", null, "Coordinates"), h("dd", { class: "mono" }, inc.has_coords ? `${inc.latitude.toFixed(6)}, ${inc.longitude.toFixed(6)}` : "Not recorded (not shown on map)"),
    h("dt", null, "Source"), h("dd", null, chip(inc.source_label, `src-${inc.source}`), inc.source_detail ? h("span", { class: "muted small" }, " ", inc.source_detail) : null),
    h("dt", null, "Created / updated"), h("dd", { class: "small" }, `${fmtDateTime(inc.created_at)} / ${fmtDateTime(inc.updated_at)}`),
  );
  const body = h("div", { style: { display: "flex", flexDirection: "column", gap: "12px" } },
    inc.source === "demo" ? h("div", { class: "notice info" }, icon("i-info"), m.demo_label) : null,
    kv,
    h("div", null, h("div", { class: "section-title" }, "Narrative (original)"), h("div", { class: "narrative-box" }, inc.narrative)),
    inc.analysis ? analysisSummary(inc.analysis) : null);
  const del = h("button", { class: "btn btn-danger", type: "button" }, "Delete");
  const edit = h("button", { class: "btn", type: "button" }, "Edit");
  const firBtn = h("button", { class: "btn", type: "button" }, icon("i-doc"), "FIR-style draft");
  const mapBtn = h("button", { class: "btn", type: "button", disabled: !inc.has_coords, title: inc.has_coords ? "" : "No coordinates recorded" }, icon("i-pin"), "Show on map");
  const close = h("button", { class: "btn btn-primary", type: "button" }, "Close");
  const dlg = openModal({ title: `Incident ${inc.ref}`, body, size: "wide",
    footer: [h("div", { class: "left" }, del, edit, firBtn, mapBtn), close] });
  close.addEventListener("click", dlg.close);
  statusSel.addEventListener("change", async () => {
    try {
      await api.patch(`/api/incidents/${inc.id}/status`, { status: statusSel.value });
      toast(`Status updated to ${m.statuses[statusSel.value]}`, "ok");
      dataChanged("status");
    } catch (err) { toast(err.message, "err"); statusSel.value = inc.status; }
  });
  edit.addEventListener("click", () => { dlg.close(); openIncidentForm(inc, { onSaved: (s) => openIncidentDetail(s.id) }); });
  firBtn.addEventListener("click", () => { dlg.close(); openFirEditor(inc.id); });
  mapBtn.addEventListener("click", () => { dlg.close(); emit("show-on-map", inc.id); });
  del.addEventListener("click", async () => {
    const ok = await confirmDialog({ title: "Delete incident", danger: true, confirmText: "Delete permanently",
      message: h("div", null, `Delete ${inc.ref} (${inc.category_label})? This cannot be undone. Export or back up first if you need a copy.`) });
    if (!ok) return;
    try {
      await api.del(`/api/incidents/${inc.id}`, { confirm: "yes" });
      dlg.close(); toast(`Deleted ${inc.ref}`, "ok"); dataChanged("delete");
    } catch (err) { toast(err.message, "err"); }
  });
}

function analysisSummary(a) {
  const f = a.fields || {};
  const rows = [["Summary", f.summary], ["Category", f.category], ["Location", f.location], ["Date/time", f.date_time], ["Priority (provisional)", f.priority]];
  return h("div", null,
    h("div", { class: "section-title" }, `Saved AI analysis metadata (${a.schema}, ${a.provider || "?"} / ${a.model || "?"})`),
    h("table", { class: "data-table compact" }, h("tbody", null, rows.map(([label, v]) =>
      h("tr", { class: "static" }, h("td", { class: "muted" }, label), h("td", null, v?.label || v?.value || "—"),
        h("td", null, v ? chip(v.status, `st-${v.status}`) : null))))),
    h("div", { class: "muted small", style: { marginTop: "4px" } }, a.disclaimer || ""));
}

export async function openFirEditor(incidentId) {
  let data;
  try { data = await api.get(`/api/fir/${incidentId}`); } catch (err) { toast(err.message, "err"); return; }
  const saved = data.draft?.data || {};
  const hasSaved = !!data.draft;
  const values = hasSaved ? saved : { ...data.suggestions };
  const inputs = {};
  const grid = h("div", { class: "form-grid" });
  for (const [key, label] of Object.entries(data.fields)) {
    let el;
    if (key === "info_type") el = select([["", "Not specified"], ["written", "Written"], ["oral", "Oral"]], values[key] || "");
    else if (["accused_details", "delay_reason", "properties", "complainant_address"].includes(key)) el = h("textarea", { rows: 2 }, values[key] || "");
    else el = h("input", { type: "text", value: values[key] || "" });
    inputs[key] = el;
    grid.appendChild(field(label, el, { name: key, full: el.tagName === "TEXTAREA" }));
  }
  const frame = h("iframe", { class: "fir-frame", title: "FIR-style draft preview", src: `/fir/${incidentId}` });
  const body = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
    h("div", { class: "notice err" }, icon("i-alert"), h("strong", null, data.disclaimer)),
    h("div", { class: "notice info" }, icon("i-info"), h("span", null,
      "Template ", h("code", null, data.template_version), ". District, police station, FIR number, Acts/Sections, diary entry, action taken, officer and court despatch are always left blank. Use synthetic details only.",
      !hasSaved && Object.keys(data.suggestions || {}).length ? " Some fields were pre-filled from the saved AI analysis — review them before saving." : "")),
    grid, h("div", { class: "section-title" }, "Preview"), frame);
  const saveBtn = h("button", { class: "btn btn-primary", type: "button" }, "Save draft details");
  const printBtn = h("a", { class: "btn", href: `/fir/${incidentId}`, target: "_blank", rel: "noopener" }, icon("i-printer"), "Open print view / Save as PDF");
  const close = h("button", { class: "btn", type: "button" }, "Close");
  const dlg = openModal({ title: `FIR-style draft — ${data.ref}`, body, size: "wide", footer: [h("div", { class: "left" }, printBtn), close, saveBtn] });
  close.addEventListener("click", dlg.close);
  saveBtn.addEventListener("click", async () => {
    const payload = {};
    for (const [k, el] of Object.entries(inputs)) payload[k] = el.value;
    try {
      await api.put(`/api/fir/${incidentId}`, payload);
      toast("Draft details saved", "ok");
      frame.src = `/fir/${incidentId}?t=${Date.now()}`;
    } catch (err) {
      if (err.fields) showFieldErrors(grid, err.fields); else toast(err.message, "err");
    }
  });
}

// Explicit confirmation before any content is sent to a cloud provider.
const consentKey = "sps-cloud-consent";
export function requireCloudConsent(what) {
  const llm = state.llm;
  if (!llm || llm.kind !== "cloud") return Promise.resolve(false);
  const remembered = sessionStorage.getItem(consentKey) === `${llm.provider}|${llm.host}|${llm.model}`;
  if (remembered && what !== "analysis") return Promise.resolve(true);
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    const remember = h("input", { type: "checkbox" });
    const items = what === "analysis"
      ? ["The full complaint narrative you entered."]
      : ["Your question and recent conversation.", "Statistics computed from the current dashboard filter.",
         llm.narratives_shared ? "Up to 10 matching record lines including narrative excerpts." : "Up to 10 matching record lines (reference, date, category, priority, status, location text — no narratives)."];
    const body = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
      h("div", { class: "notice warn" }, icon("i-cloud"), h("div", null,
        h("strong", null, `Send data to ${llm.label}?`),
        h("div", null, `Destination: ${llm.host} · model ${llm.model || "(none set)"}`))),
      h("div", null, "The following will leave this computer:"), h("ul", { class: "plain" }, items.map((t) => h("li", null, t))),
      h("div", { class: "muted small" }, "Do not send real personal or sensitive information. Switch to Local Ollama in Settings to keep data on this computer."),
      what === "analysis" ? null : h("label", { class: "toggle" }, remember, "Don't ask again for chat in this browser session"));
    const ok = h("button", { class: "btn btn-primary", type: "button" }, "Send to cloud provider");
    const cancel = h("button", { class: "btn", type: "button" }, "Cancel");
    const dlg = openModal({ title: "Cloud data-sharing confirmation", size: "narrow", body, footer: [cancel, ok], onClose: () => finish(null) });
    ok.addEventListener("click", () => {
      if (remember.checked) sessionStorage.setItem(consentKey, `${llm.provider}|${llm.host}|${llm.model}`);
      finish(true); dlg.close();
    });
    cancel.addEventListener("click", () => { finish(null); dlg.close(); });
  });
}

export { catLabel };
