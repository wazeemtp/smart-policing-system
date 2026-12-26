// Leaflet map controller: markers (clustered), heat layer and hotspot shapes.
// Visualisation only — hotspot geometry and counts come from the backend engine.
/* global L */
import { h, icon, fmtDateTime, chip } from "./dom.js";
import { state, catLabel, priLabel, statusLabel } from "./state.js";

// Guard leaflet.heat against zero-sized maps (hidden views, window resizes while hidden).
if (L.HeatLayer && !L.HeatLayer.prototype.__spsGuard) {
  for (const fn of ["_reset", "_redraw"]) {
    const orig = L.HeatLayer.prototype[fn];
    L.HeatLayer.prototype[fn] = function guarded(...args) {
      const size = this._map && this._map.getSize();
      if (!size || !size.x || !size.y) return undefined;
      return orig.apply(this, args);
    };
  }
  L.HeatLayer.prototype.__spsGuard = true;
}

const INTENSITY_COLORS ={ high: "#ef4444", medium: "#f5a524", low: "#22c55e" };
const HEAT_GRADIENT = { 0.2: "#1e3a8a", 0.4: "#06b6d4", 0.6: "#84cc16", 0.8: "#f59e0b", 1.0: "#ef4444" };

export function createIncidentMap(el, opts = {}) {
  const overlay = opts.overlayEl;
  const map = L.map(el, { zoomControl: true, preferCanvas: false, worldCopyJump: true, minZoom: 3 });
  el.classList.add("dark-tiles");
  const center = state.meta?.map?.default_center || [20, 78];
  map.setView(center, 12);

  // --- tiles with failure detection
  let tileErrors = 0, tileLoads = 0, tileWarn = null;
  const tiles = L.tileLayer(state.meta?.map?.tile_url || "https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: state.meta?.map?.attribution || "&copy; OpenStreetMap contributors", crossOrigin: false,
    // OSM's tile usage policy requires a Referer; the page-wide no-referrer header would strip it.
    referrerPolicy: "strict-origin-when-cross-origin",
  });
  tiles.on("tileload", () => { tileLoads++; if (tileWarn) { tileWarn.remove(); tileWarn = null; } window.__tileStatus = "ok"; });
  tiles.on("tileerror", () => {
    tileErrors++;
    if (tileErrors >= 4 && tileLoads === 0 && !tileWarn) {
      window.__tileStatus = "failed";
      tileWarn = h("div", { class: "tile-warning notice warn" }, icon("i-alert"),
        h("span", null, "Map tiles could not be loaded (offline or tile server unreachable). Incident markers, heatmap and hotspots below are still computed from the database."));
      el.parentElement.appendChild(tileWarn);
    }
  });
  tiles.addTo(map);

  // --- layers
  const cluster = L.markerClusterGroup({
    maxClusterRadius: 42, disableClusteringAtZoom: 17, showCoverageOnHover: false, spiderfyOnMaxZoom: true,
    iconCreateFunction: (c) => {
      const n = c.getChildCount();
      const size = n >= 25 ? 44 : n >= 10 ? 38 : 32;
      const cls = n >= 25 ? "lg" : n >= 10 ? "md" : "";
      return L.divIcon({ html: `<div class="cluster-icon ${cls}" style="width:${size}px;height:${size}px">${n}</div>`,
        className: "", iconSize: [size, size] });
    },
  });
  const heat = L.heatLayer([], { radius: 25, blur: 22, maxZoom: 13, max: 5, minOpacity: 0.12, gradient: HEAT_GRADIENT });
  const hotspotLayer = L.featureGroup();
  const visible = { markers: true, heat: true, hotspots: true };
  map.addLayer(cluster); map.addLayer(hotspotLayer);
  // leaflet.heat throws on a zero-sized canvas, so it is only attached once the map has a size.
  const ensureHeat = () => { if (visible.heat && ready() && !map.hasLayer(heat)) map.addLayer(heat); };

  const markers = new Map();
  let points = [], hotspotResult = null, selectedId = null, pending = null;

  function popupFor(p) {
    const btn = h("button", { class: "btn btn-sm btn-primary", type: "button" }, "Open details");
    btn.addEventListener("click", () => opts.onOpenIncident && opts.onOpenIncident(p.id));
    return h("div", { class: "popup" },
      h("div", { class: "mono", style: { color: "#93c5fd", fontSize: "11px" } }, p.ref),
      h("div", { style: { fontWeight: "700", margin: "2px 0" } }, catLabel(p.category)),
      h("div", { style: { display: "flex", gap: "4px", margin: "3px 0" } },
        chip(priLabel(p.priority), `p-${p.priority}`), chip(statusLabel(p.status), `s-${p.status}`)),
      h("div", { class: "small" }, fmtDateTime(p.event_time)),
      h("div", { class: "small muted", style: { marginBottom: "6px" } }, p.location_text || "Location text not recorded"),
      btn);
  }

  function markerIcon(p) {
    const sel = p.id === selectedId ? " selected" : "";
    return L.divIcon({ html: `<div class="inc-marker p-${p.priority}${sel}"></div>`, className: "", iconSize: [14, 14], iconAnchor: [7, 7] });
  }

  function ready() { return el.offsetWidth > 0 && el.offsetHeight > 0; }

  function applyPoints() {
    cluster.clearLayers(); markers.clear();
    const layers = [];
    for (const p of points) {
      const m = L.marker([p.latitude, p.longitude], { icon: markerIcon(p), title: `${p.ref} — ${catLabel(p.category)}`, keyboard: false });
      m.bindPopup(() => popupFor(p), { maxWidth: 260 });
      m.on("click", () => { opts.onSelectIncident && opts.onSelectIncident(p.id, { fromMap: true }); });
      m.incident = p;
      markers.set(p.id, m); layers.push(m);
    }
    cluster.addLayers(layers);
    heat.setLatLngs(points.map((p) => [p.latitude, p.longitude, 1]));
    ensureHeat();
  }

  function applyHotspots() {
    hotspotLayer.clearLayers();
    if (!hotspotResult) return;
    for (const hs of hotspotResult.hotspots) {
      const color = INTENSITY_COLORS[hs.intensity] || "#94a3b8";
      const style = { color, weight: 2, dashArray: "6 5", fillColor: color, fillOpacity: 0.08 };
      const shape = hs.geometry === "cell" && hs.bounds
        ? L.rectangle([[hs.bounds.south, hs.bounds.west], [hs.bounds.north, hs.bounds.east]], style)
        : L.circle([hs.centroid.lat, hs.centroid.lon], { ...style, radius: Math.max(hs.extent_m + 25, 60) });
      shape.bindTooltip(`${hs.id} · ${hs.count}`, { permanent: true, direction: "right", offset: [8, 0], className: `hs-tip hs-${hs.intensity}`, opacity: 1 });
      shape.on("click", (e) => { L.DomEvent.stopPropagation(e); opts.onSelectHotspot && opts.onSelectHotspot(hs); });
      shape.hotspot = hs;
      hotspotLayer.addLayer(shape);
    }
  }

  function setOverlay(content) {
    if (!overlay) return;
    overlay.replaceChildren();
    if (!content) { overlay.classList.add("hidden"); return; }
    overlay.appendChild(h("div", { class: "box" }, content));
    overlay.classList.remove("hidden");
  }

  const api = {
    map,
    setLoading(on) {
      if (on) setOverlay([h("div", { style: { display: "flex", gap: "8px", alignItems: "center" } }, h("span", { class: "spinner" }), "Loading incident locations…")]);
      else setOverlay(null);
    },
    setError(message, retry) {
      const btn = retry ? h("button", { class: "btn btn-sm", type: "button" }, "Retry") : null;
      if (btn) btn.addEventListener("click", retry);
      setOverlay([h("div", { style: { color: "#fca5a5", fontWeight: 600 } }, "Map data could not be loaded"), h("div", { class: "small" }, message), btn]);
    },
    setEmpty(content) { setOverlay(content); },
    setPoints(pts) {
      points = pts || [];
      if (!ready()) { pending = true; return; }
      applyPoints();
    },
    setHotspots(result) { hotspotResult = result; applyHotspots(); },
    setVisible(name, on) {
      visible[name] = on;
      if (name === "heat" && on) { ensureHeat(); return; }
      const layer = name === "markers" ? cluster : name === "heat" ? heat : hotspotLayer;
      if (on && !map.hasLayer(layer)) map.addLayer(layer);
      if (!on && map.hasLayer(layer)) map.removeLayer(layer);
    },
    fit() {
      const latlngs = points.map((p) => [p.latitude, p.longitude]);
      if (hotspotResult) for (const hs of hotspotResult.hotspots) latlngs.push([hs.centroid.lat, hs.centroid.lon]);
      if (latlngs.length === 1) map.setView(latlngs[0], 15);
      else if (latlngs.length) map.fitBounds(L.latLngBounds(latlngs).pad(0.08), { maxZoom: 16 });
    },
    highlight(id, { openPopup = true } = {}) {
      const prev = selectedId; selectedId = id;
      for (const pid of [prev, id]) {
        const m = markers.get(pid);
        if (m) m.setIcon(markerIcon(m.incident));
      }
      const m = markers.get(id);
      if (!m) return false;
      cluster.zoomToShowLayer(m, () => {
        map.panTo(m.getLatLng(), { animate: true });
        if (openPopup) m.openPopup();
      });
      return true;
    },
    focusHotspot(hs) {
      if (hs.geometry === "cell" && hs.bounds) map.fitBounds([[hs.bounds.south, hs.bounds.west], [hs.bounds.north, hs.bounds.east]], { maxZoom: 17 });
      else map.setView([hs.centroid.lat, hs.centroid.lon], Math.max(map.getZoom(), 15));
    },
    refreshSize() {
      map.invalidateSize();
      if (pending && ready()) { pending = null; applyPoints(); }
      ensureHeat();
    },
  };
  return api;
}

