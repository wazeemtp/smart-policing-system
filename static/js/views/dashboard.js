// Dashboard: incident feed, hotspot map, KPI cards, analytics row.
import { api } from "../api.js";
import { h, icon, clear, select, fmtShort, fmtDateTime, chip, priorityChip, statusChip, toast, debounce } from "../dom.js";
import { state, on, emit, setFilters, apiFilters, presetRange, dataChanged, catLabel, priLabel, statusLabel } from "../state.js";
import { createIncidentMap, renderLegend, INTENSITY_COLORS } from "../map.js";
import { timeChart, barChart, COLORS } from "../charts.js";
import { openIncidentForm, openIncidentDetail, openFirEditor } from "../incident_ui.js";
import { initChat } from "../chat.js";

let map, drawer, loadSeq = 0, lastHotspots = null, dbTotal = 0;

export function initDashboard() {
  buildFilters();
  map = createIncidentMap(document.getElementById("dash-map"), {
    overlayEl: document.getElementById("dash-map-overlay"),
    onSelectIncident: (id) => selectIncident(id, { fromMap: true }),
    onOpenIncident: (id) => openIncidentDetail(id),
    onSelectHotspot: (hs) => showHotspot(hs),
  });
  drawer = document.getElementById("dash-hotspot-drawer");
  renderLegend(document.getElementById("dash-legend"));
  for (const [id, layer] of [["lyr-heat", "heat"], ["lyr-markers", "markers"], ["lyr-hotspots", "hotspots"]]) {
    document.getElementById(id).addEventListener("change", (e) => map.setVisible(layer, e.target.checked));
  }
  document.getElementById("map-fit").addEventListener("click", () => map.fit());
  document.getElementById("map-refresh").addEventListener("click", () => load({ fit: false, announce: true }));
  document.getElementById("feed-add").addEventListener("click", () => openIncidentForm(null, { onSaved: (s) => setTimeout(() => selectIncident(s.id), 400) }));
  initChat();
  on("filters", () => load({ fit: true }));
  on("data", () => load({ fit: false }));
  on("show-on-map", (id) => { location.hash = "#/dashboard"; setTimeout(() => selectIncident(id), 350); });
  load({ fit: true });
}

// Re-query on every revisit so changes made in another tab (or a fresh demo load) show up.
let shown = false;
export function onShowDashboard() {
  if (!map) return;
  setTimeout(() => map.refreshSize(), 30);
  if (shown) load({ fit: false });
  shown = true;
}

function buildFilters() {
  const m = state.meta;
  const f = state.filters;
  const preset = select([["all", "All time"], ["7d", "Last 7 days"], ["30d", "Last 30 days"], ["90d", "Last 90 days"], ["custom", "Custom range"]], f.preset, { id: "flt-preset" });
  const from = h("input", { type: "date", id: "flt-from", value: f.date_from });
  const to = h("input", { type: "date", id: "flt-to", value: f.date_to });
  const cat = select([["", "All types"], ...Object.entries(m.categories)], f.category, { id: "flt-category" });
  const pri = select([["", "All priorities"], ...Object.entries(m.priorities)], f.priority, { id: "flt-priority" });
  const st = select([["", "All statuses"], ...Object.entries(m.statuses)], f.status, { id: "flt-status" });
  const wrap = (label, el, cls) => h("label", { class: `field ${cls || ""}` }, h("span", null, label), el);
  const box = document.getElementById("dash-filters");
  const fromField = wrap("From", from, "date-field"), toField = wrap("To", to, "date-field");
  const showDates = () => { for (const el of [fromField, toField]) el.classList.toggle("hidden", preset.value !== "custom"); };
  box.replaceChildren(wrap("Period", preset), wrap("Type", cat), fromField, toField, wrap("Priority", pri), wrap("Status", st));
  showDates();
  preset.addEventListener("sync", showDates);
  preset.addEventListener("change", () => {
    showDates();
    if (preset.value === "custom") { setFilters({ preset: "custom" }); return; }
    const [a, b] = presetRange(preset.value);
    from.value = a; to.value = b;
    setFilters({ preset: preset.value, date_from: a, date_to: b });
  });
  const dates = debounce(() => {
    if (from.value && to.value && from.value > to.value) { toast("The start date must be before the end date.", "warn"); return; }
    preset.value = from.value || to.value ? "custom" : "all";
    setFilters({ preset: preset.value, date_from: from.value, date_to: to.value });
  }, 350);
  from.addEventListener("change", dates); to.addEventListener("change", dates);
  cat.addEventListener("change", () => setFilters({ category: cat.value }));
  pri.addEventListener("change", () => setFilters({ priority: pri.value }));
  st.addEventListener("change", () => setFilters({ status: st.value }));
}

