# SMART POLICING SYSTEM — guide for coding agents

AGENTS.md and CLAUDE.md are identical. If you change one, copy it over the other.

A local web app: Flask on 127.0.0.1:8000 (Waitress server), SQLite, Leaflet map, Chart.js,
local Ollama or optional cloud LLMs. It has no build step: plain ES modules in `static/js/`,
Jinja templates in `templates/`. Everything runs on Windows 10/11 and Linux with Python 3.11+.

## Run and test

| Task | Windows (cmd) | Linux / macOS |
|---|---|---|
| Install | `INSTALL_DEPENDENCIES.bat` | `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt` |
| Start | `START_SMART_POLICING.bat` | `.venv/bin/python run.py` (`--no-browser`, `--port 8010`) |
| Stop | `STOP_SMART_POLICING.bat` or Ctrl+C | Ctrl+C or `.venv/bin/python run.py --stop` |
| All tests | `RUN_TESTS.bat` | `.venv/bin/python -m pytest -q` |
| Fast tests | `RUN_TESTS.bat --ignore=tests/e2e` | `.venv/bin/python -m pytest -q --ignore=tests/e2e --ignore=tests/live` |
| Live Ollama | `set SPS_LIVE_OLLAMA_URL=http://127.0.0.1:11434` then `RUN_TESTS.bat tests\live` | `SPS_LIVE_OLLAMA_URL=http://HOST:11434 .venv/bin/python -m pytest -q tests/live` |
| Lint | `.venv\Scripts\python -m ruff check app tests run.py` | `.venv/bin/ruff check app tests run.py` |

- `tests/live` is skipped unless `SPS_LIVE_OLLAMA_URL` is set. Set `SPS_LIVE_OLLAMA_MODEL` to choose the model.
- `tests/e2e` needs Playwright Chromium (`python -m playwright install chromium`).
- Other tests are offline. LLM HTTP traffic goes to `tests/fakes.py::FakeLLMServer`.
- Environment overrides: `SPS_HOST`, `SPS_PORT`, `SPS_DATA_DIR`, `SPS_OLLAMA_URL`, and `SPS_*_API_KEY`
  (see `.env.example`). Never hardcode a development endpoint. The shipped default is `http://127.0.0.1:11434`.

## Architecture

```
browser (static/js, ES modules) --fetch + X-CSRF-Token--> Flask /api (app/routes/*)
   -> repositories / engines (app/*.py) -> SQLite (data dir)
   -> app/llm/* adapters -> Ollama (default) or a cloud provider (only after explicit consent)
```

- Data dir: `%LOCALAPPDATA%\SmartPolicingSystem` on Windows and `~/.local/share/SmartPolicingSystem`
  on Linux (`app/config.py`). It holds `smart_policing.db`, `logs/`, `secrets.json` and `runtime.json`.
- `app.extensions["sps"]` is a `Services` object (`app/services.py`): db, settings, secrets, cancels.
  In route code, use `svc()` from `app/routes/common.py`.
- Numbers shown to the user (KPIs, hotspots, chat facts) are computed in Python. The LLM only explains them.

## File map

| Path | Purpose |
|---|---|
| `run.py` | Launcher: Python check, free port, duplicate-instance detection, browser, `--stop`, `--check` |
| `app/server.py` | `create_app()`: Flask app, page routes (`/`, `/fir/<id>`), error pages, logging |
| `app/config.py` | Defaults, limits (request size, narrative/chat length), data dir, env overrides |
| `app/security.py` | Host allow-list, CSRF, security headers/CSP, log redaction |
| `app/services.py` | `Services` container and `CancelRegistry` for AI requests |
| `app/db.py` | SQLite connection per thread, versioned migrations (`_MIGRATIONS`), backup |
| `app/validation.py` | Incident schema: categories, priorities, statuses, sources, `validate_incident` |
| `app/incidents.py` | Incident repository (parameterised SQL), FIR draft storage |
| `app/filters.py` | `IncidentFilter`: query-string filters to a SQL WHERE clause |
| `app/hotspots.py` | Hotspot engine (DBSCAN or grid), intensity rules, caveats. Pure functions |
| `app/analytics.py` | KPIs, time series, period comparison, group counts |
| `app/ai_assistant.py` | Bounded chat context: deterministic facts plus a few record lines |
| `app/complaint_analysis.py` | Extraction prompt, `complaint-analysis/1.0` validation, grounding checks |
| `app/fir.py` | Fixed 15-section FIR-style template (`FIR-STYLE-DRAFT/1.0`), editable draft fields |
| `app/importer.py` / `app/exporter.py` | CSV/JSON import (preview, mapping, row errors) and export |
| `app/demo_data.py` | Seeded synthetic dataset (`source='demo'`) |
| `app/settings_store.py` | Validated settings (DB table) and `SecretStore` (env first, then `secrets.json`) |
| `app/llm/base.py` | `Provider` base class, `ProviderConfig`, `LLMError`, redaction, SSE parsing |
| `app/llm/{ollama,openai_compat,anthropic}.py` | Provider adapters. NVIDIA uses `openai_compat` |
| `app/llm/registry.py` | Settings + secrets to a provider instance |
| `app/routes/` | `/api` endpoints: `incidents`, `system` (health/meta/settings/demo/backup), `llm`, `ai` |
| `templates/index.html` | Single-page shell: nav, the six views, SVG icon sprite |
| `templates/fir_print.html` | Printable FIR-style draft (browser print or Save as PDF) |
| `static/js/main.js` | Router (`#/view`), clock, status pills |
| `static/js/api.js` / `state.js` / `dom.js` | fetch wrapper with CSRF, shared state and events, safe DOM builder `h()`, null-safe `fill()` |
| `static/js/map.js` / `charts.js` / `chat.js` | Leaflet map (markers, clusters, heat, hotspots, legend), charts, assistant |
| `static/js/incident_ui.js` / `import_ui.js` | Incident form and detail modals, cloud-consent dialog, import wizard |
| `static/js/views/*.js` | One module per screen: `init*()` runs once, `onShow*()` runs on each visit |
| `static/vendor/` | Leaflet, markercluster, leaflet.heat, Chart.js (with licence files). Do not edit |
| `sample_data/sample_import.csv` | Fictional CSV for the import wizard (one row is invalid on purpose; covered by a test) |
| `tests/` | pytest suites: backend, hotspots, ollama (mocked), cloud (mocked), import/export, workflows, e2e, live |

