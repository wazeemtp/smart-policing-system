// Reports: deterministic period summary, comparison, category/priority/hotspot tables, filtered records.
import { api } from "../api.js";
import { fill, h, icon, select, fmtDateTime, priorityChip, statusChip, chip, toast, download } from "../dom.js";
import { state, on, presetRange, catLabel } from "../state.js";
import { barChart, timeChart, COLORS } from "../charts.js";
import { openIncidentDetail } from "../incident_ui.js";

const f = { preset: "30d", date_from: "", date_to: "", category: "", priority: "", status: "", source: "" };
let stale = false;

export function initReports() {
  [f.date_from, f.date_to] = presetRange("30d");
  const m = state.meta;
  const preset = select([["7d", "Last 7 days"], ["30d", "Last 30 days"], ["90d", "Last 90 days"], ["all", "All time"], ["custom", "Custom"]], f.preset);
  const from = h("input", { type: "date", value: f.date_from }), to = h("input", { type: "date", value: f.date_to });
  preset.addEventListener("change", () => {
    f.preset = preset.value;
    if (preset.value !== "custom") { [f.date_from, f.date_to] = presetRange(preset.value); from.value = f.date_from; to.value = f.date_to; }
    load();
  });
  for (const [el, k] of [[from, "date_from"], [to, "date_to"]]) el.addEventListener("change", () => { f[k] = el.value; preset.value = "custom"; f.preset = "custom"; load(); });
  const mk = (k, options) => { const el = select(options, f[k]); el.addEventListener("change", () => { f[k] = el.value; load(); }); return el; };
  const wrap = (label, el) => h("label", { class: "field" }, h("span", null, label), el);
  document.getElementById("rep-filters").replaceChildren(wrap("Period", preset), wrap("From", from), wrap("To", to),
    wrap("Category", mk("category", [["", "All"], ...Object.entries(m.categories)])),
    wrap("Priority", mk("priority", [["", "All"], ...Object.entries(m.priorities)])),
    wrap("Status", mk("status", [["", "All"], ...Object.entries(m.statuses)])),
    wrap("Source", mk("source", [["", "All"], ...Object.entries(m.sources)])));
  document.getElementById("rep-print").addEventListener("click", () => window.print());
  document.getElementById("rep-export-csv").addEventListener("click", () => exp("csv"));
  document.getElementById("rep-export-json").addEventListener("click", () => exp("json"));
  on("data", () => { if (!document.getElementById("view-reports").classList.contains("hidden")) load(); else stale = true; });
  load();
}

export function onShowReports() { if (stale) { stale = false; load(); } }

function params() {
  const p = {};
  for (const k of ["date_from", "date_to", "category", "priority", "status", "source"]) if (f[k]) p[k] = f[k];
  return p;
}

function exp(fmt) { download(api.url("/api/export", { ...params(), format: fmt })); toast(`Export started (${fmt.toUpperCase()})`, "ok"); }

function table(headers, rows, cls = "") {
  return h("div", { class: "table-wrap" }, h("table", { class: `data-table compact ${cls}` },
    h("thead", null, h("tr", null, headers.map((x) => h("th", { class: x.num ? "num" : "" }, x.label ?? x)))),
    h("tbody", null, rows.length ? rows : [h("tr", { class: "static" }, h("td", { colspan: headers.length, class: "muted" }, "No data for this selection."))])));
}

async function load() {
  const body = document.getElementById("rep-body");
  body.replaceChildren(h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Computing report…"));
  try {
    const [s, recs] = await Promise.all([api.get("/api/analytics/summary", params()), api.get("/api/incidents", { ...params(), limit: 200 })]);
    render(body, s, recs);
  } catch (err) {
    body.replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), err.message));
  }
}

