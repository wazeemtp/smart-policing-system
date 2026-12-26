// Hotspot analysis screen: configurable parameters, map, ranked list and contributing records.
import { api } from "../api.js";
import { h, icon, select, fmtDateTime, fmtShort, priorityChip, toast, field } from "../dom.js";
import { state, on, catLabel, presetRange, dataChanged } from "../state.js";
import { createIncidentMap, renderLegend } from "../map.js";
import { openIncidentDetail } from "../incident_ui.js";

let map, inputs, result = null, selectedKey = null, stale = false;

export function initHotspots() {
  const m = state.meta;
  const p = m.hotspot_params;
  inputs = {
    method: select([["dbscan", "Density clusters (DBSCAN)"], ["grid", "Grid cells"]], p.method),
    radius_m: h("input", { type: "number", min: 25, max: 5000, step: 25, value: p.radius_m }),
    cell_m: h("input", { type: "number", min: 50, max: 10000, step: 50, value: p.cell_m }),
    min_points: h("input", { type: "number", min: 2, max: 500, value: p.min_points }),
    medium_at: h("input", { type: "number", min: 2, max: 5000, value: p.medium_at }),
    high_at: h("input", { type: "number", min: 2, max: 10000, value: p.high_at }),
    preset: select([["all", "All time"], ["7d", "Last 7 days"], ["30d", "Last 30 days"], ["90d", "Last 90 days"], ["custom", "Custom"]], state.filters.preset),
    date_from: h("input", { type: "date", value: state.filters.date_from }),
    date_to: h("input", { type: "date", value: state.filters.date_to }),
    category: select([["", "All categories"], ...Object.entries(m.categories)], state.filters.category),
    priority: select([["", "All priorities"], ...Object.entries(m.priorities)], state.filters.priority),
  };
  const radiusField = field("Neighbourhood radius (m)", inputs.radius_m, { hint: "Records within this distance are neighbours." });
  const cellField = field("Grid cell size (m)", inputs.cell_m, { hint: "Square cells; clusters on cell edges may split." });
  const toggleMethod = () => {
    radiusField.classList.toggle("hidden", inputs.method.value !== "dbscan");
    cellField.classList.toggle("hidden", inputs.method.value !== "grid");
  };
  inputs.method.addEventListener("change", () => { toggleMethod(); recalc(); });
  inputs.preset.addEventListener("change", () => {
    if (inputs.preset.value !== "custom") { const [a, b] = presetRange(inputs.preset.value); inputs.date_from.value = a; inputs.date_to.value = b; recalc(); }
  });
  for (const k of ["date_from", "date_to"]) inputs[k].addEventListener("change", () => { inputs.preset.value = "custom"; recalc(); });
  for (const k of ["category", "priority"]) inputs[k].addEventListener("change", recalc);
  const run = h("button", { class: "btn btn-primary", type: "button" }, icon("i-refresh"), "Recalculate");
  const saveDefault = h("button", { class: "btn btn-sm", type: "button" }, "Use as default");
  run.addEventListener("click", recalc);
  saveDefault.addEventListener("click", async () => {
    try {
      await api.put("/api/settings", { "hotspot.params": hotspotParams() });
      state.meta.hotspot_params = hotspotParams();
      toast("Hotspot parameters saved as default (dashboard uses them)", "ok");
      dataChanged("hotspot-params");
    } catch (err) { toast(err.fields ? Object.values(err.fields).join(" ") : err.message, "err"); }
  });
  document.getElementById("hs-controls").replaceChildren(
    h("h2", null, "Parameters"),
    field("Method", inputs.method), radiusField, cellField,
    field("Minimum records per hotspot", inputs.min_points),
    h("div", { class: "set-row" }, field("Medium from", inputs.medium_at), field("High from", inputs.high_at)),
    h("h2", { style: { marginTop: "4px" } }, "Filters"),
    field("Period", inputs.preset), h("div", { class: "set-row" }, field("From", inputs.date_from), field("To", inputs.date_to)),
    field("Category", inputs.category), field("Priority", inputs.priority),
    h("div", { class: "btn-row" }, run, saveDefault),
    h("div", { class: "rules", id: "hs-rules" }));
  toggleMethod();
  map = createIncidentMap(document.getElementById("hs-map"), {
    overlayEl: document.getElementById("hs-map-overlay"),
    onSelectHotspot: (hs) => selectHotspot(hs.key),
    onOpenIncident: (id) => openIncidentDetail(id),
    onSelectIncident: () => {},
  });
  on("data", () => { if (isVisible()) recalc(); else stale = true; });
  recalc();
}

function isVisible() { return !document.getElementById("view-hotspots").classList.contains("hidden"); }

export function onShowHotspots() {
  if (!map) return;
  setTimeout(() => { map.refreshSize(); if (stale) { stale = false; recalc(); } }, 30);
}

function hotspotParams() {
  return { method: inputs.method.value, radius_m: Number(inputs.radius_m.value), cell_m: Number(inputs.cell_m.value),
    min_points: Number(inputs.min_points.value), medium_at: Number(inputs.medium_at.value), high_at: Number(inputs.high_at.value) };
}