function syncFilterInputs() {
  const f = state.filters;
  const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
  set("flt-preset", f.preset); set("flt-from", f.date_from); set("flt-to", f.date_to);
  set("flt-category", f.category); set("flt-priority", f.priority); set("flt-status", f.status);
  document.getElementById("flt-preset")?.dispatchEvent(new Event("sync"));
}

async function load({ fit = false, announce = false } = {}) {
  const seq = ++loadSeq;
  const params = apiFilters();
  map.setLoading(true);
  try {
    const [feed, pts, hs, summary] = await Promise.all([
      api.get("/api/incidents", { ...params, limit: 150 }),
      api.get("/api/map/points", params),
      api.get("/api/hotspots", params),
      api.get("/api/analytics/summary", params),
    ]);
    if (seq !== loadSeq) return;
    dbTotal = summary.database_total;
    lastHotspots = hs;
    renderFeed(feed);
    map.setLoading(false);
    map.setPoints(pts.points);
    map.setHotspots(hs);
    renderLegend(document.getElementById("dash-legend"), hs.params);
    renderMapState(pts);
    renderKpis(summary, hs);
    renderCharts(summary, hs);
    emit("summary", summary);
    if (fit && pts.points.length) map.fit();
    if (state.selectedIncidentId) map.highlight(state.selectedIncidentId, { openPopup: false });
    if (announce) toast(`Recalculated: ${pts.plotted} mapped incidents, ${hs.summary.hotspot_count} hotspots`, "ok", 2500);
  } catch (err) {
    if (seq !== loadSeq) return;
    map.setError(err.message, () => load({ fit }));
    toast(err.message, "err");
  }
}

function renderMapState(pts) {
  const caption = document.getElementById("map-caption");
  caption.textContent = `${pts.plotted} mapped · ${pts.without_coords} without coordinates (not plotted)`;
  if (!pts.plotted) {
    const content = [h("div", { style: { fontWeight: 700, color: "#e3eaf5" } }, dbTotal ? "No incidents with coordinates match the filters" : "No incident records yet")];
    if (!dbTotal) {
      const demo = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "Load synthetic demo data");
      demo.addEventListener("click", loadDemo);
      content.push(h("div", { class: "small" }, "Add an incident with coordinates, import a CSV/JSON file, or load the synthetic demo dataset."), demo);
    } else if (pts.without_coords) {
      content.push(h("div", { class: "small" }, `${pts.without_coords} matching records have no coordinates. Locations are never guessed.`));
    }
    map.setEmpty(content);
  }
}

async function loadDemo() {
  try {
    const r = await api.post("/api/demo/load");
    toast(r.status === "loaded" ? `Loaded ${r.inserted} synthetic demo records` : "Demo data is already loaded", "ok");
    dataChanged("demo");
  } catch (err) { toast(err.message, "err"); }
}

function renderFeed(feed) {
  const list = document.getElementById("feed-list");
  document.getElementById("feed-count").textContent = String(feed.total);
  clear(list);
  if (!feed.items.length) {
    const box = h("div", { class: "empty-state" }, icon("i-list"));
    if (!dbTotal) {
      const demo = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "Load synthetic demo data");
      demo.addEventListener("click", loadDemo);
      box.append(h("p", null, "No incidents are stored yet. Add one, import a file, or load the synthetic demo dataset (clearly labelled, never mixed up with your records)."), demo);
    } else {
      const reset = h("button", { class: "btn btn-sm", type: "button" }, "Clear filters");
      reset.addEventListener("click", () => { setFilters({ preset: "all", date_from: "", date_to: "", category: "", priority: "", status: "" }); syncFilterInputs(); });
      box.append(h("p", null, "No incidents match the current filters."), reset);
    }
    list.appendChild(box);
  }
  for (const inc of feed.items) {
    const card = h("button", { class: `feed-card p-${inc.priority}${inc.id === state.selectedIncidentId ? " selected" : ""}`, type: "button", role: "listitem", dataset: { id: inc.id } },
      h("div", { class: "cat-icon", title: inc.category_label }, icon(`c-${inc.category}`)),
      h("div", { style: { minWidth: 0 } },
        h("div", { class: "fc-top" }, h("span", { class: "fc-ref" }, inc.ref), h("span", { class: "fc-time" }, fmtShort(inc.event_time))),
        h("div", { class: "fc-title" }, inc.category_label),
        h("div", { class: "fc-loc" }, icon("i-pin"), inc.has_coords ? (inc.location_text || "Location text not recorded") : h("span", { class: "nocoord" }, `${inc.location_text || "Location unknown"} · no coordinates`)),
        h("div", { class: "fc-chips" }, priorityChip(inc.priority, inc.priority_label), statusChip(inc.status, inc.status_label),
          inc.source === "demo" ? chip("Synthetic", "src-demo") : inc.source !== "user" ? chip(inc.source_label) : null)));
    card.addEventListener("click", () => selectIncident(inc.id));
    list.appendChild(card);
  }
  document.getElementById("feed-foot").textContent = feed.total > feed.items.length
    ? `Showing ${feed.items.length} most recent of ${feed.total}. Open Incidents for the full list.`
    : `${feed.total} incident${feed.total === 1 ? "" : "s"} in the current filter.`;
}

