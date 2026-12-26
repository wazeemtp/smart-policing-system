// Shared application state and a tiny event bus.
import { isoDay } from "./dom.js";

const listeners = {};
export function on(event, fn) { (listeners[event] ||= []).push(fn); }
export function emit(event, data) { for (const fn of listeners[event] || []) { try { fn(data); } catch (e) { console.error(e); } } }

export const state = {
  meta: null,
  filters: { preset: "all", date_from: "", date_to: "", category: "", priority: "", status: "" },
  selectedIncidentId: null,
  llm: null,
};

export function presetRange(preset) {
  const today = new Date();
  const back = (days) => { const d = new Date(today); d.setDate(d.getDate() - days); return isoDay(d); };
  switch (preset) {
    case "7d": return [back(6), isoDay(today)];
    case "30d": return [back(29), isoDay(today)];
    case "90d": return [back(89), isoDay(today)];
    default: return ["", ""];
  }
}

// Filters in the format expected by the API (query params / chat body).
export function apiFilters(f = state.filters) {
  return { date_from: f.date_from, date_to: f.date_to, category: f.category, priority: f.priority, status: f.status };
}

export function setFilters(patch) {
  Object.assign(state.filters, patch);
  emit("filters", state.filters);
}

export function dataChanged(reason) { emit("data", reason); }

export function catLabel(key) { return state.meta?.categories?.[key] || key; }
export function priLabel(key) { return state.meta?.priorities?.[key] || key; }
export function statusLabel(key) { return state.meta?.statuses?.[key] || key; }
