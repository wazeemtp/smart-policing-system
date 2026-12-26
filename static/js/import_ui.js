// CSV/JSON import dialog with explicit field mapping, dry-run validation and a rejected-row report.
import { api } from "./api.js";
import { fill, h, icon, openModal, toast, select } from "./dom.js";
import { dataChanged } from "./state.js";

export function openImportDialog() {
  const file = h("input", { type: "file", accept: ".csv,.json,text/csv,application/json" });
  const step = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });
  const body = h("div", { style: { display: "flex", flexDirection: "column", gap: "12px" } },
    h("div", { class: "notice info" }, icon("i-info"), h("span", null,
      "Import only data you are permitted to use. Each row is validated; invalid rows are reported and never imported. Imported records are marked as ",
      h("em", null, "Imported"), " and never overwrite existing records.")),
    h("label", { class: "field" }, h("span", null, "CSV or JSON file (max ~6 MB, 5000 rows)"), file),
    step);
  const close = h("button", { class: "btn", type: "button" }, "Close");
  const dlg = openModal({ title: "Import incidents", body, size: "wide", footer: [close] });
  close.addEventListener("click", dlg.close);

  file.addEventListener("change", async () => {
    if (!file.files.length) return;
    const fd = new FormData();
    fd.append("file", file.files[0]);
    step.replaceChildren(h("div", { class: "status-line" }, h("span", { class: "spinner" }), "Reading file…"));
    try {
      const preview = await api.post("/api/import/preview", fd);
      renderMapping(preview);
    } catch (err) {
      step.replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), err.message));
    }
  });

  function renderMapping(preview) {
    const selects = {};
    const colOptions = [["", "— not mapped —"], ...preview.columns.map((c) => [c, c])];
    const rows = Object.entries(preview.target_fields).map(([target, label]) => {
      selects[target] = select(colOptions, preview.suggested_mapping[target] || "");
      return h("tr", { class: "static" }, h("td", null, label), h("td", null, selects[target]));
    });
    const sampleHead = h("tr", null, preview.columns.slice(0, 8).map((c) => h("th", null, c)));
    const sampleRows = preview.sample.map((r) => h("tr", { class: "static" }, preview.columns.slice(0, 8).map((c) => h("td", { class: "trunc" }, r[c]))));
    const result = h("div");
    const dry = h("button", { class: "btn", type: "button" }, "Validate (dry run)");
    const go = h("button", { class: "btn btn-primary", type: "button" }, "Import valid rows");
    step.replaceChildren(
      h("div", { class: "muted small" }, `${preview.label}: ${preview.row_count} rows, ${preview.columns.length} columns (${preview.file_type.toUpperCase()}).`),
      h("div", { class: "section-title" }, "Field mapping"),
      h("table", { class: "data-table compact mapping-table" }, h("thead", null, h("tr", null, h("th", null, "Application field"), h("th", null, "Source column"))), h("tbody", null, rows)),
      h("div", { class: "section-title" }, "Sample rows"),
      h("div", { class: "table-wrap" }, h("table", { class: "data-table compact" }, h("thead", null, sampleHead), h("tbody", null, sampleRows))),
      h("div", { class: "btn-row" }, dry, go), result);
    const mapping = () => Object.fromEntries(Object.entries(selects).map(([k, s]) => [k, s.value]).filter(([, v]) => v));
    const run = async (dryRun) => {
      dry.disabled = go.disabled = true;
      result.replaceChildren(h("div", { class: "status-line" }, h("span", { class: "spinner" }), dryRun ? "Validating…" : "Importing…"));
      try {
        const r = await api.post("/api/import/commit", { token: preview.token, mapping: mapping(), dry_run: dryRun });
        renderResult(result, r);
        if (!dryRun && r.imported) { toast(`Imported ${r.imported} incidents`, "ok"); dataChanged("import"); go.disabled = true; dry.disabled = true; return; }
      } catch (err) {
        result.replaceChildren(h("div", { class: "notice err" }, icon("i-alert"), err.message));
      }
      dry.disabled = go.disabled = false;
    };
    dry.addEventListener("click", () => run(true));
    go.addEventListener("click", () => run(false));
  }
}

function renderResult(el, r) {
  const kind = r.rejected_rows ? "warn" : "ok";
  const msg = r.dry_run
    ? `Dry run: ${r.valid_rows} of ${r.total_rows} rows are valid, ${r.rejected_rows} would be rejected. Nothing was imported.`
    : `Imported ${r.imported} rows${r.batch ? ` as “${r.batch}”` : ""}. ${r.rejected_rows} rows were rejected and not imported.`;
  const errs = r.errors.slice(0, 100).map((e) => h("tr", { class: "static" }, h("td", { class: "num" }, String(e.row)),
    h("td", null, Object.entries(e.errors).map(([f, m]) => `${f}: ${m}`).join("; "))));
  fill(el, h("div", { class: `notice ${kind}` }, icon(kind === "ok" ? "i-check" : "i-alert"), msg),
    errs.length ? h("div", { class: "table-wrap", style: { maxHeight: "220px" } }, h("table", { class: "data-table compact" },
      h("thead", null, h("tr", null, h("th", null, "Row"), h("th", null, "Problems"))), h("tbody", null, errs))) : null,
    r.errors.length > 100 ? h("div", { class: "muted small" }, `…and ${r.errors.length - 100} more rejected rows.`) : null);
}
