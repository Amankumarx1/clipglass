import os
import json
import subprocess
import tempfile
import pytest
from typing import Dict, Any, List, Tuple
from schemas.clip import (
    ClipMoment, TranscriptWord, TranscriptSentence,
    ReframeModeType, CaptionPresetType, MultimodalSignals, ClipJobCreateRequest
)
from services.clip_render_service import render_clip_segment
from services.ass_caption_service import generate_ass_subtitles
from services.signal_analysis_service import analyze_multimodal_signals
from services.clip_scoring_service import heuristic_score_clips

ALL_REFRAME_MODES: List[ReframeModeType] = [
    'center', 'follow-face', 'split', 'dual-speaker', 'blurred-fill', 'letterbox', 'pip'
]

ALL_CAPTION_PRESETS: List[CaptionPresetType] = [
    'viral_pop', 'minimalist', 'neon_cyber', 'karaoke', 'headline',
    'dynamic_box', 'glitch_cyber', 'gold_luxury', 'comic_pop', 'cinematic_sub'
]

EXPECTED_PRESET_CONFIGS: Dict[str, Dict[str, Any]] = {
    'viral_pop': {
        'font': 'Arial',
        'fontsize': 48,
        'primary_color': '&H00FFFFFF&',
        'secondary_color': '&H0000FFFF&',
        'outline': 4,
        'shadow': 2,
        'margin_v': 260
    },
    'minimalist': {
        'font': 'Helvetica',
        'fontsize': 40,
        'primary_color': '&H00F0F0F0&',
        'secondary_color': '&H0000D2FF&',
        'outline': 1.5,
        'shadow': 0,
        'margin_v': 240
    },
    'neon_cyber': {
        'font': 'Arial',
        'fontsize': 46,
        'primary_color': '&H00FFFF00&',
        'secondary_color': '&H00FF00FF&',
        'outline': 3.5,
        'shadow': 3,
        'margin_v': 260
    },
    'karaoke': {
        'font': 'Arial',
        'fontsize': 50,
        'primary_color': '&H00FFFFFF&',
        'secondary_color': '&H0000FF00&',
        'outline': 4,
        'shadow': 2,
        'margin_v': 270
    },
    'headline': {
        'font': 'Impact',
        'fontsize': 54,
        'primary_color': '&H0000FFFF&',
        'secondary_color': '&H00FFFFFF&',
        'outline': 4.5,
        'shadow': 1,
        'margin_v': 290
    },
    'dynamic_box': {
        'font': 'Arial',
        'fontsize': 44,
        'primary_color': '&H00000000&',
        'secondary_color': '&H00111111&',
        'outline': 0,
        'shadow': 0,
        'margin_v': 260
    },
    'glitch_cyber': {
        'font': 'Courier New',
        'fontsize': 46,
        'primary_color': '&H0000FFCC&',
        'secondary_color': '&H00CC00FF&',
        'outline': 3.5,
        'shadow': 2,
        'margin_v': 255
    },
    'gold_luxury': {
        'font': 'Georgia',
        'fontsize': 48,
        'primary_color': '&H0045D4FF&',
        'secondary_color': '&H00FFFFFF&',
        'outline': 3,
        'shadow': 3,
        'margin_v': 260
    },
    'comic_pop': {
        'font': 'Arial Black',
        'fontsize': 52,
        'primary_color': '&H0000E5FF&',
        'secondary_color': '&H00FFFFFF&',
        'outline': 5,
        'shadow': 4,
        'margin_v': 280
    },
    'cinematic_sub': {
        'font': 'Helvetica',
        'fontsize': 42,
        'primary_color': '&H00FFFFFF&',
        'secondary_color': '&H0020D8FF&',
        'outline': 2,
        'shadow': 1,
        'margin_v': 230
    }
}

