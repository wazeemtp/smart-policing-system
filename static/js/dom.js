// DOM helpers. All dynamic text goes through textContent; no untrusted HTML is ever injected.

export function h(tag, attrs, ...children) {
  const el = tag === "svg-use" ? icon(attrs?.icon) : document.createElement(tag);
  if (attrs && tag !== "svg-use") {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "dataset") Object.assign(el.dataset, v);
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, String(v));
    }
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children) {
    if (c === undefined || c === null || c === false) continue;
    if (Array.isArray(c)) append(el, c);
    else if (c instanceof Node) el.appendChild(c);
    else el.appendChild(document.createTextNode(String(c)));
  }
}

export function icon(id, cls) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  if (cls) svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#${id}`);
  svg.appendChild(use);
  return svg;
}

// replaceChildren() that skips null/false, so `cond ? h(...) : null` never renders the text "null".
export function fill(el, ...children) { el.replaceChildren(...children.filter((c) => c !== null && c !== undefined && c !== false)); return el; }
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
export function $(sel, root = document) { return root.querySelector(sel); }
export function $$(sel, root = document) { return Array.from(root.querySelectorAll(sel)); }

export function fmtDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso.length <= 16 ? iso + ":00" : iso);
  if (isNaN(d)) return iso;
  return d.toLocaleString(undefined, { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function fmtShort(iso) {
  if (!iso) return "—";
  const d = new Date(iso.length <= 16 ? iso + ":00" : iso);
  if (isNaN(d)) return iso;
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  return sameDay ? `Today ${d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`
    : d.toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}
export function fmtBytes(n) {
  if (!n) return "0 B";
  const u = ["B", "KB", "MB", "GB"]; let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
}
export function isoDay(d) {
  const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
  return z.toISOString().slice(0, 10);
}
export function nowLocalInput() {
  const d = new Date();
  const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
  return z.toISOString().slice(0, 16);
}

export function chip(text, cls) { return h("span", { class: `chip ${cls || ""}` }, text); }
export function priorityChip(p, label) { return chip(label || p, `p-${p}`); }
export function statusChip(s, label) { return chip(label || s, `s-${s}`); }

export function toast(message, kind = "info", ms = 4200) {
  const root = document.getElementById("toasts");
  const ic = kind === "ok" ? "i-check" : kind === "err" ? "i-alert" : kind === "warn" ? "i-alert" : "i-info";
  const el = h("div", { class: `toast ${kind}`, role: kind === "err" ? "alert" : "status" }, icon(ic), h("div", null, message));
  root.appendChild(el);
  setTimeout(() => el.remove(), ms);
}

let modalStack = [];
export function openModal({ title, body, footer, size, onClose }) {
  const root = document.getElementById("modal-root");
  const closeBtn = h("button", { class: "icon-btn", type: "button", title: "Close", "aria-label": "Close" }, icon("i-x"));
  const modal = h("div", { class: `modal ${size || ""}`, role: "dialog", "aria-modal": "true", "aria-label": title },
    h("div", { class: "modal-head" }, h("h2", null, title), closeBtn),
    h("div", { class: "modal-body" }, body),
    footer ? h("div", { class: "modal-foot" }, footer) : null);
  const backdrop = h("div", { class: "modal-backdrop" }, modal);
  const close = () => {
    backdrop.remove();
    modalStack = modalStack.filter((m) => m !== close);
    document.removeEventListener("keydown", onKey);
    if (onClose) onClose();
  };
  const onKey = (e) => { if (e.key === "Escape" && modalStack[modalStack.length - 1] === close) close(); };
  closeBtn.addEventListener("click", close);
  backdrop.addEventListener("mousedown", (e) => { if (e.target === backdrop) close(); });
  document.addEventListener("keydown", onKey);
  root.appendChild(backdrop);
  modalStack.push(close);
  const first = modal.querySelector("input, select, textarea, button.btn-primary");
  if (first) setTimeout(() => first.focus(), 30);
  return { close, modal, body: modal.querySelector(".modal-body") };
}

export function confirmDialog({ title, message, confirmText = "Confirm", danger = false }) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    const ok = h("button", { class: `btn ${danger ? "btn-danger" : "btn-primary"}`, type: "button" }, confirmText);
    const cancel = h("button", { class: "btn", type: "button" }, "Cancel");
    const m = openModal({ title, size: "narrow", body: h("div", null, message), footer: [cancel, ok], onClose: () => finish(false) });
    ok.addEventListener("click", () => { finish(true); m.close(); });
    cancel.addEventListener("click", () => { finish(false); m.close(); });
  });
}

export function field(label, input, { full, hint, name } = {}) {
  return h("label", { class: `field ${full ? "full" : ""}`, dataset: name ? { field: name } : undefined },
    h("span", null, label), input, hint ? h("span", { class: "muted small" }, hint) : null, h("span", { class: "err" }));
}

export function showFieldErrors(root, errors) {
  for (const el of root.querySelectorAll(".field")) {
    el.classList.remove("invalid");
    const e = el.querySelector(".err"); if (e) e.textContent = "";
  }
  if (!errors) return;
  for (const [name, msg] of Object.entries(errors)) {
    const el = root.querySelector(`.field[data-field="${CSS.escape(name)}"]`);
    if (el) { el.classList.add("invalid"); el.querySelector(".err").textContent = msg; }
  }
  if (errors._) toast(errors._, "err");
}

export function select(options, value, attrs = {}) {
  const el = h("select", attrs);
  for (const [v, label] of options) {
    const o = h("option", { value: v }, label);
    if (String(v) === String(value ?? "")) o.selected = true;
    el.appendChild(o);
  }
  return el;
}

export function download(url) {
  const a = h("a", { href: url, download: "" });
  document.body.appendChild(a); a.click(); a.remove();
}

export function debounce(fn, ms) {
  let t; return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}