function render(body, s, recs) {
  const k = s.kpis, c = s.comparison, hs = s.hotspots;
  const pct = c.change_pct === null ? "n/a" : `${c.change_pct > 0 ? "+" : ""}${c.change_pct}%`;
  const deltaCls = c.change > 0 ? "delta-up" : c.change < 0 ? "delta-down" : "delta-flat";
  const period = `${s.filters.date_from || "first record"} → ${s.filters.date_to || "latest record"}`;
  const timeCanvas = h("canvas"), catCanvas = h("canvas"), priCanvas = h("canvas");
  const demoCount = s.by_source.find((x) => x.key === "demo")?.count || 0;
  fill(body,
    h("div", { class: "print-only" }, h("h1", null, "SMART POLICING SYSTEM — Report"), h("p", null, `Period ${period}. Generated ${new Date().toLocaleString()}.`)),
    demoCount ? h("div", { class: "notice info", style: { marginBottom: "12px" } }, icon("i-info"), `${demoCount} of ${k.total} records in this report are ${state.meta.demo_label}`) : null,
    h("div", { class: "report-grid" },
      h("div", { class: "panel report-card" }, h("h3", null, "Selected period"), h("div", { class: "stat-big" }, String(k.total)), h("div", { class: "muted small" }, period)),
      h("div", { class: "panel report-card" }, h("h3", null, "High priority"), h("div", { class: "stat-big", style: { color: "#fecaca" } }, String(k.high_priority)), h("div", { class: "muted small" }, `${k.requires_review} require review`)),
      h("div", { class: "panel report-card" }, h("h3", null, "Calculated hotspots"), h("div", { class: "stat-big", style: { color: "#fed7aa" } }, String(hs.summary.hotspot_count)),
        h("div", { class: "muted small" }, `High ${hs.summary.intensity.high} · Medium ${hs.summary.intensity.medium} · Low ${hs.summary.intensity.low}`)),
      h("div", { class: "panel report-card" }, h("h3", null, "Spatial coverage"), h("div", { class: "stat-big" }, String(s.spatial.with_coords)), h("div", { class: "muted small" }, `with coordinates · ${s.spatial.missing_coords} without (not mapped)`)),

      h("div", { class: "panel report-card span-2" }, h("h3", null, "Period comparison"),
        h("div", { class: "muted small", style: { marginBottom: "6px" } }, `Basis: ${c.basis} (${c.days} days)`),
        table(["Period", "From", "To", { label: "Incidents", num: true }], [
          h("tr", { class: "static" }, h("td", null, "Current"), h("td", null, c.current.from), h("td", null, c.current.to), h("td", { class: "num" }, String(c.current.count))),
          h("tr", { class: "static" }, h("td", null, "Previous"), h("td", null, c.previous.from), h("td", null, c.previous.to), h("td", { class: "num" }, String(c.previous.count))),
          h("tr", { class: "static" }, h("td", null, "Change"), h("td", { colspan: 2 }, c.note || ""), h("td", { class: `num ${deltaCls}` }, `${c.change > 0 ? "+" : ""}${c.change} (${pct})`)),
        ]),
        c.categories.length ? table(["Category", { label: "Previous", num: true }, { label: "Current", num: true }, { label: "Change", num: true }],
          c.categories.map((x) => h("tr", { class: "static" }, h("td", null, x.label), h("td", { class: "num" }, String(x.previous)), h("td", { class: "num" }, String(x.current)),
            h("td", { class: `num ${x.change > 0 ? "delta-up" : x.change < 0 ? "delta-down" : "delta-flat"}` }, `${x.change > 0 ? "+" : ""}${x.change}`)))) : null),
      h("div", { class: "panel report-card span-2" }, h("h3", null, `Incidents over time (per ${s.timeseries.bucket})`), h("div", { class: "chart-box tall" }, timeCanvas)),

      h("div", { class: "panel report-card span-2" }, h("h3", null, "Category summary"), h("div", { class: "chart-box tall" }, catCanvas),
        table(["Category", { label: "Count", num: true }, { label: "Share", num: true }], s.by_category.filter((x) => x.count).sort((a, b) => b.count - a.count).map((x) =>
          h("tr", { class: "static" }, h("td", null, x.label), h("td", { class: "num" }, String(x.count)), h("td", { class: "num" }, `${Math.round((x.count / Math.max(k.total, 1)) * 100)}%`))))),
      h("div", { class: "panel report-card span-2" }, h("h3", null, "Priority and status summary"), h("div", { class: "chart-box tall" }, priCanvas),
        table(["Priority", { label: "Count", num: true }], s.by_priority.map((x) => h("tr", { class: "static" }, h("td", null, priorityChip(x.key, x.label)), h("td", { class: "num" }, String(x.count))))),
        table(["Status", { label: "Count", num: true }], s.by_status.map((x) => h("tr", { class: "static" }, h("td", null, statusChip(x.key, x.label)), h("td", { class: "num" }, String(x.count)))))),

      h("div", { class: "panel report-card span-4" }, h("h3", null, "Hotspot summary"),
        h("div", { class: "muted small", style: { marginBottom: "6px" } }, hs.rules),
        table(["Hotspot", "Intensity", { label: "Records", num: true }, "Near", "Top categories", "First", "Last"], hs.top.map((x) =>
          h("tr", { class: "static" }, h("td", { class: "mono" }, x.id), h("td", null, h("span", { class: `int-badge int-${x.intensity}` }, x.intensity)), h("td", { class: "num" }, String(x.count)),
            h("td", null, x.top_location || "—"), h("td", null, Object.entries(x.categories).slice(0, 3).map(([cat, n]) => `${catLabel(cat)} ${n}`).join(", ")),
            h("td", { class: "nowrap" }, fmtDateTime(x.time_window.first)), h("td", { class: "nowrap" }, fmtDateTime(x.time_window.last))))),
        h("div", { class: "muted small", style: { marginTop: "6px" } }, "Hotspots summarise recorded incidents and may reflect reporting bias or small samples; they are not forecasts.")),

      h("div", { class: "panel report-card span-4" }, h("h3", null, `Filtered incidents (${recs.total}${recs.total > recs.items.length ? `, first ${recs.items.length} shown — export for all` : ""})`),
        table(["Reference", "Date / time", "Category", "Priority", "Status", "Location", "Source"], recs.items.map((inc) => {
          const tr = h("tr", null, h("td", { class: "mono" }, inc.ref), h("td", { class: "nowrap" }, fmtDateTime(inc.event_time)), h("td", null, inc.category_label),
            h("td", null, priorityChip(inc.priority, inc.priority_label)), h("td", null, statusChip(inc.status, inc.status_label)),
            h("td", { class: "trunc" }, inc.location_text || "—"), h("td", null, chip(inc.source_label, `src-${inc.source}`)));
          tr.addEventListener("click", () => openIncidentDetail(inc.id));
          return tr;
        })))));
  timeChart(timeCanvas, s.timeseries);
  barChart(catCanvas, s.by_category.filter((x) => x.count).sort((a, b) => b.count - a.count), { horizontal: true });
  barChart(priCanvas, s.by_priority, { colors: { high: COLORS.high, medium: COLORS.medium, low: COLORS.low, unassessed: COLORS.unassessed } });
}
