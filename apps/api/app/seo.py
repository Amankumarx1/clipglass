"""Centralized SEO metadata, canonical URL resolution, sitemap, robots.txt, and JSON-LD helpers."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from xml.sax.saxutils import escape as xml_escape

from fastapi import Request

from app.config import settings

SITE_NAME = "ClipGlass"
DEFAULT_OG_IMAGE_PATH = "/static/img/og-image.png"
OG_IMAGE_WIDTH = 1200
OG_IMAGE_HEIGHT = 630
OG_IMAGE_ALT = "ClipGlass — 4K Video Downloader, 79-Module Audio Studio, Lossless Video Trimmer & AI Auto Clip"
SITEMAP_LASTMOD = datetime.now(timezone.utc).strftime("%Y-%m-%d")

# Ordered list of indexable canonical routes for /sitemap.xml
SITEMAP_PAGES: list[tuple[str, str, str]] = [
    ("/", "weekly", "1.0"),
    ("/downloader", "weekly", "0.9"),
    ("/audio-studio", "weekly", "0.9"),
    ("/video-trimmer", "weekly", "0.9"),
    ("/auto-clip", "weekly", "0.9"),
    ("/how-it-works", "monthly", "0.8"),
    ("/faq", "monthly", "0.8"),
    ("/privacy", "yearly", "0.4"),
    ("/terms", "yearly", "0.4"),
    ("/copyright", "yearly", "0.4"),
]

# Metadata registry keyed by active_page
PAGE_SEO: dict[str, dict[str, Any]] = {
    "home": {
        "title": "ClipGlass — Video Downloader, Audio Studio & Auto Clip",
        "description": (
            "Download YouTube and Instagram videos up to 4K, trim losslessly, master audio with 79 DSP "
            "modules, and export 9:16 shorts. No install, no account."
        ),
        "keywords": (
            "paste a link. pick a quality. done. clipglass, youtube downloader 4k, instagram reel downloader, "
            "audio studio mastering, lossless video trimmer, ai auto clip shorts generator"
        ),
        "canonical_path": "/",
        "robots": "index, follow, max-image-preview:large, max-snippet:-1",
        "og_type": "website",
        "breadcrumb": "Home",
    },
    "downloader": {
        "title": "4K YouTube & Instagram Reel Downloader — ClipGlass",
        "description": (
            "Save YouTube videos, Shorts, and Instagram Reels up to 4K, extract lossless original "
            "AAC/Opus audio, and download subtitles in seconds. No sign-up."
        ),
        "keywords": (
            "youtube video downloader, 4k youtube downloader, instagram reel downloader, "
            "extract original audio, subtitle downloader, clipglass downloader"
        ),
        "canonical_path": "/downloader",
        "robots": "index, follow, max-image-preview:large, max-snippet:-1",
        "og_type": "website",
        "breadcrumb": "Media Downloader",
    },
    "studio": {
        "title": "79-Module Audio Studio & Mastering Workspace — ClipGlass",
        "description": (
            "Master songs and voiceovers online with 79 DSP modules: reverb, 8D spatial, deep bass, EQ, "
            "and True-Peak limiting. Auto presets or custom rack."
        ),
        "keywords": (
            "online audio studio, audio mastering tool, 8d audio converter, reverb generator, "
            "bass booster online, modular audio effects, clipglass audio studio"
        ),
        "canonical_path": "/audio-studio",
        "robots": "index, follow, max-image-preview:large, max-snippet:-1",
        "og_type": "website",
        "breadcrumb": "Audio Studio",
    },
    "video_trimmer": {
        "title": "Lossless Video Trimmer & Stream-Copy Cutter — ClipGlass",
        "description": (
            "Cut MP4, WebM, MOV, YouTube, and Reel clips on a visual timeline with lossless stream copy "
            "(-c copy) or frame-accurate encoding. No watermarks."
        ),
        "keywords": (
            "lossless video trimmer, online video cutter, stream copy video trimmer, "
            "trim youtube clip, frame accurate video editor, clipglass trimmer"
        ),
        "canonical_path": "/video-trimmer",
        "robots": "index, follow, max-image-preview:large, max-snippet:-1",
        "og_type": "website",
        "breadcrumb": "Video Trimmer",
    },
    "auto_clip": {
        "title": "AI Auto Clip & Viral 9:16 Shorts Studio — ClipGlass",
        "description": (
            "Turn long videos, podcasts, and streams into 9:16 vertical shorts automatically with hook "
            "scoring, AI face tracking, and animated captions."
        ),
        "keywords": (
            "ai clip generator, youtube to shorts converter, auto clip studio, "
            "9:16 vertical reframing, animated captions, viral shorts maker, clipglass"
        ),
        "canonical_path": "/auto-clip",
        "robots": "index, follow, max-image-preview:large, max-snippet:-1",
        "og_type": "website",
        "breadcrumb": "Auto Clip Studio",
    },
    "how_it_works": {
        "title": "How ClipGlass Works — 3-Step Media Workflow",
        "description": (
            "Learn how ClipGlass imports media, runs 4K downloading, 79-module mastering, lossless trimming, "
            "or AI auto-clipping, and exports in 3 steps."
        ),
        "keywords": (
            "how clipglass works, media processing pipeline, lossless stream copy workflow, "
            "auto clip workflow, ephemeral file deletion"
        ),
        "canonical_path": "/how-it-works",
        "robots": "index, follow, max-image-preview:large, max-snippet:-1",
        "og_type": "article",
        "breadcrumb": "How It Works",
    },
    "faq": {
        "title": "Help & FAQ — Formats, Shortcuts & Mastering | ClipGlass",
        "description": (
            "ClipGlass FAQ: Original audio vs MP3 320, Auto vs Custom Audio Studio, 15-minute file "
            "deletion, lossless trimming, Auto Clip, and shortcuts."
        ),
        "keywords": (
            "clipglass faq, keyboard shortcuts, original audio vs mp3 320, lossless video trimming faq, "
            "auto clip algorithm, ephemeral storage privacy"
        ),
        "canonical_path": "/faq",
        "robots": "index, follow, max-image-preview:large, max-snippet:-1",
        "og_type": "website",
        "breadcrumb": "FAQ",
    },
    "terms": {
        "title": "Terms of Service — ClipGlass",
        "description": (
            "Read the ClipGlass Terms of Service covering acceptable use, user responsibilities, "
            "ephemeral media processing, and limitation of liability."
        ),
        "keywords": "clipglass terms of service, acceptable use policy, legal terms",
        "canonical_path": "/terms",
        "robots": "index, follow",
        "og_type": "website",
        "breadcrumb": "Terms of Service",
    },
    "privacy": {
        "title": "Privacy Policy & 15-Minute Zero-Retention — ClipGlass",
        "description": (
            "ClipGlass uses zero-account ephemeral processing. Learn how all temporary media files are "
            "automatically purged after 15 minutes with no tracking."
        ),
        "keywords": "clipglass privacy policy, zero retention media tool, 15 minute ephemeral storage",
        "canonical_path": "/privacy",
        "robots": "index, follow",
        "og_type": "website",
        "breadcrumb": "Privacy Policy",
    },
    "copyright": {
        "title": "Copyright & DMCA Compliance — ClipGlass",
        "description": (
            "ClipGlass Copyright & DMCA compliance guidelines, takedown notice steps under "
            "17 U.S.C. § 512(c), fair use, and repeat infringer policy."
        ),
        "keywords": "clipglass copyright policy, dmca compliance, dmca takedown notice, fair use",
        "canonical_path": "/copyright",
        "robots": "index, follow",
        "og_type": "website",
        "breadcrumb": "Copyright & DMCA",
    },
    # Utility / ephemeral / internal routes (excluded from search index & sitemap)
    "auto_clip_editor": {
        "title": "Auto Clip Editor — ClipGlass",
        "description": "Edit captions, styling, and effects for your generated vertical clip in ClipGlass.",
        "keywords": "clipglass auto clip editor",
        "canonical_path": "/auto-clip/editor",
        "robots": "noindex, nofollow",
        "og_type": "website",
    },
    "jobs": {
        "title": "Queue & Job Manager — ClipGlass",
        "description": "Track active and completed ephemeral ClipGlass download and rendering jobs.",
        "keywords": "clipglass job queue",
        "canonical_path": "/jobs",
        "robots": "noindex, follow",
        "og_type": "website",
    },
    "job_details": {
        "title": "Job Details — ClipGlass",
        "description": "Live processing pipeline status for your temporary ClipGlass job.",
        "keywords": "clipglass job details",
        "canonical_path": "/jobs",
        "robots": "noindex, nofollow",
        "og_type": "website",
    },
    "recent": {
        "title": "Recent Session Downloads — ClipGlass",
        "description": "View your recent 15-minute ephemeral ClipGlass session history.",
        "keywords": "clipglass recent downloads",
        "canonical_path": "/recent",
        "robots": "noindex, follow",
        "og_type": "website",
    },
    "settings": {
        "title": "Settings & Preferences — ClipGlass",
        "description": "Customize ClipGlass theme, accent color, sound feedback, and default export preferences.",
        "keywords": "clipglass settings, theme preferences",
        "canonical_path": "/settings",
        "robots": "noindex, follow",
        "og_type": "website",
    },
    "design": {
        "title": "Design Showcase — ClipGlass Liquid Glass 2.0",
        "description": "Interactive showcase of ClipGlass Liquid Glass 2.0 UI components and tokens.",
        "keywords": "clipglass design system, liquid glass ui",
        "canonical_path": "/design",
        "robots": "noindex, follow",
        "og_type": "website",
    },
    "404": {
        "title": "404 — Page Not Found · ClipGlass",
        "description": "This page does not exist or has expired from ClipGlass ephemeral storage.",
        "keywords": "clipglass 404",
        "canonical_path": "/",
        "robots": "noindex, nofollow",
        "og_type": "website",
    },
}

_FAQ_ENTRIES: list[tuple[str, str]] = [
    (
        'Why does ClipGlass recommend "Original" for audio instead of converting to MP3 320?',
        "YouTube and Instagram Reels stream native audio in AAC (128 kbps) or Opus (160 kbps). "
        "Converting these to MP3 320 kbps creates a larger file without adding acoustic fidelity. "
        'Selecting "Original" preserves the bitstream bit-for-bit without lossy recompression.',
    ),
    (
        "How does the 79-Module Audio Studio work in Auto vs Custom Mode?",
        "In Auto Mode, you pick whichever creative and mastering effects you want (e.g. 8D Audio, "
        "Deep Bass, Shimmer Reverb), and ClipGlass automatically calculates harmonious parameters, "
        "gain staging, and True-Peak safety limiting. In Custom Mode, you have a modular rack with "
        "sliders and knobs to adjust every single parameter manually.",
    ),
    (
        "How long are my processed files stored on the server?",
        "All extracted videos, mastered audios, and trimmed shorts are strictly ephemeral. Files are "
        "automatically unlinked and permanently purged from server memory/disk after exactly 15 minutes.",
    ),
    (
        'What makes the Video Trimmer "lossless"?',
        "ClipGlass uses stream-copying (-c copy) with keyframe-accurate cuts when possible. This means "
        "the video stream is not re-encoded, avoiding generational quality loss and completing exports "
        "in under 1 second.",
    ),
    (
        "How does the Auto Clip viral shorts algorithm work?",
        "Auto Clip analyzes multimodal signals: energy volume peaks, pitch shifts, speech transcript "
        "sentiment, and speaker activity. It scores segments from 0-100 on Hook, Flow, Engagement, "
        "and Trend, selects optimal 15-60 second moments, and formats them in 9:16 vertical cards "
        "with karaoke-style captions.",
    ),
]


def _normalize_origin(raw: str) -> str:
    val = (raw or "").strip().rstrip("/")
    if not val:
        return ""
    if not val.startswith(("http://", "https://")):
        val = f"https://{val}"
    parsed = urlparse(val)
    if not parsed.netloc or parsed.scheme not in ("http", "https"):
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def resolve_site_origin(request: Request | None = None) -> str:
    """Resolve the canonical production origin without trailing slash."""
    configured = _normalize_origin(getattr(settings, "PUBLIC_SITE_URL", ""))
    if configured:
        return configured

    for env_key in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_URL"):
        origin = _normalize_origin(os.environ.get(env_key, ""))
        if origin:
            return origin

    if request is not None:
        fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
        if fwd_host:
            scheme = fwd_proto if fwd_proto in ("http", "https") else request.url.scheme
            origin = _normalize_origin(f"{scheme}://{fwd_host}")
            if origin:
                return origin
        return _normalize_origin(str(request.base_url))

    return "https://clipglass.vercel.app"


def _safe_json_ld(payload: dict[str, Any]) -> str:
    """Serialize JSON-LD safely for embedding inside HTML <script> tags."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _breadcrumb_schema(origin: str, name: str, path: str) -> dict[str, Any]:
    items = [
        {"@type": "ListItem", "position": 1, "name": "Home", "item": f"{origin}/"},
    ]
    if path != "/":
        items.append({"@type": "ListItem", "position": 2, "name": name, "item": f"{origin}{path}"})
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": items,
    }


