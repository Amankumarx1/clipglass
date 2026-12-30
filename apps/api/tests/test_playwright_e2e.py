import os
import socket
import subprocess
import sys
import time
import urllib.request
import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_server(base_url: str, timeout: float = 12.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/healthz", timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.15)
    raise RuntimeError(f"Uvicorn server failed to respond on {base_url}/healthz")


@pytest.fixture(scope="module")
def live_server_url():
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    api_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=api_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_server(base_url)
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)


def _launch_headless_browser(pw):
    # Prefer Playwright bundled Chromium (e.g. GitHub Actions CI), then local Windows Edge/Chrome
    try:
        exec_path = pw.chromium.executable_path
        if exec_path and os.path.exists(exec_path):
            return pw.chromium.launch(headless=True)
    except Exception:
        pass

    for channel in ("msedge", "chrome"):
        try:
            return pw.chromium.launch(channel=channel, headless=True)
        except Exception:
            continue

    pytest.skip("No headless Chromium, Edge, or Chrome browser available for Playwright E2E.")


def test_playwright_desktop_workflows(live_server_url):
    with playwright_sync.sync_playwright() as p:
        browser = _launch_headless_browser(p)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("dialog", lambda dialog: dialog.accept())

        try:
            # 1. Home page & CAD controls
            page.goto(f"{live_server_url}/", wait_until="domcontentloaded")
            assert "ClipGlass" in page.title()
            page.click("#btnExplode")
            assert "Assemble" in page.inner_text("#explodeLabel")

            # 2. Downloader: URL input, presets, trim toggle, consent checkbox & Session History drawer
            page.goto(f"{live_server_url}/downloader", wait_until="domcontentloaded")
            page.click("#dockEq")
            assert page.locator("#sessionHistoryDrawer").is_visible()
            page.click("#sessionHistoryDrawer button[onclick*=\"toggleSessionDrawer\"]")
            assert not page.locator("#sessionHistoryDrawer").is_visible()

            page.fill("#downloaderUrlInput", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            assert "dQw4w9WgXcQ" in page.input_value("#downloaderUrlInput")
            page.click("button[onclick*=\"podcast_mp3\"]")
            page.click("#optTrimEnable")
            assert page.is_checked("#optTrimEnable")
            assert page.locator("#trimControlsRow").is_visible()
            assert page.is_checked("#downloaderConsentCheckbox")

            # 3. Auto Clip Studio: Open & close Explainer Short modal
            page.goto(f"{live_server_url}/auto-clip", wait_until="domcontentloaded")
            page.click("#openExplainerBtn")
            assert page.locator("#explainerModal").is_visible()
            page.fill("#explainerTopicInput", "Why IMAX 70mm captures deeper detail than digital")
            page.keyboard.press("Escape")
            assert not page.locator("#explainerModal").is_visible()

            # 4. Auto Clip Editor: Switch to Effects tab, toggle checkboxes, edit trim in/out
            page.goto(f"{live_server_url}/auto-clip/editor", wait_until="domcontentloaded")
            page.click("#tabBtnEffects")
            assert page.locator("#tabContentEffects").is_visible()
            page.click("#smartZoomCheckbox")
            page.click("#kineticPunchCheckbox")
            assert page.is_checked("#kineticPunchCheckbox")
            page.fill("#editorTrimStartInput", "2")
            page.fill("#editorTrimEndInput", "18")
            page.dispatch_event("#editorTrimEndInput", "input")
            assert "LEN: 16.00s" in page.inner_text("#timelineLenLabel")

            # 5. Audio Studio: Switch modes & filter 79-module effects library
            page.goto(f"{live_server_url}/studio", wait_until="domcontentloaded")
            page.click("#modeCustomTabBtn")
            assert page.locator("#customCategoriesPanel").is_visible()
            page.click("#modeAutoTabBtn")
            assert page.locator("#autoEffectsPanel").is_visible()
            page.fill("#autoEffectsPanel #autoSearchInput", "echo")
            assert page.locator("#autoEffectsPanel #autoEffectsGrid").is_visible()

            # 6. FAQ: Filter search & expand accordion
            page.goto(f"{live_server_url}/faq", wait_until="domcontentloaded")
            page.fill("#faqSearchInput", "Original")
            first_summary = page.locator("#faqList details:visible summary").first
            first_summary.click()
            assert page.locator("#faqList details[open]").count() >= 1

            assert page_errors == [], f"Uncaught page errors on desktop: {page_errors}"
        finally:
            context.close()
            browser.close()


def test_playwright_mobile_layout_and_zero_errors(live_server_url):
    routes = ["/", "/downloader", "/auto-clip", "/auto-clip/editor", "/studio", "/faq", "/terms", "/privacy"]
    with playwright_sync.sync_playwright() as p:
        browser = _launch_headless_browser(p)
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("dialog", lambda dialog: dialog.accept())

        try:
            for route in routes:
                resp = page.goto(f"{live_server_url}{route}", wait_until="domcontentloaded")
                assert resp is not None and resp.status == 200, f"Route {route} returned {resp.status if resp else None}"
                metrics = page.evaluate("() => ({ scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth })")
                # Allow <= 2px subpixel tolerance on mobile glass glow blurs
                assert metrics["scrollW"] <= metrics["innerW"] + 2, f"Horizontal overflow on mobile {route}: {metrics}"

            assert page_errors == [], f"Uncaught page errors on mobile: {page_errors}"
        finally:
            context.close()
            browser.close()