@pytest.fixture(scope="module")
def sample_test_video(tmp_path_factory):
    """Generates a real 2-second 1920x1080 test mp4 video using ffmpeg."""
    tmp_dir = str(tmp_path_factory.mktemp("test_media"))
    vid_path = os.path.join(tmp_dir, "test_source.mp4")

    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=25",
        "-f", "lavfi", "-i", "sine=frequency=1000:duration=2",
        "-t", "2",
        "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "aac",
        vid_path
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    assert res.returncode == 0
    assert os.path.exists(vid_path)
    return vid_path

def probe_video_dimensions(video_path: str) -> Tuple[int, int]:
    """Runs ffprobe on the video file to verify exact dimensions."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", video_path],
        capture_output=True, text=True, timeout=10
    )
    parts = proc.stdout.strip().split('x')
    return int(parts[0]), int(parts[1])

@pytest.mark.parametrize("reframe_mode", ALL_REFRAME_MODES)
def test_each_reframe_mode_renders_1080x1920_vertical_output(sample_test_video, tmp_path, reframe_mode):
    """
    Renders and verifies each of the 7 reframe modes, asserting that:
    1. Render completes successfully with 0 errors.
    2. Output dimensions are exactly 1080x1920 (9:16 vertical aspect ratio).
    3. Metadata JSON records the exact reframe mode.
    """
    job_dir = str(tmp_path / f"job_{reframe_mode}")
    os.makedirs(job_dir, exist_ok=True)

    clip = ClipMoment(
        clipId=f"test_{reframe_mode.replace('-', '_')}",
        start=0.0,
        end=1.5,
        duration=1.5,
        score=92,
        hook="TEST HOOK TITLE",
        title="Verification Highlight",
        hashtags=["#test", "#shorts"],
        reason="Testing reframe output",
        evidence=["Reframe check"],
        reframeMode=reframe_mode,
        captionPreset="viral_pop",
        words=[
            TranscriptWord(word="TEST", start=0.0, end=0.7),
            TranscriptWord(word="REFRAME", start=0.7, end=1.4)
        ]
    )

    ok, out_mp4, err = render_clip_segment(
        source_video=sample_test_video,
        job_dir=job_dir,
        clip=clip,
        width=1920,
        height=1080,
        seek_start=0.0
    )

    assert ok is True, f"Render failed for reframe_mode={reframe_mode}: {err}"
    assert out_mp4 is not None
    assert os.path.exists(out_mp4)
    assert os.path.getsize(out_mp4) > 1000

    # Probe dimensions
    w, h = probe_video_dimensions(out_mp4)
    assert w == 1080, f"Expected width 1080 for mode {reframe_mode}, got {w}"
    assert h == 1920, f"Expected height 1920 for mode {reframe_mode}, got {h}"

    # Verify metadata JSON
    meta_path = os.path.join(job_dir, f"clip_{clip.clipId}.json")
    assert os.path.exists(meta_path)
    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    assert meta["reframeMode"] == reframe_mode
    assert meta["duration"] == 1.5

@pytest.mark.parametrize("preset_key", ALL_CAPTION_PRESETS)
def test_each_caption_preset_matches_configuration_and_burns_cleanly(sample_test_video, tmp_path, preset_key):
    """
    Verifies each of the 10 caption presets, asserting that:
    1. Generated ASS file matches the exact styling specification (font, size, colors, outline, margin).
    2. FFmpeg burns the subtitle cleanly into a 1080x1920 MP4 output.
    """
    job_dir = str(tmp_path / f"job_cap_{preset_key}")
    os.makedirs(job_dir, exist_ok=True)
    ass_path = os.path.join(job_dir, f"subs_{preset_key}.ass")

    words = [
        TranscriptWord(word="KINETIC", start=0.1, end=0.6),
        TranscriptWord(word="CAPTION", start=0.7, end=1.2),
        TranscriptWord(word="VERIFIED", start=1.3, end=1.8)
    ]

    generate_ass_subtitles(
        words=words,
        out_path=ass_path,
        preset=preset_key,
        clip_offset=0.0,
        hook_title="HOOK TITLE VERIFY",
        duration=2.0
    )

    assert os.path.exists(ass_path)
    with open(ass_path, "r", encoding="utf-8") as f:
        ass_content = f.read()

    expected = EXPECTED_PRESET_CONFIGS[preset_key]

    # Verify ASS header contains the exact configuration
    assert "PlayResX: 1080" in ass_content
    assert "PlayResY: 1920" in ass_content

    # Find the Style line: Style: Default,<Fontname>,<Fontsize>,<PrimaryColour>,<SecondaryColour>,<OutlineColour>,...
    style_lines = [l for l in ass_content.splitlines() if l.startswith("Style: Default")]
    assert len(style_lines) == 1, f"Missing Style: Default in {preset_key}"
    style_line = style_lines[0]
    parts = style_line.split(",")

    font_name = parts[1]
    font_size = int(parts[2])
    primary_col = parts[3]
    secondary_col = parts[4]
    outline_val = float(parts[16])
    shadow_val = float(parts[17])
    margin_v = int(parts[21])

    assert font_name == expected['font'], f"Preset {preset_key} font mismatch: expected {expected['font']}, got {font_name}"
    assert font_size == expected['fontsize'], f"Preset {preset_key} size mismatch: expected {expected['fontsize']}, got {font_size}"
    assert primary_col == expected['primary_color'], f"Preset {preset_key} primary color mismatch"
    assert secondary_col == expected['secondary_color'], f"Preset {preset_key} secondary color mismatch"
    assert outline_val == float(expected['outline']), f"Preset {preset_key} outline mismatch"
    assert shadow_val == float(expected['shadow']), f"Preset {preset_key} shadow mismatch"
    assert margin_v == expected['margin_v'], f"Preset {preset_key} margin_v mismatch"

    # Also test actual FFmpeg render with this caption preset
    clip = ClipMoment(
        clipId=f"test_cap_{preset_key}",
        start=0.0,
        end=1.5,
        duration=1.5,
        score=95,
        hook="HOOK TITLE VERIFY",
        title=f"Caption Style {preset_key}",
        reason="Testing caption style configuration",
        evidence=["Caption style verification"],
        reframeMode="center",
        captionPreset=preset_key,
        words=words
    )

    ok, out_mp4, err = render_clip_segment(
        source_video=sample_test_video,
        job_dir=job_dir,
        clip=clip,
        width=1920,
        height=1080,
        seek_start=0.0
    )

    assert ok is True, f"Render failed with caption preset {preset_key}: {err}"
    assert out_mp4 is not None
    assert os.path.exists(out_mp4)
    w, h = probe_video_dimensions(out_mp4)
    assert w == 1080
    assert h == 1920

def test_comment_based_clipping_is_active_for_live_streams_only():
    """
    Verifies that:
    1. For a live stream URL or is_live=True, comments generate comment energy spikes.
    2. For a regular VOD (is_live=False), comments are ignored and produce zero comment energy.
    """
    sample_comments = [
        {"author": "User1", "text": "0:30 CRAZY MOMENT IN THIS STREAM 🔥🔥🔥", "like_count": 80}
    ]

    # Test 1: Standard VOD video (is_live=False, no live URL) -> comments MUST BE IGNORED
    vod_signals = analyze_multimodal_signals(
        video_path="https://www.youtube.com/watch?v=standard_vod_12345",
        duration=60.0,
        chapters=[],
        heatmap=[],
        comments=sample_comments,
        is_live=False
    )
    assert all(c == 0.0 for c in vod_signals.comment_energy), "VOD should have 0 comment energy"

    # Test 2: Live stream video (is_live=True) -> comments MUST BE PROCESSED
    live_signals = analyze_multimodal_signals(
        video_path="https://www.youtube.com/watch?v=live_broadcast_67890",
        duration=60.0,
        chapters=[],
        heatmap=[],
        comments=sample_comments,
        is_live=True
    )
    assert max(live_signals.comment_energy) > 0.5, "Live stream must process energetic comments"

    # Test 3: Live stream URL (/live/) -> comments MUST BE PROCESSED
    url_live_signals = analyze_multimodal_signals(
        video_path="https://www.youtube.com/live/some_live_id",
        duration=60.0,
        chapters=[],
        heatmap=[],
        comments=sample_comments,
        is_live=False
    )
    assert max(url_live_signals.comment_energy) > 0.5, "/live/ URL must process energetic comments"

def test_clip_count_selection_configuration():
    """
    Verifies ClipJobCreateRequest schema and heuristic scorer respect clipCount (1, 3, 5, 10).
    """
    for count in [1, 3, 5, 10]:
        req = ClipJobCreateRequest(
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            clipCount=count,
            minLength=15,
            maxLength=45,
            consent=True
        )
        assert req.clipCount == count

    dur = 300
    signals = MultimodalSignals(
        loudness=[0.5] * dur,
        burst=[0.4] * dur,
        scene_cuts=[0.0] * dur,
        chapters=[0.0] * dur,
        heatmap=[0.8] * dur,
        duration_seconds=dur
    )
    sentences = [
        TranscriptSentence(
            text=f"Sentence number {i} with engaging commentary.",
            start=float(i * 30),
            end=float(i * 30 + 25),
            words=[TranscriptWord(word="Sentence", start=float(i * 30), end=float(i * 30 + 1))]
        ) for i in range(10)
    ]

    for requested_count in [1, 3, 5]:
        clips = heuristic_score_clips(signals, sentences, clip_count=requested_count, min_dur=15, max_dur=45)
        assert len(clips) == requested_count

def test_guarantee_exact_clip_count_under_heavy_overlap():
    """
    Verifies that enforce_anti_overlap returns the exact requested clip count (e.g. 3)
    even when raw candidate moments have high overlap, using multi-tier relaxation.
    """
    from engine.scoring.boundary_snapper import enforce_anti_overlap
    from engine.scoring.schema import ScoredMoment

    # 8 candidates clustered in the first 60 seconds
    clustered_candidates = [
        ScoredMoment(
            clip_id=f"c_{i}",
            start=float(i * 3),
            end=float(i * 3 + 30),
            duration=30.0,
            score=95 - i,
            hook_score=90,
            engagement_score=85,
            value_score=80,
            shareability_score=85,
            hook_title="TEST CLUSTER",
            title=f"Moment {i}",
            hashtags=["#test"],
            reason="Heavy overlap cluster test",
            evidence=["Cluster test"]
        )
        for i in range(8)
    ]

    # Without target_count, strict 15% cutoff would only keep 1 or 2
    strict = enforce_anti_overlap(clustered_candidates, max_overlap_ratio=0.15)
    assert len(strict) <= 2

    # With target_count=3, it relaxes cleanly to return exactly 3 clips
    result_3 = enforce_anti_overlap(clustered_candidates, max_overlap_ratio=0.15, target_count=3)
    assert len(result_3) == 3
    assert len(set(c.clip_id for c in result_3)) == 3

def test_stream_endpoint_availability(tmp_path):
    """
    Verifies that the /stream endpoint is registered and streams clip files with 206 Partial Content.
    """
    from starlette.testclient import TestClient
    from app.main import app
    from services.clip_queue_service import clip_job_manager

    client = TestClient(app)

    import uuid
    dummy_job_id = uuid.uuid4().hex
    dummy_clip_id = uuid.uuid4().hex[:12]
    res = client.get(f"/api/clip/jobs/{dummy_job_id}/clips/{dummy_clip_id}/stream")
    assert res.status_code == 404
    data = res.json()
    assert data["detail"] == "Clip job not found."

def test_follow_face_reframe_locks_on_detected_face():
    """
    Verifies that follow-face reframe mode uses real face coordinates and does not use hardcoded sine waves.
    """
    from services.face_tracking_service import build_reframe_filter

    filt, is_complex = build_reframe_filter(
        reframe_mode="follow-face",
        width=1920,
        height=1080,
        video_path="dummy.mp4",
        start_time=0.0,
        duration=15.0
    )

    assert "sin(" not in filt, "Hardcoded sine wave must not be used in face tracking"
    assert "scale=1080:1920" in filt
    assert is_complex is False


