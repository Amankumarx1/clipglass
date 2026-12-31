from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional, Tuple
import yt_dlp
from app.config import settings
from schemas.inspect import FriendlyError
from schemas.clip import TranscriptSentence, TranscriptWord
from services.ytdlp_service import (
    validate_youtube_url,
    SubtitleQuietLogger,
    build_ytdlp_platform_opts,
    is_instagram_url,
    probe_stream_duration,
    normalize_media_title,
    normalize_eff_height,
)
from .heatmap_extractor import extract_normalized_heatmap
from .storyboard_diff import extract_storyboard_cuts
from .transcript_extractor import extract_fastpath_transcript

@dataclass
class ProbeResult:
    url: str
    title: str
    channel: str
    duration: int
    chapters: List[Dict[str, Any]] = field(default_factory=list)
    heatmap: List[float] = field(default_factory=list)
    storyboard_cuts: List[float] = field(default_factory=list)
    sentences: List[TranscriptSentence] = field(default_factory=list)
    words: List[TranscriptWord] = field(default_factory=list)
    noise_events: List[Dict[str, Any]] = field(default_factory=list)
    dash_formats: Dict[str, Any] = field(default_factory=dict)
    has_captions: bool = False
    raw_meta: Dict[str, Any] = field(default_factory=dict)

def probe_youtube_video(
    url: str,
    duration_cap_seconds: int = 3600,
    preferred_language: str = "en",
    temp_dir: Optional[str] = None
) -> Tuple[Optional[ProbeResult], Optional[FriendlyError]]:
    """
    Stage 1 Zero-Full-Download Metadata & Signal Probe.
    Downloads 0 MB video. Extracts all essential metadata, timeline signals,
    subtitles, and DASH format mappings.
    """
    is_valid, canonical_url, err = validate_youtube_url(url)
    if not is_valid or not canonical_url:
        return None, err or FriendlyError(
            code="invalid-url",
            title="Invalid Media URL",
            explanation="The provided URL is not a recognized or safe YouTube or Instagram link.",
            suggestedAction="Paste a standard YouTube video, Shorts, or Instagram Reel link."
        )

    ydl_opts: Dict[str, Any] = {
        **build_ytdlp_platform_opts(canonical_url),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "skip_download": True,
        "extract_flat": False,
        "ignoreerrors": True,
        "logger": SubtitleQuietLogger(),
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            meta = ydl.extract_info(canonical_url, download=False)
            if not meta:
                return None, FriendlyError(
                    code="probe-failed",
                    title="Inspection Failed",
                    explanation="Unable to retrieve video information from media source.",
                    suggestedAction="Check if the video is private, unlisted, or region-locked."
                )

            is_ig = is_instagram_url(canonical_url)
            formats = meta.get("formats") or []
            duration = int(float(meta.get("duration") or 0))
            if duration <= 0 and is_ig and formats:
                probe_cand = next(
                    (f for f in reversed(formats) if (f.get("url") or "").startswith(("http://", "https://"))),
                    None,
                )
                if probe_cand:
                    duration = probe_stream_duration(
                        probe_cand["url"],
                        headers=probe_cand.get("http_headers") or meta.get("http_headers"),
                    )
            if duration <= 0:
                # Live stream or unknown duration
                duration = min(duration_cap_seconds, 900)

            # Enforce hard duration cap
            effective_duration = min(duration, duration_cap_seconds)

            title = normalize_media_title(info=meta, canonical_url=canonical_url)
            channel = meta.get("channel") or meta.get("uploader") or ("@instagram" if is_ig else "Unknown Creator")
            chapters = meta.get("chapters") or []

            # 1. Heatmap Curve (0 MB download)
            heatmap = extract_normalized_heatmap(meta, effective_duration)

            # 2. Storyboard Cuts (Sprite sheet diff, kilobyte-level)
            storyboard_cuts = extract_storyboard_cuts(meta, effective_duration, temp_dir=temp_dir)

            # 3. Fast-Path Transcript (uploader json3/vtt, 0 MB media)
            sentences, words, noise_events = extract_fastpath_transcript(meta, preferred_language=preferred_language)
            has_captions = len(words) > 0

            # 4. DASH / Muxed stream format selection (portrait + landscape safe)
            video_dash = None
            audio_dash = None
            worst_audio = None
            muxed_fallback = None

            for f in formats:
                vcodec = f.get("vcodec")
                acodec = f.get("acodec") or "none"
                ext = f.get("ext") or ""
                eff_h = normalize_eff_height(f.get("width"), f.get("height")) or 0

                # Separate DASH video (prefer AVC1/H.264 up to 1080p)
                if vcodec and vcodec != "none" and acodec == "none":
                    if vcodec.startswith("avc1") and eff_h <= 1080:
                        best_h = normalize_eff_height(video_dash.get("width"), video_dash.get("height")) or 0 if video_dash else 0
                        if not video_dash or eff_h > best_h:
                            video_dash = f
                    elif not video_dash and eff_h <= 1080:
                        video_dash = f

                # Separate DASH audio (prefer M4A/AAC)
                if acodec != "none" and (not vcodec or vcodec == "none"):
                    abr = f.get("abr") or f.get("tbr") or 0
                    if ext == "m4a":
                        if not audio_dash or abr > (audio_dash.get("abr") or audio_dash.get("tbr") or 0):
                            audio_dash = f
                        if not worst_audio or (abr or 999) < (worst_audio.get("abr") or worst_audio.get("tbr") or 999):
                            worst_audio = f
                    elif not audio_dash:
                        audio_dash = f

                # Combined / progressive fallback (e.g. Instagram MP4 streams)
                if f.get("url") and ext in ("mp4", "webm") and (
                    (vcodec and vcodec != "none" and acodec != "none")
                    or (is_ig and vcodec is None)
                ):
                    if eff_h <= 1080 or eff_h == 0:
                        muxed_fallback = f

            if not video_dash and muxed_fallback:
                video_dash = muxed_fallback
            if not audio_dash and muxed_fallback:
                audio_dash = muxed_fallback

            dash_map = {
                "video": video_dash,
                "audio": audio_dash,
                "worst_audio": worst_audio or audio_dash,
                "http_headers": meta.get("http_headers") or (video_dash.get("http_headers") if video_dash else {}) or {},
            }

            return ProbeResult(
                url=canonical_url,
                title=title,
                channel=channel,
                duration=effective_duration,
                chapters=chapters,
                heatmap=heatmap,
                storyboard_cuts=storyboard_cuts,
                sentences=sentences,
                words=words,
                noise_events=noise_events,
                dash_formats=dash_map,
                has_captions=has_captions,
                raw_meta=meta
            ), None

    except Exception as e:
        return None, FriendlyError(
            code="probe-error",
            title="Probe Error",
            explanation=f"Error analyzing YouTube stream: {str(e)}",
            suggestedAction="Please verify the video URL and your internet connection."
        )
