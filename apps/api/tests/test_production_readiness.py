import asyncio
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.config import settings
from app.main import app
from schemas.clip import ClipJobCreateRequest, ClipMoment, TranscriptSentence, TranscriptWord
from schemas.jobs import JobCreateRequest
from services.clip_queue_service import ClipJobManager
from services.queue_service import JobManager
from services.security_service import get_real_client_ip


client = TestClient(app)


def test_job_create_request_maps_frontend_shorthands():
    req_vid = JobCreateRequest(
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        mode="video-only",
        format="webm",
        quality="720p",
        consent=True,
    )
    assert req_vid.mode == "video_only"
    assert req_vid.container == "webm"
    assert req_vid.height == 720

    req_aud = JobCreateRequest(
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        mode="audio",
        format="flac",
        quality="256k",
        consent=True,
    )
    assert req_aud.audioFormat == "flac"
    assert req_aud.audioBitrate == 256

    req_best = JobCreateRequest(
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        mode="video+audio",
        quality="best",
        consent=True,
    )
    assert req_best.mode == "video"
    assert req_best.height == 4320


def test_clip_queue_zero_download_sets_ttl_and_releases_ip_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "TEMP_STORAGE_DIR", str(tmp_path))
    mgr = ClipJobManager()
    req = ClipJobCreateRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", consent=True)
    job_id = mgr.create_job(req, client_ip="203.0.113.10")
    record = mgr.get_job(job_id)
    assert record is not None
    assert mgr.active_jobs_per_ip.get("203.0.113.10") == 1

    mock_clip = ClipMoment(
        clipId="clip123",
        start=5.0,
        end=35.0,
        duration=30.0,
        score=92,
        hook="HOOK",
        title="Test Clip",
        hashtags=["#shorts"],
        reason="Peak energy",
        status="ready",
    )

    with patch("engine.pipeline.orchestrator.run_zero_download_pipeline", return_value=(True, [mock_clip], None)):
        mgr._execute_pipeline(record)

    assert record.stage == "ready"
    assert record.percent == 100.0
    assert record.completed_at is not None
    assert record.expires_at is not None
    delta_s = (record.expires_at - record.completed_at).total_seconds()
    assert abs(delta_s - settings.FILE_TTL_SECONDS) < 2
    # IP slot must be freed so another clip job can start immediately
    assert mgr.active_jobs_per_ip.get("203.0.113.10", 0) == 0

    # Idempotent cleanup must not crash or make count negative
    mgr._cleanup_job_files(record)
    assert mgr.active_jobs_per_ip.get("203.0.113.10", 0) == 0


def test_threadsafe_emit_update_from_worker_thread():
    async def _run():
        mgr = ClipJobManager()
        req = ClipJobCreateRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", consent=True)
        record_id = mgr.create_job(req, client_ip="127.0.0.5")
        record = mgr.get_job(record_id)
        try:
            q = asyncio.Queue()
            loop = asyncio.get_running_loop()
            record.listeners.append((loop, q))

            def worker():
                record.percent = 55.0
                record.emit_update()

            t = threading.Thread(target=worker)
            t.start()
            t.join(timeout=2)

            ev = await asyncio.wait_for(q.get(), timeout=2.0)
            assert ev.percent == 55.0
        finally:
            mgr.cancel_job(record_id)

    asyncio.run(_run())


def test_security_ip_spoofing_protection(monkeypatch):
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)

    # Untrusted public socket peer attempting header spoofing must be ignored
    spoofed_scope = {
        "type": "http",
        "headers": [
            (b"cf-connecting-ip", b"1.1.1.1"),
            (b"x-forwarded-for", b"8.8.8.8"),
        ],
        "client": ("198.51.100.77", 54321),
    }
    assert get_real_client_ip(Request(spoofed_scope)) == "198.51.100.77"

    # Trusted proxy peer with attacker-prepended XFF picks rightmost public IP
    xff_scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"1.2.3.4, 198.51.100.42, 10.0.0.1")],
        "client": ("127.0.0.1", 8000),
    }
    assert get_real_client_ip(Request(xff_scope)) == "198.51.100.42"