async function selectIncident(id, { fromMap = false } = {}) {
  state.selectedIncidentId = id;
  for (const el of document.querySelectorAll(".feed-card")) el.classList.toggle("selected", Number(el.dataset.id) === id);
  const card = document.querySelector(`.feed-card[data-id="${id}"]`);
  if (card && !fromMap) card.scrollIntoView({ block: "nearest", behavior: "smooth" });
  let inc;
  try { inc = await api.get(`/api/incidents/${id}`); } catch (err) { toast(err.message, "err"); return; }
  // The drawer already shows the record, so no marker popup (it would sit underneath the drawer).
  const onMap = inc.has_coords ? map.highlight(id, { openPopup: false }) : false;
  showIncidentDrawer(inc, onMap);
}

function drawerShell(title, onCloseFn) {
  const closeBtn = h("button", { class: "icon-btn", type: "button", title: "Close", style: { marginLeft: "auto", width: "26px", height: "26px" } }, icon("i-x"));
  const bodyEl = h("div", { class: "hd-body" });
  drawer.replaceChildren(h("div", { class: "hd-head" }, title, closeBtn), bodyEl);
  drawer.classList.remove("hidden");
  closeBtn.addEventListener("click", () => { drawer.classList.add("hidden"); if (onCloseFn) onCloseFn(); });
  return bodyEl;
}

function showIncidentDrawer(inc, onMap) {
  const body = drawerShell(h("div", null, h("div", { class: "mono small", style: { color: "#93c5fd" } }, inc.ref), h("strong", null, inc.category_label)),
    () => { state.selectedIncidentId = null; for (const el of document.querySelectorAll(".feed-card.selected")) el.classList.remove("selected"); map.highlight(null); });
  const open = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "Open full record");
  const firBtn = h("button", { class: "btn btn-sm", type: "button" }, icon("i-doc"), "FIR draft");
  open.addEventListener("click", () => openIncidentDetail(inc.id));
  firBtn.addEventListener("click", () => openFirEditor(inc.id));
  body.append(
    h("div", { style: { display: "flex", gap: "4px", flexWrap: "wrap" } }, priorityChip(inc.priority, inc.priority_label), statusChip(inc.status, inc.status_label),
      chip(inc.source_label, `src-${inc.source}`)),
    h("dl", { class: "kv" },
      h("dt", null, "When"), h("dd", null, fmtDateTime(inc.event_time) + (inc.occurred_at ? "" : " (reported)")),
      h("dt", null, "Where"), h("dd", null, inc.location_text || "Not recorded"),
      h("dt", null, "Map"), h("dd", null, onMap ? `${inc.latitude.toFixed(5)}, ${inc.longitude.toFixed(5)}` : inc.has_coords ? "Outside current filter" : "No coordinates — not plotted")),
    h("div", { class: "narrative-box small", style: { maxHeight: "180px" } }, inc.narrative),
    ...(inc.source === "demo" ? [h("div", { class: "muted small" }, state.meta.demo_label)] : []),
    h("div", { class: "btn-row" }, open, firBtn));
}

