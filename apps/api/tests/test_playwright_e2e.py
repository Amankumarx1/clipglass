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
    is_linux = os.name != "nt"
    launch_arg_sets = (
        [["--no-sandbox", "--disable-dev-shm-usage", "--enable-webgl", "--use-gl=angle", "--use-angle=swiftshader"], ["--no-sandbox", "--disable-dev-shm-usage"]]
        if is_linux else [[]]
    )
    try:
        exec_path = pw.chromium.executable_path
        if exec_path and os.path.exists(exec_path):
            for args in launch_arg_sets:
                try:
                    return pw.chromium.launch(headless=True, args=args) if args else pw.chromium.launch(headless=True)
                except Exception:
                    continue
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
        csp_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: csp_errors.append(msg.text) if "Content Security Policy" in msg.text else None)
        page.on("dialog", lambda dialog: dialog.accept())

        try:
            # 1. Home page opening experience: CAD controls, #dockEq drawer, 3-state URL pill & #eq canvas
            page.goto(f"{live_server_url}/", wait_until="domcontentloaded")
            assert "ClipGlass" in page.title()
            page.evaluate("() => { if (window.skipIntro) window.skipIntro(); }")
            page.wait_for_function("() => document.body.classList.contains('ready')", timeout=4000)
            assert page.locator("#sideDock").is_visible()
            assert not page.locator("#mobileTopHeader").is_visible()
            page.click("#btnExplode")
            assert "Assemble" in page.inner_text("#explodeLabel")
            page.click("#dockEq")
            assert page.locator("#sessionHistoryDrawer").is_visible()
            page.keyboard.press("Escape")
            assert not page.locator("#sessionHistoryDrawer").is_visible()

            page.fill("#url", "https://youtube.com/notavideo")
            assert "is-invalid" in (page.get_attribute("#f", "class") or "")
            page.fill("#url", "youtu.be/dQw4w9WgXcQ")
            assert "is-valid" in (page.get_attribute("#f", "class") or "")
            page.fill("#url", "https://www.instagram.com/accounts/login/")
            assert "is-invalid" in (page.get_attribute("#f", "class") or "")
            page.fill("#url", "https://www.instagram.com/reel/Chunk8-jurw/?igsh=abc")
            assert "is-valid" in (page.get_attribute("#f", "class") or "")
            assert page.evaluate("() => { const c = document.getElementById('eq'); return c && c.width >= 240; }")
            assert csp_errors == [], f"CSP blocked scripts on /: {csp_errors}"

            # 2. Downloader: URL input, presets, trim toggle & Session History drawer
            page.goto(f"{live_server_url}/downloader", wait_until="domcontentloaded")
            page.click("#dockEq")
            assert page.locator("#sessionHistoryDrawer").is_visible()
            page.click("#sessionHistoryDrawer button[onclick*=\"toggleSessionDrawer\"]")
            assert not page.locator("#sessionHistoryDrawer").is_visible()

            page.fill("#downloaderUrlInput", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            assert "dQw4w9WgXcQ" in page.input_value("#downloaderUrlInput")

            # Verify equal top-to-bottom height between Left Preview Card and Right Options Card on desktop
            prev_box = page.locator("#dlPreviewCard").bounding_box()
            opts_box = page.locator("#dlOptionsCard").bounding_box()
            assert prev_box and opts_box
            assert abs(prev_box["y"] - opts_box["y"]) <= 2
            assert abs(prev_box["height"] - opts_box["height"]) <= 2

            # Custom dropdown controls: video quality & quick presets
            page.select_option("#videoQualitySelect", "1080p")
            assert page.locator("#quickPresetSelect").input_value() == "custom"

            page.select_option("#quickPresetSelect", "podcast_mp3")
            assert page.locator("#audioFormatSelect").is_visible()
            assert page.locator("#audioFormatSelect").input_value() == "mp3|320"
            assert page.locator("#startAudioBtn").is_visible()

            prev_box_audio = page.locator("#dlPreviewCard").bounding_box()
            opts_box_audio = page.locator("#dlOptionsCard").bounding_box()
            assert prev_box_audio and opts_box_audio
            assert abs(prev_box_audio["height"] - opts_box_audio["height"]) <= 2

            page.select_option("#quickPresetSelect", "best_1080p")
            assert page.locator("#videoQualitySelect").is_visible()
            assert page.locator("#startVideoBtn").is_visible()
            assert page.get_attribute("#modeVideoAudioBtn", "aria-pressed") == "true"
            page.click("#modeAudioOnlyBtn")
            assert page.get_attribute("#modeAudioOnlyBtn", "aria-pressed") == "true"
            assert page.get_attribute("#modeVideoAudioBtn", "aria-pressed") == "false"
            page.click("#modeVideoAudioBtn")

            page.click("#optTrimEnable")
            assert page.is_checked("#optTrimEnable")
            assert page.locator("#trimControlsRow").is_visible()
            assert page.locator("#downloaderConsentCheckbox").count() == 0
            assert page.is_enabled("#startVideoBtn")

            # 3. Auto Clip Studio: Open & close Explainer Short modal and Zoom Preview overlay
            page.goto(f"{live_server_url}/auto-clip", wait_until="domcontentloaded")
            page.click("button[onclick*=\"openSelectionZoomOverlay('all')\"]")
            page.wait_for_function("() => document.getElementById('selectionZoomOverlay')?.classList.contains('active') && parseFloat(getComputedStyle(document.getElementById('selectionZoomOverlay')).opacity) > 0.95", timeout=2000)
            page.keyboard.press("Escape")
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

            # 6. Video Trimmer, Jobs, Recent, Settings, FAQ, Help & Legal pages
            page.goto(f"{live_server_url}/video-trimmer", wait_until="domcontentloaded")
            page.click("#opRemoveBtn")
            page.click("#opTrimBtn")
            page.click("#cutModeEncodeBtn")
            page.click("#cutModeCopyBtn")

            for utility_route in ("/jobs", "/recent", "/how-it-works", "/terms", "/privacy", "/copyright", "/design"):
                resp = page.goto(f"{live_server_url}{utility_route}", wait_until="domcontentloaded")
                assert resp and resp.status == 200

            # 7. Settings: Real Light/Dark theme switch, Accent lighting tone change, persistence across reload
            page.goto(f"{live_server_url}/settings", wait_until="load")
            dark_bg = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
            page.click("#themeBtn-light")
            assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "light"
            page.wait_for_function(
                "(prev) => getComputedStyle(document.body).backgroundColor !== prev",
                arg=dark_bg,
                timeout=3000,
            )
            light_bg = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
            assert light_bg != dark_bg
            page.click("#accentBtn-blue")
            assert page.evaluate("() => document.documentElement.getAttribute('data-accent')") == "blue"
            blue_var = page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim().toLowerCase()")
            assert blue_var == "#2165f7"
            page.reload(wait_until="domcontentloaded")
            assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "light"
            assert page.evaluate("() => document.documentElement.getAttribute('data-accent')") == "blue"
            # Restore dark/orange default cleanly
            page.click("#themeBtn-dark")
            page.click("#accentBtn-orange")
            assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "dark"

            page.goto(f"{live_server_url}/faq", wait_until="domcontentloaded")
            page.fill("#faqSearchInput", "Original")
            first_summary = page.locator("#faqList details:visible summary").first
            first_summary.click()
            assert page.locator("#faqList details[open]").count() >= 1

            assert page_errors == [], f"Uncaught page errors on desktop: {page_errors}"
        finally:
            context.close()
            browser.close()


def test_playwright_settings_responsive_theme_and_accent(live_server_url):
    """Verify Theme Mode, Accent Lighting Tone, #dockThemeToggle, and crisp contrast across desktop & mobile (390px/320px)."""
    with playwright_sync.sync_playwright() as p:
        browser = _launch_headless_browser(p)
        try:
            # Desktop 1440x900: #dockThemeToggle works & persists
            ctx_d = browser.new_context(viewport={"width": 1440, "height": 900})
            page_d = ctx_d.new_page()
            page_d.goto(f"{live_server_url}/downloader", wait_until="load")
            dock_btn = page_d.locator("#dockThemeToggle")
            assert dock_btn.is_visible()
            initial_theme = page_d.get_attribute("html", "data-theme") or "dark"
            dock_btn.click()
            toggled_theme = page_d.get_attribute("html", "data-theme")
            assert toggled_theme != initial_theme
            page_d.reload(wait_until="domcontentloaded")
            assert page_d.get_attribute("html", "data-theme") == toggled_theme
            ctx_d.close()

            # Mobile 390x844 and narrow 320x700: Settings theme/accent controls & readability
            for vp_w, vp_h in [(390, 844), (320, 700)]:
                ctx_m = browser.new_context(viewport={"width": vp_w, "height": vp_h}, is_mobile=True, has_touch=True)
                page_m = ctx_m.new_page()
                page_m.goto(f"{live_server_url}/settings", wait_until="load")

                page_m.click("#themeBtn-light")
                page_m.click("#accentBtn-purple")
                page_m.wait_for_function(
                    "() => getComputedStyle(document.querySelector('h1')).color === 'rgb(15, 23, 42)'",
                    timeout=3000,
                )

                assert page_m.get_attribute("html", "data-theme") == "light"
                assert page_m.get_attribute("html", "data-accent") == "purple"
                assert page_m.get_attribute("#themeBtn-light", "aria-pressed") == "true"
                assert page_m.get_attribute("#accentBtn-purple", "aria-pressed") == "true"

                metrics = page_m.evaluate("""() => ({
                    scrollWidth: document.documentElement.scrollWidth,
                    innerWidth: window.innerWidth,
                    h1Color: getComputedStyle(document.querySelector('h1')).color,
                    swatchText: getComputedStyle(document.getElementById('accentBtn-purple')).color
                })""")
                assert metrics["scrollWidth"] <= metrics["innerWidth"], f"Overflow at {vp_w}px: {metrics}"
                assert metrics["h1Color"] == "rgb(15, 23, 42)", f"Light heading contrast broken: {metrics}"
                assert metrics["swatchText"] == "rgb(255, 255, 255)", f"Swatch checkmark color broken: {metrics}"

                # Verify custom Color Pad interaction (Hex input + 2D pad click + persistence across reload & routes)
                page_m.fill("#accentHexInput", "#14B8A6")
                page_m.dispatch_event("#accentHexInput", "change")
                assert page_m.get_attribute("html", "data-accent") == "custom"
                custom_var = page_m.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim().toLowerCase()")
                assert custom_var == "#14b8a6"
                assert "#14B8A6" in page_m.inner_text("#accentBadgeText")

                pad_loc = page_m.locator("#colorPadArea")
                pad_loc.scroll_into_view_if_needed()
                pad_box = pad_loc.bounding_box()
                assert pad_box and pad_box["width"] > 100 and pad_box["height"] > 80
                pad_loc.click(position={"x": round(pad_box["width"] * 0.72), "y": round(pad_box["height"] * 0.25)})
                pad_hex = page_m.input_value("#accentHexInput")
                assert pad_hex.startswith("#") and len(pad_hex) == 7 and pad_hex != "#14B8A6"

                page_m.reload(wait_until="load")
                assert page_m.get_attribute("html", "data-accent") == "custom"
                reloaded_accent = page_m.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--accent').trim().toUpperCase()")
                assert reloaded_accent == pad_hex

                page_m.click("#themeBtn-system")
                assert page_m.get_attribute("#themeBtn-system", "aria-pressed") == "true"
                ctx_m.close()
        finally:
            browser.close()


def test_playwright_mobile_layout_and_zero_errors(live_server_url):
    routes = ["/", "/downloader", "/video-trimmer", "/auto-clip", "/auto-clip/editor", "/studio", "/settings", "/faq", "/terms", "/privacy", "/jobs", "/recent", "/design"]
    with playwright_sync.sync_playwright() as p:
        browser = _launch_headless_browser(p)
        try:
            # Verify both Mobile (390x844) and Tablet (768x1024) use Top Hamburger Navbar (NO bottom bar) with zero horizontal overflow
            for vp_name, vp_w, vp_h in [("narrow_mobile", 320, 700), ("mobile", 390, 844), ("tablet", 768, 1024)]:
                context = browser.new_context(viewport={"width": vp_w, "height": vp_h}, is_mobile=(vp_name != "tablet"), has_touch=True)
                page = context.new_page()
                page_errors = []
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on("dialog", lambda dialog: dialog.accept())

                try:
                    for route in routes:
                        resp = page.goto(f"{live_server_url}{route}", wait_until="domcontentloaded")
                        assert resp is not None and resp.status == 200, f"Route {route} on {vp_name} returned {resp.status if resp else None}"
                        if route == "/":
                            page.evaluate("() => { if (window.skipIntro) window.skipIntro(); }")
                            page.wait_for_function("() => document.body.classList.contains('ready')", timeout=3000)

                        # Top hamburger navbar visible at top; bottom/side dock hidden (no bottom bar!)
                        topbar = page.locator("#mobileTopHeader")
                        assert topbar.is_visible(), f"Top hamburger navbar missing on {vp_name} {route}"
                        top_box = topbar.bounding_box()
                        assert top_box and top_box["y"] == 0 and top_box["height"] <= 68, f"Top navbar misplaced on {vp_name} {route}: {top_box}"
                        assert not page.locator("#sideDock").is_visible(), f"Bottom/side dock must stay hidden on {vp_name} {route}"

                        metrics = page.evaluate("() => ({ scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth })")
                        assert metrics["scrollW"] <= metrics["innerW"] + 2, f"Horizontal overflow on {vp_name} ({vp_w}px) {route}: {metrics}"

                    # Exercise Hamburger Menu open/close and check labels aren't truncated
                    page.goto(f"{live_server_url}/auto-clip", wait_until="domcontentloaded")
                    page.click("#mobileMenuBtn")
                    assert page.locator("#mobileMenuDrawer").is_visible()
                    assert page.get_attribute("#mobileMenuBtn", "aria-expanded") == "true"
                    nav_trunc = page.evaluate("""() => Array.from(document.querySelectorAll('.mobile-nav-title')).filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.textContent)""")
                    assert nav_trunc == [], f"Hamburger drawer nav labels truncated on {vp_name}: {nav_trunc}"
                    page.click("#mobileMenuCloseBtn")
                    assert not page.locator("#mobileMenuDrawer").is_visible()
                    assert page.get_attribute("#mobileMenuBtn", "aria-expanded") == "false"

                    # Verify mobile/tablet header buttons: Theme toggle & Session History drawer
                    init_theme = page.get_attribute("html", "data-theme") or "dark"
                    page.click("#mobileThemeToggle")
                    assert page.get_attribute("html", "data-theme") != init_theme
                    page.click("#mobileThemeToggle")
                    assert page.get_attribute("html", "data-theme") == init_theme

                    page.click("#mobileSessionBtn")
                    assert page.locator("#sessionHistoryDrawer").is_visible()
                    page.keyboard.press("Escape")
                    assert not page.locator("#sessionHistoryDrawer").is_visible()

                    # Ensure key interactive URL bar controls fit cleanly inside viewport
                    fetch_clip_box = page.locator("#clipFetchBtn").bounding_box()
                    assert fetch_clip_box and (fetch_clip_box["x"] + fetch_clip_box["width"]) <= vp_w

                    page.goto(f"{live_server_url}/downloader", wait_until="domcontentloaded")
                    inspect_box = page.locator("#inspectBtn").bounding_box()
                    assert inspect_box and (inspect_box["x"] + inspect_box["width"]) <= vp_w

                    page.goto(f"{live_server_url}/video-trimmer", wait_until="domcontentloaded")
                    fetch_box = page.locator("#quickVideoFetchBtn").bounding_box()
                    assert fetch_box and (fetch_box["x"] + fetch_box["width"]) <= vp_w

                    assert page_errors == [], f"Uncaught page errors on {vp_name}: {page_errors}"
                finally:
                    context.close()
        finally:
            browser.close()


def test_playwright_opening_reduced_motion_immediately_ready(live_server_url):
    with playwright_sync.sync_playwright() as p:
        browser = _launch_headless_browser(p)
        context = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
        page = context.new_page()
        try:
            page.goto(f"{live_server_url}/", wait_until="domcontentloaded")
            ready = page.evaluate("() => document.body.classList.contains('ready') && getComputedStyle(document.body).overflowY !== 'hidden'")
            assert ready is True
        finally:
            context.close()
            browser.close()


def test_playwright_popup_notifications_appear_and_disappear(live_server_url):
    with playwright_sync.sync_playwright() as p:
        browser = _launch_headless_browser(p)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        try:
            for route in ("/", "/downloader"):
                page.goto(f"{live_server_url}{route}", wait_until="domcontentloaded")
                if route == "/":
                    page.evaluate("() => { if (window.skipIntro) window.skipIntro(); }")
                page.evaluate("() => window.showToast('Temporary popup test notice', 'success', 1400)")
                toast = page.locator("#globalPopupNotification")
                toast.wait_for(state="visible", timeout=3000)
                page.wait_for_timeout(320)
                # Ensure hover + mouseleave pauses cleanly and then auto-dismisses instead of sticking forever
                toast.hover()
                assert toast.is_visible()
                page.mouse.move(10, 10)
                toast.wait_for(state="detached", timeout=4000)
                assert page.locator("#globalPopupNotification").count() == 0

            # Verify #inspectNotificationBanner floats as fixed popup without shifting cards and auto-disappears
            page.goto(f"{live_server_url}/downloader", wait_until="domcontentloaded")
            before_box = page.locator("#dlPreviewCard").bounding_box()
            page.evaluate("() => window.showFloatingBanner('inspectNotificationBanner', { durationMs: 900, timerKey: '__inspectBannerTimer' })")
            banner = page.locator("#inspectNotificationBanner")
            banner.wait_for(state="visible", timeout=3000)
            after_box = page.locator("#dlPreviewCard").bounding_box()
            pos = page.evaluate("() => getComputedStyle(document.getElementById('inspectNotificationBanner')).position")
            assert pos == "fixed"
            assert before_box and after_box and abs(before_box["y"] - after_box["y"]) <= 1
            banner.wait_for(state="hidden", timeout=4000)
            assert "hidden" in (banner.get_attribute("class") or "")
        finally:
            context.close()
            browser.close()
