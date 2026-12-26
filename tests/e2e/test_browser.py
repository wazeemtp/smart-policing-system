"""Browser-level tests of the real running application (Playwright + Chromium/Chrome).

The server is started as a subprocess with a temporary data directory. AI responses come from a mocked
Ollama server so results are deterministic. Skipped automatically when Playwright is not installed.
Screenshots are written to SPS_SCREENSHOT_DIR (default: <tmp>/screenshots).
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

playwright_api = pytest.importorskip("playwright.sync_api")
from tests.fakes import FakeLLMServer, install_ollama  # noqa: E402
from tests.test_ollama import GOOD, NARRATIVE  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SIZES = {"desktop": (1920, 1080), "laptop": (1366, 768), "narrow": (390, 844)}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def fake_ollama():
    fake = FakeLLMServer().start()
    # Streaming chat gets the plain reply; the non-streaming complaint analysis gets a valid extraction.
    install_ollama(fake, models=("tinyllama:latest", "mock-model:1b"), analysis_reply=json.dumps(GOOD),
                   chat_reply="The computed facts show H1 is the highest-count hotspot. This reflects recorded incidents only.")
    yield fake
    fake.stop()


@pytest.fixture(scope="module")
def server(tmp_path_factory, fake_ollama):
    data_dir = tmp_path_factory.mktemp("e2e-data")
    port = free_port()
    env = {**os.environ, "SPS_DATA_DIR": str(data_dir), "SPS_OLLAMA_URL": fake_ollama.url, "PYTHONUNBUFFERED": "1"}
    for k in ("SPS_OPENAI_API_KEY", "SPS_ANTHROPIC_API_KEY", "SPS_NVIDIA_API_KEY"):
        env.pop(k, None)
    log = open(data_dir / "server.log", "w")
    proc = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--no-browser", "--port", str(port)],
                            cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            break
        except OSError:
            time.sleep(0.25)
    else:
        proc.kill()
        pytest.fail("server did not start: " + (data_dir / "server.log").read_text())
    yield {"base": base, "data_dir": data_dir, "proc": proc}
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    log.close()


@pytest.fixture(scope="module")
def browser():
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception:  # noqa: BLE001 - fall back to Playwright's bundled Chromium
            b = p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture(scope="module")
def shots(tmp_path_factory):
    d = Path(os.environ.get("SPS_SCREENSHOT_DIR") or tmp_path_factory.mktemp("screenshots"))
    d.mkdir(parents=True, exist_ok=True)
    return d


# Literal "null"/"undefined"/"NaN"/"[object Object]" in visible text means a value leaked into the DOM unformatted.
STRAY_TEXT_JS = r"""(() => { const m = document.body.innerText.match(/\b(null|undefined|NaN)\b|\[object Object\]/g);
  return m ? m.join(",") : ""; })()"""


@pytest.fixture
def page(browser, server):
    # bypass_csp only lets Playwright's own wait_for_function helpers run; the app itself is unchanged.
    ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True, bypass_csp=True)
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.errors = errors
    yield pg
    stray = pg.evaluate(STRAY_TEXT_JS) if pg.url.startswith("http") else ""
    ctx.close()
    assert not errors, f"JavaScript errors: {errors}"
    assert not stray, f"Visible placeholder text rendered by a bug: {stray}"


def api(server, method, path, body=None, token=None):
    req = urllib.request.Request(server["base"] + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"X-CSRF-Token": token} if token else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def token_of(page):
    return page.locator('meta[name="csrf-token"]').get_attribute("content")


def open_app(page, server, view="dashboard"):
    page.goto(f"{server['base']}/#/{view}")
    page.wait_for_selector(".nav a.active")
    page.wait_for_load_state("networkidle")


def test_01_empty_dashboard_then_demo_data(page, server, shots):
    open_app(page, server)
    page.wait_for_selector("#feed-list .empty-state")
    assert "No incidents are stored yet" in page.inner_text("#feed-list")
    assert page.inner_text("#kpis .kpi-value >> nth=0") == "0"
    page.screenshot(path=str(shots / "dashboard-empty-1600x950.png"))
    page.click("#feed-list .empty-state button")
    page.wait_for_selector(".feed-card")
    page.wait_for_function("document.querySelector('#kpis .kpi-value').textContent !== '0'")
    summary = api(server, "GET", "/api/analytics/summary")
    assert page.inner_text("#kpis .kpi-value >> nth=0") == str(summary["kpis"]["total"])
    assert page.inner_text("#kpis .kpi-value >> nth=3") == str(summary["kpis"]["active_hotspots"])
    assert page.inner_text("#feed-count") == str(summary["kpis"]["total"])


def test_02_map_renders_database_records(page, server):
    open_app(page, server)
    page.wait_for_selector(".leaflet-marker-icon")
    pts = api(server, "GET", "/api/map/points")
    hs = api(server, "GET", "/api/hotspots")
    # every mapped record is either an individual marker or inside a cluster bubble
    page.wait_for_function("document.querySelectorAll('.leaflet-tooltip.hs-tip').length > 0")
    singles = page.locator(".inc-marker").count()
    clustered = sum(int(t) for t in page.locator(".cluster-icon").all_inner_texts())
    assert singles + clustered == pts["plotted"]
    assert page.locator(".leaflet-tooltip.hs-tip").count() == hs["summary"]["hotspot_count"]
    assert page.locator("canvas.leaflet-heatmap-layer").count() == 1
    assert f"{pts['plotted']} mapped" in page.inner_text("#map-caption")
    assert "hotspot intensity" in page.inner_text("#dash-legend").lower()
    page.uncheck("#lyr-heat")
    assert page.locator("canvas.leaflet-heatmap-layer").count() == 0
    page.check("#lyr-heat")
    assert page.locator("canvas.leaflet-heatmap-layer").count() == 1
    page.uncheck("#lyr-hotspots")
    page.wait_for_function("document.querySelectorAll('.leaflet-tooltip.hs-tip').length === 0", timeout=5000)
    page.check("#lyr-hotspots")


def test_03_navigation(page, server):
    open_app(page, server)
    for view, marker in [("incidents", "#inc-table tbody tr"), ("analysis", "#an-narrative"), ("hotspots", ".hs-item"),
                         ("reports", "#rep-body .report-grid"), ("settings", "#settings-body .set-card"), ("dashboard", ".feed-card")]:
        page.click(f'.nav a[data-nav="{view}"]')
        page.wait_for_selector(f"#view-{view}:not(.hidden)")
        page.wait_for_selector(marker)
        assert page.get_attribute(f'.nav a[data-nav="{view}"]', "aria-current") == "page"


def test_04_create_and_edit_incident(page, server):
    open_app(page, server)
    page.click("#feed-add")
    page.fill(".modal textarea", "Fictional test incident: a bicycle was taken from outside a library.")
    page.select_option(".modal select >> nth=0", "theft")
    page.select_option(".modal select >> nth=1", "high")
    page.fill('.modal input[type="text"] >> nth=0', "Library corner (fictional)")
    box = page.locator(".modal .picker-map").bounding_box()
    page.wait_for_timeout(300)
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    lat = page.input_value('.modal input[type="number"] >> nth=0')
    assert lat
    page.click(".modal .btn-primary")
    page.wait_for_selector(".toast.ok")
    created = api(server, "GET", "/api/incidents?q=bicycle%20was%20taken")["items"][0]
    assert created["priority"] == "high" and created["has_coords"] and abs(created["latitude"] - float(lat)) < 1e-5
    page.wait_for_selector(f'.feed-card[data-id="{created["id"]}"]')
    # selection highlights the marker and shows the details drawer
    page.click(f'.feed-card[data-id="{created["id"]}"]')
    page.wait_for_selector("#dash-hotspot-drawer:not(.hidden)")
    assert created["ref"] in page.inner_text("#dash-hotspot-drawer")
    page.wait_for_selector(".inc-marker.selected")
    # edit through the detail dialog
    page.click("#dash-hotspot-drawer .btn-primary")
    page.wait_for_selector(".modal")
    page.click(".modal-foot .left .btn >> text=Edit")
    page.select_option(".modal select >> nth=1", "low")
    page.click(".modal .btn-primary >> text=Save changes")
    page.wait_for_timeout(500)
    assert api(server, "GET", f"/api/incidents/{created['id']}")["priority"] == "low"
    page.keyboard.press("Escape")


def test_05_validation_errors_are_shown(page, server):
    open_app(page, server, "incidents")
    page.click("#inc-add")
    page.click(".modal .btn-primary")
    page.wait_for_selector(".field.invalid")
    assert "required" in page.inner_text(".modal").lower()


def test_06_filters_update_kpis_charts_and_hotspots(page, server):
    open_app(page, server)
    page.wait_for_selector(".feed-card")
    page.select_option("#flt-category", "traffic_incident")
    expected = api(server, "GET", "/api/analytics/summary?category=traffic_incident")
    page.wait_for_function(f"document.querySelector('#kpis .kpi-value').textContent === '{expected['kpis']['total']}'")
    assert page.inner_text("#kpis .kpi-value >> nth=3") == str(expected["kpis"]["active_hotspots"])
    caption = page.inner_text("#hs-caption")
    assert f"{expected['hotspots']['summary']['records_in_hotspots']} in hotspots" in caption
    cats = page.locator(".feed-card .fc-title").all_inner_texts()
    assert cats and set(cats) == {"Traffic incident"}
    page.select_option("#flt-preset", "7d")
    page.wait_for_timeout(800)
    assert "7" in page.inner_text("#ts-caption") or page.inner_text("#ts-caption") in ("per day", "")
    page.select_option("#flt-category", "")
    page.select_option("#flt-preset", "all")


def test_07_ai_assistant_round_trip(page, server):
    open_app(page, server)
    api(server, "PUT", "/api/settings", {"ollama.model": "tinyllama:latest"}, token_of(page))
    page.reload()
    page.wait_for_function("document.querySelector('#chat-provider').textContent.includes('tinyllama')", timeout=15000)
    page.wait_for_selector("#chat-provider")
    page.click(".chat-log .chat-examples button >> nth=1")
    page.wait_for_selector(".msg.ai .facts-title")
    page.wait_for_function("document.querySelector('#chat-send') && !document.querySelector('#chat-send').classList.contains('hidden')", timeout=20000)
    text = page.locator(".msg.ai").last.text_content()
    assert "Computed by application" in text
    assert "Highest-count hotspot: H1" in text
    assert "The computed facts show H1" in text
    assert "AI-generated, not an official instruction" in text


def test_08_settings_persist(page, server):
    open_app(page, server, "settings")
    page.wait_for_selector("#settings-body select >> nth=1")
    page.wait_for_function("document.querySelectorAll('#settings-body .set-card')[1].querySelectorAll('option').length >= 2")
    model_select = page.locator("#settings-body .set-card >> nth=1").locator("select")
    model_select.select_option("mock-model:1b")
    page.click("text=Use selected model")
    page.wait_for_selector(".toast.ok")
    page.reload()
    page.wait_for_function("document.querySelector('#llm-status .label').textContent.includes('mock-model:1b')", timeout=15000)
    assert api(server, "GET", "/api/settings")["settings"]["ollama.model"] == "mock-model:1b"
    api(server, "PUT", "/api/settings", {"ollama.model": "tinyllama:latest"}, token_of(page))


def test_09_export_csv_and_json(page, server, tmp_path):
    open_app(page, server, "incidents")
    page.wait_for_selector("#inc-table tbody tr")
    with page.expect_download() as dl:
        page.click("#inc-export-csv")
    path = tmp_path / "export.csv"
    dl.value.save_as(path)
    text = path.read_text(encoding="utf-8-sig")
    total = api(server, "GET", "/api/incidents")["total"]
    assert text.splitlines()[0].startswith("ref,external_ref,category")
    assert len(text.strip().splitlines()) == total + 1
    with page.expect_download() as dl:
        page.click("#inc-export-json")
    jpath = tmp_path / "export.json"
    dl.value.save_as(jpath)
    assert json.loads(jpath.read_text(encoding="utf-8"))["count"] == total


def test_10_fir_draft_and_print_view(page, server, shots):
    inc = api(server, "GET", "/api/incidents?source=demo&limit=1")["items"][0]
    open_app(page, server, "incidents")
    page.wait_for_selector("#inc-table tbody tr")
    page.click("#inc-table tbody tr >> nth=0")
    page.wait_for_selector(".modal")
    page.click("text=FIR-style draft")
    page.wait_for_selector(".modal .fir-frame")
    assert "ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR." in page.inner_text(".modal")
    page.fill(".modal .field[data-field=complainant_name] input", "Synthetic Complainant")
    page.click("text=Save draft details")
    page.wait_for_selector(".toast.ok")
    page.keyboard.press("Escape")
    page.goto(f"{server['base']}/fir/{inc['id']}")
    body = page.inner_text("body")
    assert body.count("ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR.") >= 2
    assert "FIRST INFORMATION REPORT" in body and inc["narrative"] in body
    page.screenshot(path=str(shots / "fir-print-view-screen.png"), full_page=True)
    page.emulate_media(media="print")
    assert page.locator(".toolbar").evaluate("el => getComputedStyle(el).display") == "none"
    page.screenshot(path=str(shots / "fir-print-view-print-media.png"), full_page=True)
    pdf = page.pdf(format="A4")
    assert pdf[:4] == b"%PDF" and len(pdf) > 5000


def test_11_hotspot_detail_lists_contributing_records(page, server):
    open_app(page, server, "hotspots")
    page.wait_for_selector(".hs-item")
    page.click(".hs-item >> nth=0")
    page.wait_for_selector("#hs-detail table tr")
    hs = api(server, "GET", "/api/hotspots")["hotspots"][0]
    assert page.locator("#hs-detail table tr").count() == hs["count"]
    page.locator("#hs-controls .field", has_text="Minimum records").locator("input").fill("3")
    page.click("text=Recalculate")
    page.wait_for_timeout(800)
    assert page.locator(".hs-item").count() == api(server, "GET", "/api/hotspots?min_points=3")["summary"]["hotspot_count"]


def test_12_reports_numbers_match_api(page, server):
    open_app(page, server, "reports")
    page.wait_for_selector("#rep-body .stat-big")
    s = api(server, "GET", "/api/analytics/summary?" + "&".join(
        f"{k}={v}" for k, v in zip(("date_from", "date_to"), page.eval_on_selector_all("#rep-filters input[type=date]", "els => els.map(e => e.value)"))))
    assert page.inner_text("#rep-body .stat-big >> nth=0") == str(s["kpis"]["total"])


@pytest.mark.parametrize("size", list(SIZES))
def test_13_layout_screenshots(browser, server, shots, size):
    w, h = SIZES[size]
    ctx = browser.new_context(viewport={"width": w, "height": h}, bypass_csp=True)
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    for view in ("dashboard", "incidents", "analysis", "hotspots", "reports", "settings"):
        pg.goto(f"{server['base']}/#/{view}")
        pg.wait_for_selector(f"#view-{view}:not(.hidden)")
        pg.wait_for_load_state("networkidle")
        pg.wait_for_timeout(1200)
        # no horizontal overflow of the page itself
        overflow = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 1, f"{view} overflows horizontally by {overflow}px at {w}x{h}"
        pg.screenshot(path=str(shots / f"{view}-{w}x{h}.png"))
    ctx.close()
    assert not errors, errors


def test_14_app_works_when_ollama_unreachable(page, server, shots, fake_ollama):
    open_app(page, server)
    api(server, "PUT", "/api/settings", {"ollama.url": "http://127.0.0.1:9"}, token_of(page))
    try:
        page.reload()
        page.wait_for_function("document.querySelector('#llm-status .label').textContent.includes('unreachable')", timeout=20000)
        page.wait_for_selector(".feed-card")
        page.wait_for_selector(".leaflet-marker-icon")
        assert int(page.inner_text("#kpis .kpi-value >> nth=0")) > 0
        page.fill("#chat-input", "Explain the limitations of this heatmap.")
        page.click("#chat-send")
        page.wait_for_selector(".msg.ai.error-msg")
        text = page.locator(".msg.ai.error-msg").last.text_content()
        assert "Computed by application" in text and "AI interpretation unavailable" in text
        page.screenshot(path=str(shots / "dashboard-ollama-unreachable.png"))
        open_app(page, server, "analysis")
        page.fill("#an-narrative", "A fictional complaint about a stolen bicycle near the park on Monday evening.")
        page.click("#an-run")
        page.wait_for_selector("#an-result .notice.err")
        assert "Cannot connect" in page.inner_text("#an-result")
    finally:
        api(server, "PUT", "/api/settings", {"ollama.url": fake_ollama.url}, token_of(page))


def test_15_complaint_analysis_review_and_save(page, server):
    open_app(page, server, "analysis")
    api(server, "PUT", "/api/settings", {"ollama.model": "tinyllama:latest"}, token_of(page))
    page.reload()
    page.wait_for_function("document.querySelector('#an-provider').textContent.includes('tinyllama')", timeout=15000)
    page.fill("#an-narrative", NARRATIVE)
    page.click("#an-run")
    page.wait_for_selector("#an-result .field-cards")
    result = page.inner_text("#an-result")
    assert "complaint-analysis/1.0" in result and "Provisional triage suggestion" in result
    before = api(server, "GET", "/api/incidents")["total"]
    page.click("#an-result >> text=Save as incident")
    page.wait_for_selector("#an-result .notice.ok")
    ref = page.inner_text("#an-result .notice.ok").split("Saved as ")[1].split(".")[0]
    saved = api(server, "GET", f"/api/incidents?q={ref}")["items"][0]
    assert api(server, "GET", "/api/incidents")["total"] == before + 1
    assert saved["narrative"] == NARRATIVE and saved["source"] == "ai_analysis" and not saved["has_coords"]


def test_16_import_wizard_reports_rejected_rows(page, server, tmp_path):
    csv_path = tmp_path / "import.csv"
    csv_path.write_text("description,type,latitude,longitude\n"
                        "Fictional import row one near the canal.,theft,12.95,77.60\n"
                        "Fictional import row two with bad coordinates.,theft,123,77.60\n", encoding="utf-8")
    open_app(page, server, "incidents")
    before = api(server, "GET", "/api/incidents?source=import")["total"]
    page.click("#inc-import")
    page.set_input_files(".modal input[type=file]", str(csv_path))
    page.wait_for_selector(".modal .mapping-table")
    page.click(".modal >> text=Validate (dry run)")
    page.wait_for_selector(".modal .notice.warn")
    assert "1 of 2 rows are valid" in page.inner_text(".modal")
    assert api(server, "GET", "/api/incidents?source=import")["total"] == before
    page.click(".modal >> text=Import valid rows")
    page.wait_for_selector(".toast.ok")
    assert api(server, "GET", "/api/incidents?source=import")["total"] == before + 1


def test_17_dashboard_requeries_when_revisited(page, server):
    open_app(page, server)
    page.wait_for_selector(".feed-card")
    total = int(page.inner_text("#feed-count"))
    api(server, "POST", "/api/incidents", {"narrative": "Fictional record added from another tab.", "category": "other",
                                           "priority": "low"}, token_of(page))
    page.click('.nav a[data-nav="incidents"]')
    page.wait_for_selector("#inc-table tbody tr")
    page.click('.nav a[data-nav="dashboard"]')
    page.wait_for_function(f"document.querySelector('#feed-count').textContent === '{total + 1}'", timeout=10000)