export function renderLegend(el, params) {
  if (!el) return;
  const p = params || state.meta?.hotspot_params || {};
  if (el.dataset.collapsed === undefined) {
    const wrap = el.parentElement;
    el.dataset.collapsed = wrap && (wrap.clientHeight < 480 || wrap.clientWidth < 640) ? "1" : "0";
  }
  const toggle = h("button", { class: "lg-head", type: "button", "aria-expanded": el.dataset.collapsed === "1" ? "false" : "true" },
    h("span", null, "Legend"), h("span", { class: "caret" }, el.dataset.collapsed === "1" ? "▸ show" : "▾ hide"));
  toggle.addEventListener("click", () => { el.dataset.collapsed = el.dataset.collapsed === "1" ? "0" : "1"; renderLegend(el, p); });
  el.classList.toggle("collapsed", el.dataset.collapsed === "1");
  el.replaceChildren(toggle, h("div", { class: "lg-body" },
    h("div", { class: "lg-title" }, "Incident priority"),
    ...[["high", "High"], ["medium", "Medium"], ["low", "Low"], ["unassessed", "Unassessed"]].map(([k, label]) =>
      h("div", { class: "lg-row" }, h("span", { class: "lg-swatch", style: { background: `var(--${k})` } }), label)),
    h("div", { class: "lg-title" }, "Hotspot intensity (record count)"),
    h("div", { class: "lg-row" }, h("span", { class: "lg-ring", style: { borderColor: INTENSITY_COLORS.high } }), `High ≥ ${p.high_at ?? "?"}`),
    h("div", { class: "lg-row" }, h("span", { class: "lg-ring", style: { borderColor: INTENSITY_COLORS.medium } }), `Medium ${p.medium_at ?? "?"}–${(p.high_at ?? 1) - 1}`),
    h("div", { class: "lg-row" }, h("span", { class: "lg-ring", style: { borderColor: INTENSITY_COLORS.low } }), `Low ${p.min_points ?? "?"}–${(p.medium_at ?? 1) - 1}`),
    h("div", { class: "lg-title" }, "Heat density"),
    h("div", { class: "lg-heat" }),
    h("div", { class: "lg-note" }, "Numbered bubbles group nearby markers — zoom in to expand."),
    h("div", { class: "lg-note" }, "Recorded incidents only; not a prediction.")));
}

export { INTENSITY_COLORS };
