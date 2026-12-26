# TEST RESULTS — SMART POLICING SYSTEM 1.0.0

Tested on 2026-10-25 in a Linux development VM (Ubuntu, Python 3.12.3, Flask 3.1.3, Waitress 3.0.2,
pytest 9.1.1, Playwright 1.64.1 with Chromium 156). **Nothing here was run on Windows.** The Windows-only
checks that remain are listed at the end.

## Commands and results (final run, after the last code change)

| Group | Command (Linux; on Windows use `RUN_TESTS.bat …`) | Result |
|---|---|---|
| Unit / API (offline, mocked LLM HTTP) | `python -m pytest -q --ignore=tests/e2e --ignore=tests/live` | **81 passed**, 0 failed |
| Live Ollama (real server, tinyllama) | `SPS_LIVE_OLLAMA_URL=http://<ollama-host>:11434 python -m pytest -q tests/live` | **4 passed**, 0 failed |
| Browser end-to-end (Playwright, real server, mocked Ollama) | `python -m pytest -q tests/e2e` | **19 passed**, 0 failed |
| Everything without a live server | `python -m pytest -q` | 100 passed, 4 skipped (the live tests skip without `SPS_LIVE_OLLAMA_URL`) |
| Lint | `ruff check app tests run.py` | no findings |

Unit/API tests per file: `test_backend.py` 20, `test_ollama.py` 18, `test_cloud.py` 12, `test_hotspots.py` 12,
`test_workflows.py` 10, `test_import_export_demo.py` 9.

What the groups cover (SPEC section 13):
- **Backend**: startup, schema initialisation and persistence across an app restart, CRUD, validation, CSV/JSON
  import with field mapping and rejected-row reports, export, health endpoint, error handling (no stack traces),
  CSRF, host allow-list, request-size limit, path-traversal-safe upload names, SQL-injection strings stored as text.
- **Hotspot engine**: known clusters give the expected groups and counts, isolated points, invalid and missing
  coordinates excluded, date and category filters change the result, intensity thresholds, empty dataset.
- **Ollama (mocked)**: model discovery parsing, model selection, connection failure, no installed models,
  model-not-found, inference timeout, cancellation, invalid/malformed output, valid structured extraction,
  JSON repair retry, grounding checks, app keeps working when Ollama is down.
- **Cloud providers (mocked)**: configuration validation, missing key, invalid key (401, key not echoed),
  timeout and network errors, malformed responses, OpenAI/NVIDIA and Anthropic request formats and streaming,
  key masking and storage, environment-variable keys, no key in logs, explicit consent before sending,
  no silent provider switch, failed cloud does not break the local provider.
- **Browser e2e**: empty state then demo load; map markers/clusters equal the stored mapped records; heat,
  marker and hotspot layer toggles; navigation; create and edit an incident (map picker); validation messages;
  filters update KPIs, charts and hotspots; selecting an incident highlights its marker and opens details;
  AI assistant streamed reply with the computed-facts block; settings persist after reload; CSV and JSON
  export downloads; FIR-style draft edit, print view and PDF; hotspot contributing records; reports match the
  API; layouts at 1920x1080, 1366x768 and 390x844 have no horizontal overflow; Ollama unreachable (dashboard,
  map and KPIs keep working, AI marked unavailable); complaint analysis review and save; import wizard with
  a rejected row; dashboard refresh on revisit. Every e2e page also fails on JavaScript errors and on any
  visible "null"/"undefined"/"NaN" text.

## Live Ollama results (real inference, not mocked)

Ollama 0.40.3 on the VM host, reached from the VM through the VirtualBox NAT address (a temporary test-only
endpoint; the shipped default stays `http://127.0.0.1:11434`). Installed models: `tinyllama:latest` (1.1B),
`qwen2.5-coder:1.5b`. Tests used `tinyllama:latest`.

- **Connection and discovery**: reachable, both models listed, the selected model is reported installed, and
  the connection test passes.
- **Streaming chat**: works. Asked "Which calculated hotspot has the highest incident count?", the app computed
  "H1 with 34 incidents (high intensity) near Riverside Market (fictional)" and tinyllama restated it correctly
  (about 4 s). For "Explain the limitations of this heatmap." it gave a relevant, partly generic explanation
  (about 22 s). Answers are fluent but shallow; numbers come from the application, not the model.
- **Structured complaint analysis** (`complaint-analysis/1.0`): in 5 of 5 manual runs and in the live test, the
  output passed schema validation on the first attempt (19–33 s). Location ("Riverside Market gate") and time
  ("8:30 pm") were extracted and grounded in the narrative. tinyllama handled the summary poorly (it returned
  just "Theft"), labelled a robbery-style snatching as "theft", and suggested "high" priority. The validator
  marked those fields **needs review** instead of accepting them. The live test accepts either a validated result
  or a clean 422 (invalid/empty/refused output), because small models are not reliable.
- **Not tested live**: larger models, GPU inference, and Ollama on Windows at `127.0.0.1:11434`.

## Cloud providers

OpenAI-compatible, Anthropic Claude and NVIDIA adapters were tested **only with mocked HTTP servers**
(`tests/fakes.py`). No API keys were available, so no real cloud request was made. They need your own key and
a model name. Use Settings > Test connection first.

## Visual QA (SPEC section 16)

The running app was screenshotted with demo data at 1920x1080, 1366x768 and 420 px wide (dashboard, incidents,
incident detail, AI analysis, hotspots, reports, settings, FIR print view, and the Ollama-unreachable state).
Each screenshot was inspected. Fixed during QA: stray "null" text in four places, the dashboard not refreshing
when revisited, a map popup hidden under the detail drawer, a truncated status pill, wrapped panel titles, and
clipped chips in the hotspot record table.

