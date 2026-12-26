// Incidents: searchable, filterable table with selection, export and import.
import { api } from "../api.js";
import { h, icon, select, fmtDateTime, chip, priorityChip, statusChip, toast, debounce, download } from "../dom.js";
import { state, on } from "../state.js";
import { openIncidentForm, openIncidentDetail } from "../incident_ui.js";
import { openImportDialog } from "../import_ui.js";

const PAGE = 50;
const f = { q: "", category: "", priority: "", status: "", source: "", date_from: "", date_to: "", has_coords: "", sort: "event_desc" };
let offset = 0, total = 0, items = [];
const selected = new Set();

export function initIncidents() {
  const m = state.meta;
  const q = h("input", { type: "search", placeholder: "Search narrative, location or reference", id: "inc-q" });
  const mk = (key, options) => {
    const el = select(options, f[key]);
    el.addEventListener("change", () => { f[key] = el.value; offset = 0; load(); });
    return el;
  };
  const from = h("input", { type: "date" }), to = h("input", { type: "date" });
  for (const [el, key] of [[from, "date_from"], [to, "date_to"]]) el.addEventListener("change", () => { f[key] = el.value; offset = 0; load(); });
  q.addEventListener("input", debounce(() => { f.q = q.value.trim(); offset = 0; load(); }, 300));
  const wrap = (label, el, cls) => h("label", { class: `field ${cls || ""}` }, h("span", null, label), el);
  document.getElementById("inc-filters").replaceChildren(
    wrap("Search", h("div", { class: "inline-field" }, q), "grow"),
    wrap("Category", mk("category", [["", "All"], ...Object.entries(m.categories)])),
    wrap("Priority", mk("priority", [["", "All"], ...Object.entries(m.priorities)])),
    wrap("Status", mk("status", [["", "All"], ...Object.entries(m.statuses)])),
    wrap("Source", mk("source", [["", "All"], ...Object.entries(m.sources)])),
    wrap("From", from), wrap("To", to),
    wrap("Coordinates", mk("has_coords", [["", "Any"], ["yes", "With coordinates"], ["no", "Without coordinates"]])),
    wrap("Sort", mk("sort", [["event_desc", "Newest first"], ["event_asc", "Oldest first"], ["priority", "Priority"], ["updated_desc", "Recently updated"], ["ref", "Reference"]])),
  );
  document.getElementById("inc-add").addEventListener("click", () => openIncidentForm(null));
  document.getElementById("inc-import").addEventListener("click", openImportDialog);
  document.getElementById("inc-export-csv").addEventListener("click", () => exportRecords("csv"));
  document.getElementById("inc-export-json").addEventListener("click", () => exportRecords("json"));
  on("data", () => { if (!document.getElementById("view-incidents").classList.contains("hidden")) load(); else stale = true; });
  load();
}

let stale = false;
export function onShowIncidents() { if (stale) { stale = false; load(); } }

function params() {
  const p = {};
  for (const [k, v] of Object.entries(f)) if (v && k !== "sort") p[k] = v;
  return p;
}

function exportRecords(fmt) {
  const p = selected.size ? { ids: [...selected].join(",") } : params();
  download(api.url("/api/export", { ...p, format: fmt, sort: f.sort }));
  toast(selected.size ? `Exporting ${selected.size} selected records (${fmt.toUpperCase()})` : `Exporting ${total} filtered records (${fmt.toUpperCase()})`, "ok");
}

async function load() {
  const table = document.getElementById("inc-table");
  try {
    const r = await api.get("/api/incidents", { ...params(), sort: f.sort, limit: PAGE, offset });
    total = r.total; items = r.items;
    render(table);
  } catch (err) {
    table.replaceChildren(h("tbody", null, h("tr", { class: "static" }, h("td", { colspan: 9 }, h("div", { class: "notice err" }, icon("i-alert"), err.message)))));
  }
}

function render(table) {
  const all = h("input", { type: "checkbox", title: "Select all on this page", "aria-label": "Select all on this page" });
  all.checked = items.length > 0 && items.every((i) => selected.has(i.id));
  all.addEventListener("change", () => { for (const i of items) all.checked ? selected.add(i.id) : selected.delete(i.id); render(table); });
  const head = h("thead", null, h("tr", null, h("th", null, all), ...["Reference", "Date / time", "Category", "Priority", "Status", "Location", "Coords", "Source"].map((t) => h("th", null, t))));
  const rows = items.map((inc) => {
    const cb = h("input", { type: "checkbox", "aria-label": `Select ${inc.ref}` });
    cb.checked = selected.has(inc.id);
    cb.addEventListener("click", (e) => e.stopPropagation());
    cb.addEventListener("change", () => { cb.checked ? selected.add(inc.id) : selected.delete(inc.id); updatePager(); });
    const tr = h("tr", null, h("td", null, cb), h("td", { class: "mono nowrap" }, inc.ref),
      h("td", { class: "nowrap" }, fmtDateTime(inc.event_time), inc.occurred_at ? null : h("span", { class: "muted small", title: "Occurrence time unknown; reported time shown" }, " (rep.)")),
      h("td", { class: "nowrap" }, inc.category_label), h("td", null, priorityChip(inc.priority, inc.priority_label)),
      h("td", null, statusChip(inc.status, inc.status_label)), h("td", { class: "trunc", title: inc.location_text || "" }, inc.location_text || "—"),
      h("td", null, inc.has_coords ? chip("Yes", "p-low") : chip("None")),
      h("td", null, chip(inc.source_label, `src-${inc.source}`)));
    tr.addEventListener("click", () => openIncidentDetail(inc.id));
    return tr;
  });
  const bodyRows = rows.length ? rows : [h("tr", { class: "static" }, h("td", { colspan: 9 }, h("div", { class: "empty-state" }, icon("i-list"),
    h("p", null, total === 0 && !Object.keys(params()).length ? "No incidents stored yet. Add an incident, import a file, or load demo data from Settings." : "No incidents match these filters."))))];
  table.replaceChildren(head, h("tbody", null, bodyRows));
  updatePager();
}

function updatePager() {
  const pager = document.getElementById("inc-pager");
  const prev = h("button", { class: "btn btn-sm", type: "button", disabled: offset === 0 }, "Previous");
  const next = h("button", { class: "btn btn-sm", type: "button", disabled: offset + PAGE >= total }, "Next");
  prev.addEventListener("click", () => { offset = Math.max(0, offset - PAGE); load(); });
  next.addEventListener("click", () => { offset += PAGE; load(); });
  const clearSel = h("button", { class: "btn btn-sm btn-ghost", type: "button" }, "Clear selection");
  clearSel.addEventListener("click", () => { selected.clear(); render(document.getElementById("inc-table")); });
  pager.replaceChildren(
    h("span", null, total ? `${offset + 1}–${Math.min(offset + PAGE, total)} of ${total}` : "0 records"),
    selected.size ? h("span", { class: "chip s-new" }, `${selected.size} selected — export uses the selection`) : h("span", { class: "muted" }, "Export uses the current filters (or the selected rows)."),
    ...(selected.size ? [clearSel] : []),
    h("span", { class: "grow" }), prev, next);
}