def test_clip_srt_endpoint_and_expiry_410(tmp_path):
    from services.clip_queue_service import clip_job_manager

    req = ClipJobCreateRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", consent=True)
    job_id = clip_job_manager.create_job(req, client_ip="203.0.113.55")
    try:
        record = clip_job_manager.get_job(job_id)
        record.stage = "ready"
        record.expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
        record.clips = [
            ClipMoment(
                clipId="c1",
                start=10.0,
                end=25.0,
                duration=15.0,
                score=90,
                hook="WAIT FOR IT",
                title="Test Moment",
                hashtags=["#shorts"],
                reason="Funny reaction",
                words=[
                    TranscriptWord(word="Hello", start=10.5, end=11.0),
                    TranscriptWord(word="world", start=11.1, end=11.8),
                ],
                status="ready",
            )
        ]

        srt_resp = client.get(f"/api/clip/jobs/{job_id}/clips/c1/srt")
        assert srt_resp.status_code == 200
        assert "00:00:00,500 --> 00:00:01,800" in srt_resp.text
        assert "Hello world" in srt_resp.text

        # Expire job and verify 410 Gone
        record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        expired_resp = client.get(f"/api/clip/jobs/{job_id}/clips/c1/srt")
        assert expired_resp.status_code == 410
    finally:
        clip_job_manager.jobs.pop(job_id, None)
        clip_job_manager.expired_jobs.discard(job_id)
        clip_job_manager.active_jobs_per_ip.pop("203.0.113.55", None)


def test_cors_allows_patch():
    resp = client.options(
        "/api/clip/jobs/00000000000000000000000000000000/clips/c1",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "PATCH",
        },
    )
    assert resp.status_code == 200
    assert "PATCH" in resp.headers.get("access-control-allow-methods", "")