## SPEC section 18 acceptance checklist

| # | Item | Status |
|---|---|---|
| 1 | Application starts using the documented process | Done on Linux (`run.py`, the same entry point the .bat calls). The .bat launchers are **Windows-only, not executed** |
| 2 | Dashboard is functional and responsive | Done (e2e and screenshots at 3 sizes) |
| 3 | Incident records persist across restarts | Done (`test_workflows`, restart test) |
| 4 | Incident creation, editing, filtering, and export work | Done (API and e2e) |
| 5 | Interactive map displays actual stored coordinates | Done (e2e counts markers against the DB) |
| 6 | Hotspot calculations are real, deterministic, and tested | Done (`test_hotspots.py`) |
| 7 | Filters update hotspot results and analytics | Done (API and e2e) |
| 8 | Ollama model discovery works when a server is reachable | Done, live (tinyllama, VM host) |
| 9 | Installed models can be selected | Done, live and e2e |
| 10 | Local LLM inference works when the selected model is available | Done, live (chat and structured analysis) |
| 11 | Missing Ollama produces a clear error without breaking the app | Done (mocked, e2e, screenshots) |
| 12 | Complaint analysis validates structured model output | Done (mocked and live) |
| 13 | AI assistant uses real computed application context | Done (computed facts shown and sent; live answer restated them) |
| 14 | Optional cloud providers work when configured and reachable | Mocked only. **Not feasible live** without keys |
| 15 | API keys stay backend-side, not in frontend or logs | Done (tests for masking, logs and the settings API) |
| 16 | Synthetic demo data is clearly labelled | Done |
| 17 | No unsupported fake live data is presented as real | Done (no simulated feed; all numbers come from DB queries) |
| 18 | Automated tests were executed and results recorded | Done (this file) |
| 19 | No unresolved critical errors remain | Done (all groups pass; no known critical defects) |
| 20 | Windows launcher and setup instructions are included | Done (`START_`, `STOP_`, `INSTALL_DEPENDENCIES`, `RUN_TESTS` .bat, `README_FIRST.txt`) |
| 21 | ZIP contains all required runtime source and assets | Done (see Packaging) |
| 22 | No secrets or restricted data are included | Done (see Packaging) |
| 23 | Final ZIP passes archive-integrity checks | Done (see Packaging) |
| 24 | Exact archive path has been verified | Done (see Packaging) |
| 25 | Windows-only checks not executed are identified | Done (below) |

## Packaging

The release folder `SMART POLICING SYSTEM/` was built from git-tracked files only, with no `.git`, `.venv`,
caches, databases, logs or development notes. `.bat`, `.txt`, `TEST_RESULTS.md` and `.env.example` use CRLF
line endings. It was zipped to `SMART POLICING SYSTEM.zip` on the build machine's desktop, and these checks
were run on the ZIP:
- `unzip -t`: no errors.
- Required files present: the four .bat files, `README_FIRST.txt`, `CLAUDE.md`, `AGENTS.md`, `requirements.txt`,
  `requirements-dev.txt`, `run.py`, `pyproject.toml`, `.env.example`, `config/*.example.json`, `app/`, `static/`
  (including vendored Leaflet, markercluster, leaflet.heat and Chart.js with their licence files), `templates/`,
  `tests/`, `sample_data/`, `TEST_RESULTS.md`, `LICENSES_AND_THIRD_PARTY_NOTICES.txt`.
- The extracted tree contains no API keys, no development IP addresses or home paths, and no personal or
  project-specific names. The only key-like strings are obviously fake values inside tests.
- The ZIP was extracted to a path containing spaces, and a fresh virtual environment was installed from its
  `requirements.txt` (downloaded from PyPI). `run.py --check` then initialised the database (integrity ok).
  The app was started from that copy and checked over HTTP: index page, health, default Ollama endpoint
  `127.0.0.1:11434`, demo load, create / update / read / delete (with confirmation), hotspots, map points,
  CSV and JSON export, the FIR page and static assets. This was repeated with Ollama unreachable: AI analysis
  failed with a clear message while everything else worked. `run.py --stop` stopped the server.
- On Linux, the launcher logic in `run.py` (used by the .bat files) moved to the next port when the port was
  taken by another program, reported "already running" on a second start, and stopped the server on `--stop`.

## Windows-only checks still to do on the first launch

1. `START_SMART_POLICING.bat` finds Python through the `py` launcher (or `python` on PATH), creates `.venv`,
   installs `requirements.txt`, initialises the database and opens the browser at `http://127.0.0.1:8000`.
2. The missing-Python message appears on a machine without Python (or with only the Microsoft Store alias).
3. A second double-click opens the running copy instead of starting another server. Port 8000 being taken
   moves the app to 8001 and later ports.
4. `STOP_SMART_POLICING.bat` stops the server. Ctrl+C or closing the window also stops it.
5. Data lands in `%LOCALAPPDATA%\SmartPolicingSystem` and survives a restart.
6. Windows Ollama at `http://127.0.0.1:11434`: discovery, model selection, chat and analysis.
7. Extracting to a folder whose path has spaces or non-ASCII characters works. (Paths with spaces were tested
   on Linux only.)
8. `RUN_TESTS.bat` installs the dev requirements and Playwright Chromium, then runs the suite.
9. Windows Defender SmartScreen or antivirus may warn about .bat files from a downloaded ZIP. Do not disable
   protection; use "More info > Run anyway" only if you trust the source.
