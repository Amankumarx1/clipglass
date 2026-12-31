from unittest.mock import patch, MagicMock
import pytest
from fastapi.testclient import TestClient

from app.main import app
from engine.probe.metadata_probe import probe_youtube_video
from engine.scoring.boundary_snapper import snap_to_sentence_boundaries
from engine.scoring.heuristic_scorer import score_heuristic_moments
from engine.signals.timeline_aligner import align_timeline_signals
from schemas.clip import TranscriptWord, TranscriptSentence
from services.file_stream import build_content_disposition
from services.ytdlp_service import (
    inspect_video,
    is_allowed_thumbnail_cdn_url,
    is_instagram_url,
    make_smart_format_selector,
    normalize_eff_height,
    normalize_media_title,
    validate_media_url,
    validate_youtube_url,
)

client = TestClient(app)


@pytest.mark.parametrize(
    "raw_url, expected_canonical",
    [
        ("https://www.instagram.com/reel/Chunk8-jurw/", "https://www.instagram.com/reel/Chunk8-jurw/"),
        ("https://instagram.com/reels/Chunk8-jurw?igsh=MzRlODBiNWFlZA==", "https://www.instagram.com/reel/Chunk8-jurw/"),
        ("https://m.instagram.com/reel/CDUMkliABpa/", "https://www.instagram.com/reel/CDUMkliABpa/"),
        ("https://www.instagram.com/marvelskies.fc/reel/CWqAgUZgCku/", "https://www.instagram.com/reel/CWqAgUZgCku/"),
        ("https://www.instagram.com/p/CDUMkliABpa/", "https://www.instagram.com/p/CDUMkliABpa/"),
        ("https://www.instagram.com/tv/C12345abcde/", "https://www.instagram.com/tv/C12345abcde/"),
        ("https://instagr.am/reel/Chunk8-jurw/", "https://www.instagram.com/reel/Chunk8-jurw/"),
        ("https://www.instagram.com/reel/Chunk8-jurw/embed/", "https://www.instagram.com/reel/Chunk8-jurw/"),
    ],
)
def test_instagram_urls_valid_and_canonicalized(raw_url, expected_canonical):
    for fn in (validate_media_url, validate_youtube_url):
        is_valid, canonical, err = fn(raw_url)
        assert is_valid is True, f"Failed for {raw_url}: {err}"
        assert canonical == expected_canonical
        assert err is None
        assert is_instagram_url(canonical) is True


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://instagram.com@evil.com/reel/Chunk8-jurw/",
        "https://user:pass@www.instagram.com/reel/Chunk8-jurw/",
        "https://fakeinstagram.com/reel/Chunk8-jurw/",
        "https://www.instagram.com.attacker.com/reel/Chunk8-jurw/",
        "https://www.instagram.com/accounts/login/",
        "https://www.instagram.com/explore/tags/reels/",
        "https://www.instagram.com/stories/instagram/12345/",
        "https://www.instagram.com/reels/audio/1234567890/",
        "https://www.instagram.com/share/reel/Chunk8-jurw/",
        "https://www.instagram.com/reel/../../etc/passwd",
        "https://www.instagram.com/reel/abc",  # too short
        "http://www.instagram.com:8443/reel/Chunk8-jurw/",
    ],
)
def test_instagram_ssrf_and_non_media_paths_rejected(bad_url):
    is_valid, canonical, err = validate_media_url(bad_url)
    assert is_valid is False, f"Should have rejected {bad_url}"
    assert canonical is None
    assert err is not None and err.code == "invalid-url"


def test_thumbnail_proxy_ssrf_allowlist():
    assert is_allowed_thumbnail_cdn_url("http://127.0.0.1/thumb.jpg") is False
    assert is_allowed_thumbnail_cdn_url("https://169.254.169.254/latest/meta-data/") is False
    assert is_allowed_thumbnail_cdn_url("https://evil.com/thumb.jpg") is False
    assert is_allowed_thumbnail_cdn_url("http://scontent.cdninstagram.com/thumb.jpg") is False  # http rejected

    res_bad = client.get("/api/v1/thumbnail-proxy", params={"url": "https://evil.com/a.jpg"})
    assert res_bad.status_code == 400