def test_frontend_bugfixes_and_xss_guards():
    api_root = Path(__file__).resolve().parent.parent
    downloader_html = (api_root / "templates" / "downloader.html").read_text(encoding="utf-8")
    assert "const prefFmt" in downloader_html
    assert "currentMode === 'video-only' ? 'video_only'" in downloader_html

    auto_clip_html = (api_root / "templates" / "auto_clip.html").read_text(encoding="utf-8")
    assert "onclick=\"setClipLength('30s', this)\"" in auto_clip_html
    assert "words: c.words || []" in auto_clip_html
    assert "transcriptText: c.transcriptText || ''" in auto_clip_html

    app_js = (api_root / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "window.escapeHtml = escapeHtml;" in app_js


def test_single_worker_default_in_deployment_configs():
    repo_root = Path(__file__).resolve().parent.parent.parent.parent
    start_py = (repo_root / "start.py").read_text(encoding="utf-8")
    dockerfile = (repo_root / "docker" / "Dockerfile.api").read_text(encoding="utf-8")
    compose = (repo_root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "--workers\", type=int, default=1" in start_py
    assert "--workers ${WORKERS:-1}" in dockerfile
    assert "WORKERS=1" in compose


def test_orchestrator_attempts_llm_when_key_present(tmp_path, monkeypatch):
    import subprocess
    from engine.probe.metadata_probe import ProbeResult
    from engine.pipeline.orchestrator import run_zero_download_pipeline

    synth_slice = tmp_path / "slice.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=24:duration=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=25",
            "-c:v", "libx264", "-c:a", "aac", str(synth_slice),
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )

    probe = ProbeResult(
        url="https://youtube.com/watch?v=mocktest123",
        title="LLM Path Test",
        channel="Channel",
        duration=40,
        heatmap=[0.3] * 40,
        storyboard_cuts=[0.0] * 40,
        chapters=[],
        words=[TranscriptWord(word="Hello", start=2.0, end=2.5)],
        sentences=[TranscriptSentence(text="Hello.", start=2.0, end=2.5, words=[TranscriptWord(word="Hello", start=2.0, end=2.5)])],
        dash_formats={},
        has_captions=True,
    )

    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy-test-key")
    called = {"llm": False}

    async def fake_llm(*args, **kwargs):
        called["llm"] = True
        return []  # trigger heuristic fallback

    with patch("engine.pipeline.orchestrator.probe_youtube_video", return_value=(probe, None)):
        with patch("engine.pipeline.orchestrator.score_with_llm", side_effect=fake_llm):
            with patch("engine.pipeline.orchestrator.slice_winning_moment", return_value=(True, str(synth_slice), None)):
                ok, clips, err = run_zero_download_pipeline(
                    url="https://youtube.com/watch?v=mocktest123",
                    job_dir=str(tmp_path),
                    target_min=15,
                    target_max=25,
                    clip_count=1,
                )
    assert called["llm"] is True
    assert ok is True
    assert err is None


def test_vercel_deployment_artifacts_and_config(monkeypatch, tmp_path):
    import json
    import tempfile
    from app.config import _default_temp_storage_dir
    from services.file_stream import build_media_download_response

    repo_root = Path(__file__).resolve().parent.parent.parent.parent
    dockerfile_vercel = repo_root / "Dockerfile.vercel"
    vercel_json_path = repo_root / "vercel.json"
    vercelignore = repo_root / ".vercelignore"
    dockerignore = repo_root / ".dockerignore"

    assert dockerfile_vercel.exists()
    assert vercel_json_path.exists()
    assert vercelignore.exists()
    assert dockerignore.exists()

    df_text = dockerfile_vercel.read_text(encoding="utf-8")
    assert "ffmpeg" in df_text
    assert "${PORT:-80}" in df_text
    assert "--workers 1" in df_text
    assert "VERCEL=1" in df_text

    vj = json.loads(vercel_json_path.read_text(encoding="utf-8"))
    assert vj.get("fluid") is True

    ignore_text = vercelignore.read_text(encoding="utf-8")
    assert "**/venv" in ignore_text
    assert "apps/api/static/studio_effects" in ignore_text

    monkeypatch.setenv("VERCEL", "1")
    expected_tmp = os.path.join(tempfile.gettempdir(), "clipglass_downloads")
    assert _default_temp_storage_dir() == expected_tmp

    # Vercel forwarded IP extraction
    v_scope = {
        "type": "http",
        "headers": [(b"x-vercel-forwarded-for", b"203.0.113.88")],
        "client": ("169.254.1.1", 80),
    }
    assert get_real_client_ip(Request(v_scope)) == "203.0.113.88"

    # Non-range downloads stream chunked on Vercel instead of buffering FileResponse
    sample = tmp_path / "video.mp4"
    sample.write_bytes(b"0123456789" * 100)
    resp = build_media_download_response(str(sample), "video.mp4", "video/mp4")
    from fastapi.responses import StreamingResponse
    assert isinstance(resp, StreamingResponse)


def test_optional_speech_and_tts_packages_available():
    import edge_tts
    import faster_whisper
    assert hasattr(edge_tts, "Communicate")
    assert hasattr(faster_whisper, "WhisperModel")


def test_editor_styling_fields_patch_and_ass_generation(tmp_path):
    from services.clip_queue_service import clip_job_manager
    from services.ass_caption_service import generate_ass_subtitles

    req = ClipJobCreateRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", consent=True)
    job_id = clip_job_manager.create_job(req, client_ip="203.0.113.77")
    try:
        record = clip_job_manager.get_job(job_id)
        record.clips = [
            ClipMoment(
                clipId="edit1",
                start=5.0,
                end=20.0,
                duration=15.0,
                score=91,
                hook="INITIAL HOOK",
                title="Editable Moment",
                hashtags=["#shorts"],
                reason="Clear punchline",
                status="discovered",
            )
        ]

        patch_res = client.patch(
            f"/api/clip/jobs/{job_id}/clips/edit1",
            json={
                "hook": "CUSTOM HOOK",
                "transcriptText": "This edited spoken caption works end to end",
                "captionPreset": "neon_cyber",
                "reframeMode": "blurred-fill",
                "fontSize": 36,
                "verticalPos": 60,
                "highlightColor": "#22C55E",
                "fontFamily": "Georgia",
                "audioPolish": False,
            },
        )
        assert patch_res.status_code == 200
        updated = patch_res.json()["clip"]
        assert updated["fontFamily"] == "Georgia"
        assert updated["fontSize"] == 36
        assert updated["verticalPos"] == 60
        assert updated["highlightColor"] == "#22C55E"
        assert updated["audioPolish"] is False
        assert len(updated["words"]) == 8

        ass_file = tmp_path / "custom.ass"
        clip_obj = record.clips[0]
        generate_ass_subtitles(
            clip_obj.words,
            str(ass_file),
            preset=clip_obj.captionPreset,
            clip_offset=clip_obj.start,
            hook_title=clip_obj.hook,
            font_family=clip_obj.fontFamily,
            font_size=clip_obj.fontSize,
            vertical_pos=clip_obj.verticalPos,
            highlight_color=clip_obj.highlightColor,
        )
        ass_text = ass_file.read_text(encoding="utf-8")
        # #22C55E -> &H005EC522&, fontSize 36*1.65=59, verticalPos 60 -> MarginV = int(0.4*1920) = 768
        assert "Style: Default,Georgia,59," in ass_text
        assert "&H005EC522&" in ass_text
        assert ",768,1" in ass_text
        assert "This" in ass_text
    finally:
        clip_job_manager.jobs.pop(job_id, None)
        clip_job_manager.active_jobs_per_ip.pop("203.0.113.77", None)


def test_job_companion_subtitle_and_thumbnail_routes(tmp_path):
    from services.queue_service import job_manager, JobRecord

    job_id = "f" * 32
    req = JobCreateRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", consent=True)
    record = JobRecord(job_id, req, "203.0.113.89")
    record.job_dir = str(tmp_path)
    sub_file = tmp_path / "demo.srt"
    sub_file.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    img_file = tmp_path / "demo.jpg"
    img_file.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF")
    record.subtitle_path = str(sub_file)
    record.thumbnail_path = str(img_file)
    record.state = "ready"
    record.completed_at = datetime.now(timezone.utc)
    record.expires_at = record.completed_at + timedelta(minutes=10)

    # Temporarily point TEMP_STORAGE_DIR for sandbox check
    orig_dir = settings.TEMP_STORAGE_DIR
    settings.TEMP_STORAGE_DIR = str(tmp_path)
    job_manager.jobs[job_id] = record
    try:
        ev = record.to_event_data()
        assert ev.hasSubtitle is True
        assert ev.hasThumbnail is True

        r_sub = client.get(f"/api/v1/jobs/{job_id}/subtitle")
        assert r_sub.status_code == 200
        assert "Hello" in r_sub.text

        r_img = client.get(f"/api/v1/jobs/{job_id}/thumbnail")
        assert r_img.status_code == 200
        assert r_img.content.startswith(b"\xff\xd8\xff")
    finally:
        settings.TEMP_STORAGE_DIR = orig_dir
        job_manager.jobs.pop(job_id, None)


def test_downloader_and_editor_complete_feature_controls():
    api_root = Path(__file__).resolve().parent.parent
    downloader_html = (api_root / "templates" / "downloader.html").read_text(encoding="utf-8")
    for token in (
        "applyQuickPreset",
        "optTrimEnable",
        "dlChaptersContainer",
        "optSubtitlesEnable",
        "optThumbExtract",
        "optEmbedMeta",
        "audioWaveformCanvas",
        "doneExpiryCountdown",
        "copyCompletedFilename",
        "resetForAnotherDownload",
        "downloadStandaloneSubtitles",
    ):
        assert token in downloader_html, f"Missing {token} in downloader.html"
    assert "downloaderConsentCheckbox" not in downloader_html

    editor_html = (api_root / "templates" / "auto_clip_editor.html").read_text(encoding="utf-8")
    for token in (
        "transcriptTextInput",
        "editorFontSizeSlider",
        "editorVerticalPosSlider",
        "voicePolishCheckbox",
        "highlightColor",
        "fontFamily",
        "audioPolish",
    ):
        assert token in editor_html, f"Missing {token} in auto_clip_editor.html"


def test_process_registry_cancel_terminates_child():
    import sys
    from services.process_registry import run_cancellable_subprocess, terminate_job_processes

    stop_state = {"cancelled": False}
    timer = threading.Timer(0.2, lambda: stop_state.__setitem__("cancelled", True))
    timer.start()
    start_t = time.monotonic()
    try:
        rc, _, was_cancelled = run_cancellable_subprocess(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            job_id="pytest-cancel-job",
            cancel_check=lambda: stop_state["cancelled"],
            timeout=15,
        )
    finally:
        timer.cancel()
        terminate_job_processes("pytest-cancel-job")

    elapsed = time.monotonic() - start_t
    assert was_cancelled is True
    assert elapsed < 4.0

    # Ensure >100KB stderr output never deadlocks OS pipe buffer
    t_pipe = time.monotonic()
    rc_pipe, tail_pipe, can_pipe = run_cancellable_subprocess(
        [sys.executable, "-c", "import sys; sys.stderr.write('x' * 120000); sys.stderr.flush()"],
        job_id="pytest-pipe-job",
        timeout=5,
    )
    assert rc_pipe == 0
    assert can_pipe is False
    assert len(tail_pipe) > 0
    assert time.monotonic() - t_pipe < 4.0


def test_validate_blob_media_url_ssrf_and_allowlist():
    import socket
    from services.ytdlp_service import validate_blob_media_url

    with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]):
        ok, clean_url, err = validate_blob_media_url("https://demo123.public.blob.vercel-storage.com/sample-clip.mp4")
        assert ok is True
        assert clean_url == "https://demo123.public.blob.vercel-storage.com/sample-clip.mp4"
        assert err is None

    for bad_url in (
        "http://demo123.public.blob.vercel-storage.com/sample.mp4",
        "https://evil.example.com/sample.mp4",
        "https://demo123.public.blob.vercel-storage.com@evil.com/sample.mp4",
        "https://demo123.public.blob.vercel-storage.com:8080/sample.mp4",
    ):
        ok_bad, _, err_bad = validate_blob_media_url(bad_url)
        assert ok_bad is False
        assert err_bad is not None

    with patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]):
        ok_priv, _, _ = validate_blob_media_url("https://demo123.public.blob.vercel-storage.com/sample.mp4")
        assert ok_priv is False