def _build_json_ld(active_page: str, origin: str, canonical_url: str, meta: dict[str, Any]) -> list[str]:
    og_image_url = f"{origin}{DEFAULT_OG_IMAGE_PATH}"
    schemas: list[dict[str, Any]] = []

    if active_page == "home":
        schemas.append({
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": SITE_NAME,
            "url": f"{origin}/",
            "description": meta["description"],
        })
        schemas.append({
            "@context": "https://schema.org",
            "@type": "SoftwareApplication",
            "name": SITE_NAME,
            "url": f"{origin}/",
            "applicationCategory": "MultimediaApplication",
            "operatingSystem": "Any (Web Browser)",
            "browserRequirements": "Requires JavaScript. Modern HTML5 browser.",
            "image": og_image_url,
            "description": meta["description"],
            "offers": {
                "@type": "Offer",
                "price": "0",
                "priceCurrency": "USD",
            },
            "featureList": [
                "4K YouTube & Instagram Reel Downloader",
                "Original AAC/Opus Lossless Audio Extraction",
                "79-Module Audio Studio & Mastering Rack",
                "Lossless Stream-Copy Video Trimmer",
                "AI Auto Clip & 9:16 Vertical Shorts Studio",
                "15-Minute Zero-Retention Ephemeral Processing",
            ],
        })
    elif active_page in ("downloader", "studio", "video_trimmer", "auto_clip"):
        schemas.append({
            "@context": "https://schema.org",
            "@type": "WebApplication",
            "name": f"{SITE_NAME} {meta.get('breadcrumb', '')}".strip(),
            "url": canonical_url,
            "applicationCategory": "MultimediaApplication",
            "operatingSystem": "Any (Web Browser)",
            "image": og_image_url,
            "description": meta["description"],
            "isAccessibleForFree": True,
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        })
        schemas.append(_breadcrumb_schema(origin, meta.get("breadcrumb", SITE_NAME), meta["canonical_path"]))
    elif active_page == "faq":
        schemas.append({
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": q,
                    "acceptedAnswer": {"@type": "Answer", "text": a},
                }
                for q, a in _FAQ_ENTRIES
            ],
        })
        schemas.append(_breadcrumb_schema(origin, meta.get("breadcrumb", "FAQ"), meta["canonical_path"]))
    elif active_page == "how_it_works":
        schemas.append({
            "@context": "https://schema.org",
            "@type": "HowTo",
            "name": "How to Process Media with ClipGlass",
            "description": meta["description"],
            "step": [
                {
                    "@type": "HowToStep",
                    "position": 1,
                    "name": "Import Media",
                    "text": (
                        "Paste a video, Short, or Reel URL from YouTube or Instagram, or upload any "
                        "local MP4, WebM, MP3, or WAV directly from your device."
                    ),
                },
                {
                    "@type": "HowToStep",
                    "position": 2,
                    "name": "Customize & Enhance",
                    "text": (
                        "Select from 79 audio studio effects, trim exact video timestamps, choose "
                        "4K/1080p formats, or generate auto 9:16 vertical shorts."
                    ),
                },
                {
                    "@type": "HowToStep",
                    "position": 3,
                    "name": "Instant Export",
                    "text": (
                        "Download high-bitrate output files in seconds. All temporary files are "
                        "automatically purged after 15 minutes."
                    ),
                },
            ],
        })
        schemas.append(_breadcrumb_schema(origin, meta.get("breadcrumb", "How It Works"), meta["canonical_path"]))
    elif active_page in ("terms", "privacy", "copyright"):
        schemas.append({
            "@context": "https://schema.org",
            "@type": "WebPage",
            "name": meta["title"],
            "url": canonical_url,
            "description": meta["description"],
        })
        schemas.append(_breadcrumb_schema(origin, meta.get("breadcrumb", SITE_NAME), meta["canonical_path"]))

    return [_safe_json_ld(s) for s in schemas]