def test_portrait_resolution_and_instagram_title_normalization():
    assert normalize_eff_height(720, 1280) == 720
    assert normalize_eff_height(1080, 1920) == 1080
    assert normalize_eff_height(1920, 1080) == 1080

    assert (
        normalize_media_title(
            {"title": "Video by instagram", "description": "Gingerton dressing up\n#cats"},
            "https://www.instagram.com/reel/Chunk8-jurw/",
        )
        == "Gingerton dressing up"
    )
    assert (
        normalize_media_title(
            {"title": "My Custom Video", "description": "Ignored for YouTube"},
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        == "My Custom Video"
    )


def test_inspect_instagram_reel_portrait_and_probed_duration():
    fake_info = {
        "id": "CDUMkliABpa",
        "title": "Video by clippedinandfree",
        "description": "Wild downhill mountain bike POV\n#mtb #reels",
        "uploader": "clippedinandfree",
        "duration": None,
        "thumbnail": "https://scontent.cdninstagram.com/v/t51.2885-15/reel_cover.jpg",
        "http_headers": {"User-Agent": "Mozilla/5.0"},
        "formats": [
            {"format_id": "1", "ext": "mp4", "vcodec": None, "acodec": "none", "url": "https://scontent.cdninstagram.com/prog.mp4"},
            {"format_id": "dash-a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "tbr": 131.5, "url": "https://scontent.cdninstagram.com/a.m4a"},
            {"format_id": "dash-v360", "ext": "mp4", "vcodec": "avc1.4d401f", "acodec": "none", "width": 322, "height": 572, "url": "https://scontent.cdninstagram.com/v360.mp4"},
            {"format_id": "dash-v720", "ext": "mp4", "vcodec": "avc1.4d401f", "acodec": "none", "width": 720, "height": 1280, "url": "https://scontent.cdninstagram.com/v720.mp4"},
        ],
    }

    mock_ydl = MagicMock()
    mock_ydl.__enter__.return_value.extract_info.return_value = fake_info

    with patch("services.ytdlp_service.yt_dlp.YoutubeDL", return_value=mock_ydl), patch(
        "services.ytdlp_service.probe_stream_media_info",
        return_value={"duration": 14, "width": 720, "height": 1280, "vcodec": "h264", "acodec": "aac"},
    ):
        resp, err = inspect_video("https://www.instagram.com/reel/CDUMkliABpa/?igsh=foo")

    assert err is None
    assert resp is not None
    assert resp.id == "CDUMkliABpa"
    assert resp.duration == 14
    assert resp.title == "Wild downhill mountain bike POV"
    assert resp.thumbnail.startswith("/api/v1/thumbnail-proxy?url=")
    heights = [h.height for h in resp.availableHeights]
    assert 720 in heights
    assert 360 in heights
    assert any(a.bitrate == 128 and a.acodec == "aac" for a in resp.availableAudio)
    assert resp.audioSize is not None and resp.audioSize > 0


def test_smart_format_selector_handles_portrait_and_muxed():
    selector_v720 = make_smart_format_selector(720, mode="video", container="mp4")
    formats = [
        {"format_id": "prog", "ext": "mp4", "vcodec": None, "acodec": "none", "url": "https://cdn.example/p.mp4"},
        {"format_id": "v480", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 504, "height": 896, "tbr": 900, "url": "https://cdn.example/v480.mp4"},
        {"format_id": "v720", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 720, "height": 1280, "tbr": 1800, "url": "https://cdn.example/v720.mp4"},
        {"format_id": "a1", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "tbr": 128, "url": "https://cdn.example/a1.m4a"},
    ]
    picked = next(selector_v720({"formats": formats}))
    assert picked["format_id"] == "v720+a1"

    selector_muted = make_smart_format_selector(720, mode="video_only", container="mp4")
    picked_muted = next(selector_muted({"formats": formats}))
    assert picked_muted["format_id"] == "v720"


def test_short_instagram_reel_autoclip_probe_and_scoring():
    fake_meta = {
        "id": "ShortReel12",
        "title": "Video by creator",
        "description": "Quick 14s editing trick that blew up",
        "uploader": "creator",
        "duration": None,
        "http_headers": {"User-Agent": "Mozilla/5.0"},
        "formats": [
            {"format_id": "0", "ext": "mp4", "vcodec": None, "acodec": "none", "url": "https://scontent.cdninstagram.com/muxed.mp4"},
        ],
    }
    mock_ydl = MagicMock()
    mock_ydl.__enter__.return_value.extract_info.return_value = fake_meta

    with patch("engine.probe.metadata_probe.yt_dlp.YoutubeDL", return_value=mock_ydl), patch(
        "engine.probe.metadata_probe.probe_stream_duration", return_value=14
    ):
        probe, err = probe_youtube_video("https://www.instagram.com/reel/ShortReel12/", duration_cap_seconds=3600)

    assert err is None and probe is not None
    assert probe.duration == 14
    assert probe.title == "Quick 14s editing trick that blew up"
    assert probe.dash_formats["video"] is not None
    assert probe.dash_formats["audio"] is not None

    # Ensure boundary snapper & heuristic scorer handle short 14s Reels gracefully (even when min=20)
    words = [TranscriptWord(word=w, start=i * 0.8, end=(i + 1) * 0.8) for i, w in enumerate("this secret editing trick went viral fast today".split())]
    sents = [TranscriptSentence(text="this secret editing trick went viral fast today", start=0.0, end=12.0, words=words)]
    s, e = snap_to_sentence_boundaries(0.0, 14.0, sents, words, min_duration=20.0, max_duration=60.0, video_duration=14.0)
    assert 0.0 <= s < e <= 14.0

    signals = align_timeline_signals(probe)
    moments = score_heuristic_moments(signals, sents, words, target_duration_min=20, target_duration_max=60, clip_count=3, video_duration=14)
    assert len(moments) >= 1
    assert 0.0 <= moments[0].start < moments[0].end <= 14.0


def test_endpoints_accept_instagram_reel_urls():
    # Reject SSRF / invalid Instagram accounts page
    r_bad = client.post("/api/clip/jobs", json={"url": "https://www.instagram.com/accounts/login/", "consent": True})
    assert r_bad.status_code == 400

    # Accept valid Instagram Reel inspect via mock
    mock_ydl = MagicMock()
    mock_ydl.__enter__.return_value.extract_info.return_value = {
        "id": "Chunk8-jurw",
        "title": "Video by instagram",
        "description": "Test Instagram Reel",
        "uploader": "Instagram",
        "duration": 15,
        "thumbnail": "https://instagram.fagr1-2.fna.fbcdn.net/cover.jpg",
        "formats": [
            {"format_id": "v", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 720, "height": 1280, "url": "https://fbcdn.net/v.mp4"}
        ],
    }
    with patch("services.ytdlp_service.yt_dlp.YoutubeDL", return_value=mock_ydl):
        r_ok = client.get("/api/inspect", params={"url": "https://www.instagram.com/reel/Chunk8-jurw/"})
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["title"] == "Test Instagram Reel"
    assert body["availableHeights"][0]["height"] == 720


def test_content_disposition_emoji_latin1_safe():
    ascii_fn, cd = build_content_disposition("I definitely need a mountain lake 🏔😍.mp4")
    cd.encode("latin-1")  # Must never raise UnicodeEncodeError in Starlette headers
    assert ascii_fn.endswith(".mp4")
    assert "I definitely need a mountain lake.mp4" in ascii_fn
    assert "filename*=UTF-8''" in cd