def test_metrics_endpoint_json_and_prometheus():
    r_json = client.get("/metrics")
    assert r_json.status_code == 200
    payload = r_json.json()
    assert "uptimeSeconds" in payload
    assert "downloader" in payload
    assert "autoClip" in payload
    assert isinstance(payload["tempStorageBytes"], int)
    assert "127.0.0.1" not in r_json.text

    r_prom = client.get("/metrics?format=prometheus")
    assert r_prom.status_code == 200
    assert "text/plain" in r_prom.headers.get("content-type", "")
    assert "clipglass_jobs_total" in r_prom.text
    assert "clipglass_temp_storage_bytes" in r_prom.text


def test_ass_caption_animation_styles(tmp_path):
    from services.ass_caption_service import generate_ass_subtitles

    sample_words = [
        TranscriptWord(word="Hello", start=0.2, end=0.5),
        TranscriptWord(word="world", start=0.5, end=0.9),
    ]
    expected_tags = {
        "glitch": "\\frz-2",
        "glow": "\\blur3",
        "bounce": "\\fscx85",
        "typewriter": "\\fad(120,0)",
    }
    for anim_name, tag_snippet in expected_tags.items():
        out_ass = tmp_path / f"{anim_name}.ass"
        generate_ass_subtitles(sample_words, str(out_ass), animation_style=anim_name)
        text = out_ass.read_text(encoding="utf-8")
        assert tag_snippet in text, f"Expected {tag_snippet} for animation_style={anim_name}"