## How to…

**Add an incident field**
1. `app/db.py`: increment `SCHEMA_VERSION` and add `_MIGRATIONS[n] = ["ALTER TABLE incidents ADD COLUMN …"]`.
   Never edit an old migration.
2. `app/validation.py`: add the field to `EDITABLE_FIELDS` and validate it in `validate_incident`.
3. `app/incidents.py`: add it to `COLUMNS` and the `INSERT` in `insert()`. `update()` builds its SET clause from the validated data.
4. Optionally add it to `app/exporter.py` `EXPORT_FIELDS` and `app/importer.py` `TARGET_FIELDS`.
5. `static/js/incident_ui.js`: add the form input and the detail row.
6. Add a test in `tests/test_backend.py`, covering both the round-trip and the validation error.

**Add an LLM provider**
1. Create `app/llm/<name>.py` with a subclass of `Provider` that implements `health`, `list_models`,
   `chat_stream` and `complete`. Follow the provider's official API documentation. Map HTTP failures through
   `_raise_for_status` so errors become `LLMError` with keys redacted.
2. Register it in `app/llm/registry.py::build_provider`.
3. In `app/settings_store.py`, add entries to `PROVIDERS` (with `kind: "cloud"`), `CLOUD_DEFAULT_URLS`,
   `SECRET_ENV`, `defaults()` and `validate_settings`.
4. Add a tab in `static/js/views/settings.js` (look at the existing cloud tabs).
5. Add tests in `tests/test_cloud.py` against `FakeLLMServer`: request format, auth failure, timeout,
   malformed response, and no key leakage.

**Add a page**
1. Add a `<section class="view hidden" data-view="x">` and a nav link in `templates/index.html`.
2. Create `static/js/views/x.js` exporting `initX()` and `onShowX()`, and register it in `VIEWS` in `main.js`.
3. Put backend data behind a new route in `app/routes/` and add a test for it.

**Add an API endpoint**: decorate a function in the matching `app/routes/*.py` with `@bp.get/post/...`.
For bad input, raise `ValidationError({...})`. Do not return raw exception text.

## Conventions
- Python: type hints on all functions, `from __future__ import annotations`, small modules, no dead code.
  Run ruff with line length 120.
- SQL is always parameterised. Use `db.transaction()` for multi-step writes.
- JS builds DOM through `h()` and `textContent`. Never put server or user data into `innerHTML`.
  Pass optional children through `fill(el, …)` (or `h()`), not `el.replaceChildren(…)`: a `null` there renders as the text "null".
  The e2e suite fails on any visible "null"/"undefined"/"NaN".
- API errors look like `{"error": {"code", "message", "fields"?}}`. User-facing text never includes a stack trace.
- State-changing requests need the `X-CSRF-Token` header. `api.js` adds it.
- Tests come with every behaviour change. Keep `pytest -q --ignore=tests/e2e --ignore=tests/live` green.

## Safety rules (from the specification; do not weaken)
- Bind to 127.0.0.1 by default. Never disable firewall or security controls as a workaround.
- Never fabricate data: no invented coordinates, FIR numbers, police stations, legal sections, GD entries,
  signatures, court despatch or police actions. FIR official fields stay blank.
- Keep the persistent disclaimer: "ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR."
- Synthetic records are labelled "SYNTHETIC DEMO DATA — NOT REAL POLICE RECORDS." Demo load, reset and
  remove touch only `source='demo'` rows.
- Hotspots describe recorded incidents only. They are not forecasts and say nothing about the people
  living in an area. Show the reporting-bias caveats.
- Local Ollama is the default. The provider never changes silently. Cloud sends need an explicit
  `cloud_consent: true` from a user action, and narratives are excluded from cloud chat context by default.
- API keys stay backend-side: masked in the UI, redacted in logs and errors, never in git or the release ZIP.
- Model output is validated against `complaint-analysis/1.0`. Ungrounded values become `unknown` or
  `needs_review`. Nothing is saved until the user reviews it and clicks Save.
- If Ollama is unavailable, the app keeps working and shows AI features as unavailable. Never fake an AI reply.
- Do not log complaint narratives or credentials.
