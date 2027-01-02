import os
import shutil
import time
from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse
from app.config import settings
from services.queue_service import job_manager
from services.clip_queue_service import clip_job_manager

router = APIRouter(tags=["Health"])

START_TIME = time.time()
_HEALTH_META_CACHE: dict[str, object] = {}


def _dir_size_bytes(path: str) -> int:
    total = 0
    if not path or not os.path.exists(path):
        return 0
    try:
        for root, _, files in os.walk(path):
            for fname in files:
                try:
                    total += os.path.getsize(os.path.join(root, fname))
                except OSError:
                    pass
    except OSError:
        pass
    return total


@router.get("/healthz")
@router.get("/health")
@router.get("/api/health")
async def health_check():
    if "ytdlpVersion" not in _HEALTH_META_CACHE:
        import yt_dlp
        _HEALTH_META_CACHE["ytdlpVersion"] = yt_dlp.version.__version__
    if "ffmpegAvailable" not in _HEALTH_META_CACHE:
        _HEALTH_META_CACHE["ffmpegAvailable"] = shutil.which("ffmpeg") is not None
    active_jobs = sum(1 for j in job_manager.jobs.values() if j.state in ("queued", "downloading", "merging", "converting"))

    return {
        "status": "healthy",
        "uptimeSeconds": int(time.time() - START_TIME),
        "ytdlpVersion": _HEALTH_META_CACHE["ytdlpVersion"],
        "ffmpegAvailable": _HEALTH_META_CACHE["ffmpegAvailable"],
        "activeJobs": active_jobs,
        "totalStoredJobs": len(job_manager.jobs)
    }


@router.get("/metrics")
@router.get("/api/metrics")
async def metrics_endpoint(request: Request, format: str = Query("json")):
    """Privacy-safe operational telemetry (job counts, stage counts, and temp disk bytes; zero PII)."""
    dl_jobs = list(job_manager.jobs.values())
    clip_jobs = list(clip_job_manager.jobs.values())

    active_dl = sum(1 for j in dl_jobs if j.state in ("queued", "downloading", "merging", "converting"))
    ready_dl = sum(1 for j in dl_jobs if j.state == "ready")
    failed_dl = sum(1 for j in dl_jobs if j.state == "failed")
    cancelled_dl = sum(1 for j in dl_jobs if j.state == "cancelled")

    active_clip = sum(1 for j in clip_jobs if j.stage not in ("ready", "failed", "cancelled", "expired"))
    ready_clip = sum(1 for j in clip_jobs if j.stage == "ready")
    failed_clip = sum(1 for j in clip_jobs if j.stage == "failed")
    cancelled_clip = sum(1 for j in clip_jobs if j.stage == "cancelled")

    temp_bytes = _dir_size_bytes(settings.TEMP_STORAGE_DIR)
    uptime = int(time.time() - START_TIME)

    want_prom = format.lower() == "prometheus" or "text/plain" in request.headers.get("accept", "")
    if want_prom:
        lines = [
            "# HELP clipglass_uptime_seconds Server process uptime in seconds",
            "# TYPE clipglass_uptime_seconds counter",
            f"clipglass_uptime_seconds {uptime}",
            "# HELP clipglass_jobs_total Jobs by pipeline and state",
            "# TYPE clipglass_jobs_total gauge",
            f'clipglass_jobs_total{{pipeline="downloader",state="active"}} {active_dl}',
            f'clipglass_jobs_total{{pipeline="downloader",state="ready"}} {ready_dl}',
            f'clipglass_jobs_total{{pipeline="downloader",state="failed"}} {failed_dl}',
            f'clipglass_jobs_total{{pipeline="downloader",state="cancelled"}} {cancelled_dl}',
            f'clipglass_jobs_total{{pipeline="autoclip",state="active"}} {active_clip}',
            f'clipglass_jobs_total{{pipeline="autoclip",state="ready"}} {ready_clip}',
            f'clipglass_jobs_total{{pipeline="autoclip",state="failed"}} {failed_clip}',
            f'clipglass_jobs_total{{pipeline="autoclip",state="cancelled"}} {cancelled_clip}',
            "# HELP clipglass_temp_storage_bytes Total bytes currently used in ephemeral temp storage",
            "# TYPE clipglass_temp_storage_bytes gauge",
            f"clipglass_temp_storage_bytes {temp_bytes}",
        ]
        return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")

    return {
        "uptimeSeconds": uptime,
        "downloader": {
            "active": active_dl,
            "ready": ready_dl,
            "failed": failed_dl,
            "cancelled": cancelled_dl,
            "total": len(dl_jobs),
        },
        "autoClip": {
            "active": active_clip,
            "ready": ready_clip,
            "failed": failed_clip,
            "cancelled": cancelled_clip,
            "total": len(clip_jobs),
        },
        "tempStorageBytes": temp_bytes,
    }