async function showHotspot(hs) {
  map.focusHotspot(hs);
  const body = drawerShell(h("div", null, h("strong", null, `Hotspot ${hs.id}`), " ", h("span", { class: `int-badge int-${hs.intensity}` }, hs.intensity)));
  const cats = Object.entries(hs.categories);
  const max = Math.max(...cats.map(([, n]) => n), 1);
  const list = h("div", { class: "mini-list" }, h("div", { class: "muted small" }, "Loading contributing records…"));
  body.append(
    h("dl", { class: "kv" },
      h("dt", null, "Records"), h("dd", null, `${hs.count} recorded incidents`),
      h("dt", null, "Near"), h("dd", null, hs.top_location || "Unnamed location"),
      h("dt", null, "Centre"), h("dd", { class: "mono small" }, `${hs.centroid.lat}, ${hs.centroid.lon}`),
      h("dt", null, "Extent"), h("dd", null, `${Math.round(hs.extent_m)} m from centre (${lastHotspots?.method || "dbscan"})`),
      h("dt", null, "First / last"), h("dd", { class: "small" }, `${fmtDateTime(hs.time_window.first)} → ${fmtDateTime(hs.time_window.last)}`)),
    h("div", { class: "section-title", style: { margin: "2px 0" } }, "Categories"),
    h("div", { class: "bar-list" }, cats.map(([c, n]) => h("div", { class: "bar-item" }, h("span", { class: "nowrap", style: { overflow: "hidden", textOverflow: "ellipsis" } }, catLabel(c)),
      h("div", { class: "bar-track" }, h("div", { class: "bar-fill", style: { width: `${(n / max) * 100}%` } })), h("span", { class: "mono" }, String(n))))),
    h("div", { class: "section-title", style: { margin: "2px 0" } }, "Contributing records"), list,
    h("div", { class: "muted small" }, "Counts reflect recorded incidents only and may be affected by reporting bias and sample size. Not a prediction."));
  try {
    const r = await api.get("/api/incidents", { ids: hs.incident_ids.join(","), limit: 500 });
    list.replaceChildren(...r.items.map((inc) => {
      const b = h("button", { class: "mini-item", type: "button" }, h("span", { class: "mono small", style: { color: "#93c5fd" } }, inc.ref),
        h("span", { class: "small", style: { flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" } }, inc.category_label),
        priorityChip(inc.priority, inc.priority_label));
      b.addEventListener("click", () => openIncidentDetail(inc.id));
      return b;
    }));
  } catch (err) { list.replaceChildren(h("div", { class: "small", style: { color: "#fca5a5" } }, err.message)); }
}

function kpiCard(cls, label, value, sub, ic) {
  return h("div", { class: `kpi ${cls}` }, h("div", { class: "kpi-label" }, icon(ic), label), h("div", { class: "kpi-value" }, String(value)), h("div", { class: "kpi-sub" }, sub));
}

function renderKpis(summary, hs) {
  const k = summary.kpis;
  const pct = (n) => (k.total ? `${Math.round((n / k.total) * 100)}% of filtered` : "no records");
  const int = hs.summary.intensity;
  document.getElementById("kpis").replaceChildren(
    kpiCard("k-total", "Total recorded", k.total, !k.total ? "no records yet" : k.missing_coords ? `${k.missing_coords} without coordinates` : "all have coordinates", "i-database"),
    kpiCard("k-high", "High priority", k.high_priority, pct(k.high_priority), "i-alert"),
    kpiCard("k-review", "Requires review", k.requires_review, "status New or Under review", "i-search"),
    kpiCard("k-hot", "Active hotspots", hs.summary.hotspot_count, `${int.high} high · ${int.medium} med · ${int.low} low`, "i-flame"));
}

function renderCharts(summary, hs) {
  timeChart(document.getElementById("ch-time"), summary.timeseries);
  document.getElementById("ts-caption").textContent = summary.timeseries.points.length ? `per ${summary.timeseries.bucket}` : "";
  const cats = [...summary.by_category].filter((c) => c.count > 0).sort((a, b) => b.count - a.count).slice(0, 6);
  barChart(document.getElementById("ch-category"), cats, { horizontal: true, emptyText: "No incidents" });
  barChart(document.getElementById("ch-priority"), summary.by_priority.filter((p) => p.count > 0 || p.key !== "unassessed"),
    { colors: { high: COLORS.high, medium: COLORS.medium, low: COLORS.low, unassessed: COLORS.unassessed }, emptyText: "No incidents" });
  const ints = ["high", "medium", "low"].map((k) => ({ key: k, label: k[0].toUpperCase() + k.slice(1), count: hs.summary.intensity[k] }));
  barChart(document.getElementById("ch-intensity"), ints, { colors: INTENSITY_COLORS, emptyText: "No hotspots meet the thresholds" });
  document.getElementById("hs-caption").textContent = `${hs.summary.records_in_hotspots} in hotspots · ${hs.summary.isolated_records} isolated`;
}