function filterParams() {
  return { date_from: inputs.date_from.value, date_to: inputs.date_to.value, category: inputs.category.value, priority: inputs.priority.value };
}

async function recalc() {
  const list = document.getElementById("hs-list");
  map.setLoading(true);
  try {
    const params = { ...filterParams(), ...hotspotParams() };
    const [pts, res] = await Promise.all([api.get("/api/map/points", filterParams()), api.get("/api/hotspots", params)]);
    result = res;
    map.setLoading(false);
    map.setPoints(pts.points);
    map.setHotspots(res);
    renderLegend(document.getElementById("hs-legend"), res.params);
    if (!pts.points.length) map.setEmpty([h("strong", null, "No incidents with coordinates for these filters"), h("div", { class: "small" }, `${pts.without_coords} matching records have no coordinates.`)]);
    else map.fit();
    renderRules(res);
    renderList(res);
  } catch (err) {
    map.setError(err.message, recalc);
    list.replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), err.message));
  }
}

function renderRules(res) {
  const s = res.summary;
  document.getElementById("hs-rules").replaceChildren(
    h("div", { class: "section-title" }, "How intensity is assigned"), h("div", null, res.rules),
    h("div", { class: "section-title" }, "This calculation"),
    h("div", null, `${s.records_with_valid_coords} of ${s.records_considered} filtered records have valid coordinates; ${s.missing_coords} missing and ${s.invalid_coords} invalid were excluded. ${s.records_in_hotspots} are in hotspots, ${s.isolated_records} are isolated.`),
    h("div", { class: "section-title" }, "Interpretation limits"), h("ul", null, res.caveats.map((c) => h("li", null, c))));
}

function renderList(res) {
  const list = document.getElementById("hs-list");
  const s = res.summary;
  const head = h("div", null, h("h2", null, `${s.hotspot_count} hotspot${s.hotspot_count === 1 ? "" : "s"}`),
    h("div", { class: "muted small" }, `High ${s.intensity.high} · Medium ${s.intensity.medium} · Low ${s.intensity.low} · method ${res.method}`));
  if (!res.hotspots.length) {
    list.replaceChildren(head, h("div", { class: "empty-state" }, icon("i-flame"), h("p", null, "No group of nearby records reaches the minimum size. Lower the minimum or widen the radius / date range.")));
    return;
  }
  const items = res.hotspots.map((hs) => {
    const b = h("button", { class: `hs-item ${hs.key === selectedKey ? "selected" : ""}`, type: "button", dataset: { key: hs.key } },
      h("div", { class: "hs-top" }, h("strong", null, hs.id), h("span", { class: `int-badge int-${hs.intensity}` }, hs.intensity), h("span", { class: "hs-count" }, String(hs.count))),
      h("div", { class: "small" }, hs.top_location || "Unnamed location"),
      h("div", { class: "muted small" }, Object.entries(hs.categories).slice(0, 3).map(([c, n]) => `${catLabel(c)} ${n}`).join(" · ")));
    b.addEventListener("click", () => selectHotspot(hs.key));
    return b;
  });
  list.replaceChildren(head, ...items, h("div", { id: "hs-detail" }));
  if (selectedKey && res.hotspots.some((x) => x.key === selectedKey)) selectHotspot(selectedKey);
}

async function selectHotspot(key) {
  selectedKey = key;
  const hs = result?.hotspots.find((x) => x.key === key);
  if (!hs) return;
  for (const el of document.querySelectorAll(".hs-item")) el.classList.toggle("selected", el.dataset.key === key);
  map.focusHotspot(hs);
  const detail = document.getElementById("hs-detail");
  detail.replaceChildren(h("div", { class: "section-title" }, `${hs.id} — contributing records (${hs.count})`), h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Loading…"));
  try {
    const r = await api.get("/api/incidents", { ids: hs.incident_ids.join(","), limit: 500 });
    const rows = r.items.map((inc) => {
      const tr = h("tr", null, h("td", { class: "mono nowrap" }, inc.ref), h("td", { class: "nowrap small", title: fmtDateTime(inc.event_time) }, fmtShort(inc.event_time)), h("td", null, inc.category_label), h("td", null, priorityChip(inc.priority, inc.priority_label)));
      tr.addEventListener("click", () => openIncidentDetail(inc.id));
      return tr;
    });
    detail.replaceChildren(h("div", { class: "section-title" }, `${hs.id} — contributing records (${hs.count})`),
      h("dl", { class: "kv small" }, h("dt", null, "Centre"), h("dd", { class: "mono" }, `${hs.centroid.lat}, ${hs.centroid.lon}`),
        h("dt", null, "Time window"), h("dd", null, `${fmtDateTime(hs.time_window.first)} → ${fmtDateTime(hs.time_window.last)}`)),
      h("table", { class: "data-table compact" }, h("tbody", null, rows)));
    detail.scrollIntoView({ block: "nearest" });
  } catch (err) { detail.replaceChildren(h("div", { class: "notice err" }, err.message)); }
}