def build_page_seo(active_page: str, request: Request | None = None) -> dict[str, Any]:
    """Build complete SEO template context for any page."""
    meta = PAGE_SEO.get(active_page, PAGE_SEO["home"])
    origin = resolve_site_origin(request)
    canonical_path = meta["canonical_path"]
    canonical_url = f"{origin}{canonical_path}"
    og_image_url = f"{origin}{DEFAULT_OG_IMAGE_PATH}"
    robots = meta["robots"]
    include_json_ld = not robots.startswith("noindex")

    return {
        "site_name": SITE_NAME,
        "title": meta["title"],
        "description": meta["description"],
        "keywords": meta["keywords"],
        "robots": robots,
        "canonical_url": canonical_url,
        "og_type": meta["og_type"],
        "og_image_url": og_image_url,
        "og_image_width": OG_IMAGE_WIDTH,
        "og_image_height": OG_IMAGE_HEIGHT,
        "og_image_alt": OG_IMAGE_ALT,
        "json_ld_scripts": _build_json_ld(active_page, origin, canonical_url, meta) if include_json_ld else [],
    }


def build_sitemap_xml(request: Request | None = None) -> str:
    """Generate XML sitemap containing only indexable canonical URLs."""
    origin = resolve_site_origin(request)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for path, changefreq, priority in SITEMAP_PAGES:
        loc = xml_escape(f"{origin}{path}")
        lines.extend([
            "  <url>",
            f"    <loc>{loc}</loc>",
            f"    <lastmod>{SITEMAP_LASTMOD}</lastmod>",
            f"    <changefreq>{changefreq}</changefreq>",
            f"    <priority>{priority}</priority>",
            "  </url>",
        ])
    lines.append("</urlset>")
    lines.append("")
    return "\n".join(lines)


def build_robots_txt(request: Request | None = None) -> str:
    """Generate robots.txt allowing public pages/assets and pointing to sitemap.xml."""
    origin = resolve_site_origin(request)
    return "\n".join([
        "User-agent: *",
        "Allow: /",
        "Disallow: /api/",
        "Disallow: /jobs/",
        "Disallow: /auto-clip/edit/",
        "Disallow: /health",
        "Disallow: /healthz",
        "Disallow: /metrics",
        "",
        f"Sitemap: {origin}/sitemap.xml",
        "",
    ])