def test_llm_scorer_distributed_signal_sampling(monkeypatch):
    from engine.scoring.llm_scorer import score_with_llm
    from engine.signals.timeline_aligner import TimelineSignals

    dur = 2500
    heatmap = [0.05] * dur
    heatmap[2250] = 0.98  # Late viral peak well past line 150
    signals = TimelineSignals(dur)
    signals.loudness = [0.2] * dur
    signals.burst = [0.1] * dur
    signals.heatmap = heatmap
    signals.scene_cuts = [0.0] * dur
    sentences = [
        TranscriptSentence(
            text=f"Sentence number {i}.",
            start=float(i * 10),
            end=float(i * 10 + 4),
            words=[TranscriptWord(word=f"w{i}", start=float(i * 10), end=float(i * 10 + 1))],
        )
        for i in range(240)
    ]
    words = [w for s in sentences for w in s.words]

    captured = {}

    class _FakeResp:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content": "[]"}}]}

    async def fake_post(self, url, **kwargs):
        captured["prompt"] = kwargs["json"]["messages"][1]["content"]
        return _FakeResp()

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with patch("httpx.AsyncClient.post", new=fake_post):
        asyncio.run(score_with_llm(signals, sentences, words, clip_count=2, video_duration=dur))

    assert "[2250.0s" in captured.get("prompt", "")


