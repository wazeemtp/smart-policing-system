// Chart.js helpers tuned for the dark theme. Every chart is fed from API results.
/* global Chart */
const charts = new Map();

export const COLORS = {
  series: "#3987e5",
  high: "#ef4444", medium: "#f5a524", low: "#22c55e", unassessed: "#8b9bb4",
  grid: "rgba(148, 163, 184, 0.12)", tick: "#94a3b8", text: "#cbd5e1",
};

if (window.Chart) {
  Chart.defaults.color = COLORS.tick;
  Chart.defaults.font.family = '"Segoe UI", Inter, Roboto, Arial, sans-serif';
  Chart.defaults.font.size = 11;
  Chart.defaults.plugins.legend.display = false;
  Chart.defaults.plugins.tooltip.backgroundColor = "#0f2140";
  Chart.defaults.plugins.tooltip.borderColor = "#26456f";
  Chart.defaults.plugins.tooltip.borderWidth = 1;
  Chart.defaults.plugins.tooltip.titleColor = "#e3eaf5";
  Chart.defaults.plugins.tooltip.bodyColor = "#cbd5e1";
  Chart.defaults.animation.duration = 250;
  Chart.defaults.maintainAspectRatio = false;
}

function setEmpty(canvas, message) {
  const box = canvas.parentElement;
  let el = box.querySelector(".chart-empty");
  if (message) {
    if (!el) { el = document.createElement("div"); el.className = "chart-empty"; box.appendChild(el); }
    el.textContent = message;
    canvas.style.visibility = "hidden";
  } else {
    if (el) el.remove();
    canvas.style.visibility = "";
  }
}

function upsert(canvas, config) {
  for (const [cv, chart] of charts) {
    if (!cv.isConnected) { chart.destroy(); charts.delete(cv); }
  }
  const prev = charts.get(canvas);
  if (prev) {
    prev.config.type = config.type;
    prev.data = config.data;
    prev.options = config.options;
    prev.update();
    return prev;
  }
  const c = new Chart(canvas, config);
  charts.set(canvas, c);
  return c;
}

function axes(horizontal) {
  const value = { beginAtZero: true, grid: { color: COLORS.grid }, ticks: { precision: 0 }, border: { display: false } };
  const cat = { grid: { display: false }, ticks: { autoSkip: !horizontal, maxRotation: 0 }, border: { color: COLORS.grid } };
  return horizontal ? { x: value, y: cat } : { x: cat, y: value };
}

export function timeChart(canvas, ts) {
  const pts = ts?.points || [];
  if (!pts.length || pts.every((p) => p.count === 0)) { setEmpty(canvas, "No incidents in this period"); }
  else setEmpty(canvas, null);
  const labels = pts.map((p) => formatPeriod(p.period, ts.bucket));
  return upsert(canvas, {
    type: "line",
    data: { labels, datasets: [{ label: "Incidents", data: pts.map((p) => p.count), borderColor: COLORS.series,
      backgroundColor: "rgba(57, 135, 229, 0.16)", fill: true, tension: 0.25, borderWidth: 2,
      pointRadius: pts.length > 40 ? 0 : 2.5, pointHoverRadius: 5, pointBackgroundColor: COLORS.series }] },
    options: { scales: axes(false), interaction: { mode: "index", intersect: false },
      plugins: { tooltip: { callbacks: { title: (items) => `${ts.bucket === "week" ? "Week of " : ""}${pts[items[0].dataIndex].period}` } } } },
  });
}

function formatPeriod(p, bucket) {
  if (bucket === "month") return p;
  const d = new Date(p + "T00:00:00");
  return d.toLocaleDateString(undefined, { day: "2-digit", month: "short" });
}

export function barChart(canvas, items, { horizontal = false, colors = null, emptyText = "No data" } = {}) {
  const data = items || [];
  setEmpty(canvas, data.some((d) => d.count > 0) ? null : emptyText);
  return upsert(canvas, {
    type: "bar",
    data: { labels: data.map((d) => d.label), datasets: [{ label: "Incidents", data: data.map((d) => d.count),
      backgroundColor: colors ? data.map((d) => colors[d.key] || COLORS.series) : COLORS.series,
      borderRadius: 4, borderSkipped: false, maxBarThickness: horizontal ? 14 : 34, categoryPercentage: 0.8, barPercentage: 0.9 }] },
    options: { indexAxis: horizontal ? "y" : "x", scales: axes(horizontal) },
  });
}