def test_explainer_ui_and_editor_advanced_controls():
    api_root = Path(__file__).resolve().parent.parent
    auto_clip_html = (api_root / "templates" / "auto_clip.html").read_text(encoding="utf-8")
    for token in ("openExplainerModal", "explainerModal", "runExplainerGeneration", "explainerTopicInput"):
        assert token in auto_clip_html, f"Missing {token} in auto_clip.html"

    editor_html = (api_root / "templates" / "auto_clip_editor.html").read_text(encoding="utf-8")
    for token in (
        "smartZoomCheckbox",
        "kineticPunchCheckbox",
        "editorTrimStartInput",
        "editorTrimEndInput",
        "captionAnimSelect",
        "animationStyle",
        "smartZoom",
        "kineticPunch",
    ):
        assert token in editor_html, f"Missing {token} in auto_clip_editor.html"


def test_llm_scorer_cost_routing_and_provider_fallback(monkeypatch):
    from engine.scoring.llm_scorer import score_with_llm, select_llm_tier, estimate_llm_cost_usd
    from engine.signals.timeline_aligner import TimelineSignals

    assert select_llm_tier(prompt_chars=2500, clip_count=3) == "fast"
    assert select_llm_tier(prompt_chars=15000, clip_count=5) == "flagship"
    assert estimate_llm_cost_usd("fast", 4000, 800) < estimate_llm_cost_usd("flagship", 4000, 800)

    signals = TimelineSignals(60)
    signals.heatmap[12] = 0.9
    words = [
        TranscriptWord(word="Watch", start=10.0, end=10.4),
        TranscriptWord(word="this.", start=10.5, end=11.0),
    ]
    sentences = [TranscriptSentence(text="Watch this.", start=10.0, end=11.0, words=words)]

    calls = []

    class _Resp429:
        status_code = 429
        def json(self):
            return {}

    class _RespOK:
        status_code = 200
        def json(self):
            return {
                "choices": [{
                    "message": {
                        "content": '[{"start": 10.0, "end": 30.0, "score": 94, "hook_title": "WATCH THIS", "title": "Fallback Win", "hashtags": ["#shorts"], "reason": "Strong hook"}]'
                    }
                }]
            }

    async def fake_post(self, url, **kwargs):
        calls.append((url, kwargs.get("json", {}).get("model")))
        if "anthropic.com" in url:
            return _Resp429()
        return _RespOK()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    with patch("httpx.AsyncClient.post", new=fake_post):
        moments = asyncio.run(score_with_llm(signals, sentences, words, clip_count=2, video_duration=60))

    assert len(calls) == 2
    assert "anthropic.com" in calls[0][0]
    assert "openrouter.ai" in calls[1][0]
    assert "haiku" in (calls[0][1] or "").lower()
    assert len(moments) >= 1
    assert moments[0].title == "Fallback Win"


def test_router_500_responses_sanitize_internal_exceptions():
    with patch("routers.explainer.generate_explainer_short", side_effect=RuntimeError("C:\\internal\\secret_token_999 failed")):
        res_exp = client.post(
            "/api/v1/explainer/generate",
            json={"topic": "How lenses work", "style": "blueprint", "duration": 30},
        )
        assert res_exp.status_code == 500
        assert "secret_token_999" not in res_exp.text
        assert "C:\\internal" not in res_exp.text

    with patch("routers.jobs.job_manager.create_job", side_effect=RuntimeError("/var/private/db_pass_abc crash")):
        res_job = client.post(
            "/api/v1/jobs",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "consent": True},
        )
        assert res_job.status_code == 500
        assert "db_pass_abc" not in res_job.text
        assert "/var/private" not in res_job.text


def test_ecc_workspace_customizations_present_and_attributed():
    repo_root = Path(__file__).resolve().parent.parent.parent.parent
    assert (repo_root / "AGENTS.md").exists()
    assert (repo_root / ".agents" / "MEMORY.md").exists()
    assert (repo_root / ".agents" / "rules" / "common-security.md").exists()
    assert (repo_root / ".agents" / "rules" / "python-clipglass.md").exists()
    assert (repo_root / "apps" / "api" / "pytest.ini").exists()

    expected_skills = (
        "security-review",
        "fastapi-patterns",
        "python-patterns",
        "python-testing",
        "e2e-testing",
        "production-audit",
        "cost-aware-llm-pipeline",
        "continuous-learning-v2",
    )
    for sk in expected_skills:
        assert (repo_root / ".agents" / "skills" / sk / "SKILL.md").exists(), f"Missing ECC skill {sk}"

    instinct_files = list((repo_root / ".agents" / "instincts").glob("*.md"))
    assert len(instinct_files) >= 5

    third_party = (repo_root / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert "affaan-m/ECC" in third_party
    assert "MIT" in third_party

    ci_yml = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ecc-agentshield" in ci_yml


def test_inspect_singleflight_coalescing_and_favicon():
    import httpx
    from routers import inspect as inspect_router
    from schemas.inspect import InspectResponse

    fav = client.get("/favicon.ico", follow_redirects=False)
    assert fav.status_code == 307
    assert fav.headers.get("location") == "/static/img/icon.png"

    inspect_router.METADATA_CACHE.clear()
    inspect_router.ip_inspect_timestamps.clear()
    calls = {"count": 0}

    def slow_inspect(url: str):
        calls["count"] += 1
        time.sleep(0.12)
        return (
            InspectResponse(
                id="dQw4w9WgXcQ",
                title="Coalesced Test",
                channel="Test Channel",
                duration=120,
                thumbnail="",
                defaultFilename="Coalesced Test",
            ),
            None,
        )

    async def _run_concurrent():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            r1, r2, r3 = await asyncio.gather(
                ac.get("/api/v1/inspect", params={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}),
                ac.get("/api/v1/inspect", params={"url": "https://youtu.be/dQw4w9WgXcQ"}),
                ac.get("/api/v1/inspect", params={"url": "https://m.youtube.com/shorts/dQw4w9WgXcQ"}),
            )
            return [r1.status_code, r2.status_code, r3.status_code]

    with patch("routers.inspect.inspect_video", side_effect=slow_inspect):
        statuses = asyncio.run(_run_concurrent())
        assert statuses == [200, 200, 200]
        assert calls["count"] == 1

        # Invalid URL fails fast without dispatching inspect_video
        bad = client.get("/api/v1/inspect", params={"url": "http://127.0.0.1:8080/internal"})
        assert bad.status_code == 400
        assert calls["count"] == 1

    inspect_router.METADATA_CACHE.clear()


def test_inspect_video_computes_dynamic_audio_format_sizes():
    from services.ytdlp_service import inspect_video

    fake_info = {
        "id": "dQw4w9WgXcQ",
        "title": "Audio Format Sizing Video",
        "channel": "ClipGlass",
        "duration": 100,
        "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        "formats": [
            {"height": 1080, "vcodec": "avc1", "acodec": "none", "fps": 30, "filesize": 50_000_000},
            {"vcodec": "none", "acodec": "opus", "abr": 160, "ext": "webm", "filesize": 2_000_000},
        ],
        "subtitles": {},
        "automatic_captions": {},
        "chapters": [],
    }

    class _FakeYDL:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download=False): return fake_info

    with patch("yt_dlp.YoutubeDL", _FakeYDL):
        resp, err = inspect_video("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    assert err is None and resp is not None
    exts = {a.ext: a.approxSize for a in resp.availableAudio}
    assert set(("opus", "m4a", "mp3", "flac", "wav")).issubset(exts.keys())
    assert all(isinstance(sz, int) and sz > 0 for sz in exts.values())
    assert exts["wav"] > exts["flac"] > exts["mp3"]


def test_popup_notification_auto_dismiss_contracts():
    api_root = Path(__file__).resolve().parent.parent
    app_js = (api_root / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "mouseleave" in app_js
    assert "cg-popup-toast" in app_js
    assert "scheduleDismiss" in app_js
    assert "showFloatingBanner" in app_js
    assert "hideFloatingBanner" in app_js

    css = (api_root / "static" / "css" / "liquid-glass.css").read_text(encoding="utf-8")
    assert ".cg-popup-toast" in css
    assert ".cg-toast-progress" in css
    assert ".cg-floating-popup" in css

    studio_html = (api_root / "templates" / "audio_studio.html").read_text(encoding="utf-8")
    assert "alert(" not in studio_html

    downloader_html = (api_root / "templates" / "downloader.html").read_text(encoding="utf-8")
    assert "__inspectBannerTimer" in downloader_html
    assert "cg-floating-popup" in downloader_html

    auto_clip_html = (api_root / "templates" / "auto_clip.html").read_text(encoding="utf-8")
    assert "cg-floating-popup" in auto_clip_html


def test_inspect_prioritizes_native_and_primary_subtitles():
    from unittest.mock import patch
    from services.ytdlp_service import inspect_video, build_ytdlp_runtime_opts

    auto_caps = {
        "ab": [{"name": "Abkhazian", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=ab"}],
        "aa": [{"name": "Afar", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=aa"}],
        "af": [{"name": "Afrikaans", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=af"}],
        "ak": [{"name": "Akan", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=ak"}],
        "sq": [{"name": "Albanian", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=sq"}],
        "am": [{"name": "Amharic", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=am"}],
        "ar": [{"name": "Arabic", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=ar"}],
        "hy": [{"name": "Armenian", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=hy"}],
        "as": [{"name": "Assamese", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=as"}],
        "ay": [{"name": "Aymara", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=ay"}],
        "az": [{"name": "Azerbaijani", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=az"}],
        "bn": [{"name": "Bangla", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=bn"}],
        "bs": [{"name": "Bosnian", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=bs"}],
        "hi": [{"name": "Hindi", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&caps=asr"}],
        "hi-orig": [{"name": "Hindi (Original)", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&caps=asr"}],
        "en": [{"name": "English", "url": "https://www.youtube.com/api/timedtext?v=dQw4w9WgXcQ&tlang=en"}],
    }
    fake_info = {
        "id": "dQw4w9WgXcQ",
        "title": "Test Video",
        "uploader": "Channel",
        "language": "hi",
        "duration": 180,
        "formats": [{"height": 1080, "vcodec": "avc1", "acodec": "none", "filesize": 40_000_000}],
        "subtitles": {},
        "automatic_captions": auto_caps,
        "chapters": [],
    }

    class _FakeYDL:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download=False): return fake_info

    with patch("yt_dlp.YoutubeDL", _FakeYDL):
        resp, err = inspect_video("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    assert err is None and resp is not None
    langs = [s.lang for s in resp.availableSubtitles]
    assert "hi" in langs and "hi-orig" in langs and "en" in langs
    assert langs.index("hi") < langs.index("aa")
    opts = build_ytdlp_runtime_opts()
    assert "retries" in opts and opts["retries"] >= 2






