import asyncio
import os
import shutil
import time
from datetime import datetime, timezone
from app.config import settings
from services.queue_service import job_manager
from services.clip_queue_service import clip_job_manager

def clean_stale_storage_on_startup():
    """Clear all stale ephemeral folders and files on startup so the disk can never bloat."""
    if os.path.exists(settings.TEMP_STORAGE_DIR):
        for item in os.listdir(settings.TEMP_STORAGE_DIR):
            if item == ".gitkeep":
                continue
            item_path = os.path.join(settings.TEMP_STORAGE_DIR, item)
            try:
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path, ignore_errors=True)
                else:
                    os.remove(item_path)
            except Exception:
                pass

_LAST_SWEEP_TS = 0.0
_SWEEP_MIN_INTERVAL_SECONDS = 30.0


def sweep_expired_jobs(force: bool = False):
    """Run ephemeral job, folder, rate-limit, and metadata-cache cleanup lazily on demand."""
    global _LAST_SWEEP_TS
    now_mono = time.monotonic()
    if not force and (now_mono - _LAST_SWEEP_TS) < _SWEEP_MIN_INTERVAL_SECONDS:
        return
    _LAST_SWEEP_TS = now_mono

    now = datetime.now(timezone.utc)

    # 1. Sweep standard download/processing jobs
    expired_ids = []
    for jid, job in list(job_manager.jobs.items()):
        if job.expires_at and now > job.expires_at:
            expired_ids.append(jid)
        elif job.state in ("failed", "cancelled") and (now - job.created_at).total_seconds() > 300:
            expired_ids.append(jid)

    for jid in expired_ids:
        job_manager.expired_jobs.add(jid)
        job = job_manager.jobs.pop(jid, None)
        if job:
            job_manager._cleanup_job_files(job)

    # 2. Sweep auto-clip jobs
    expired_clip_ids = []
    for jid, job in list(clip_job_manager.jobs.items()):
        if job.expires_at and now > job.expires_at:
            expired_clip_ids.append(jid)
        elif job.stage in ("failed", "cancelled") and (now - job.created_at).total_seconds() > 300:
            expired_clip_ids.append(jid)

    for jid in expired_clip_ids:
        clip_job_manager.expired_jobs.add(jid)
        job = clip_job_manager.jobs.pop(jid, None)
        if job:
            clip_job_manager._cleanup_job_files(job)

    # 3. Sweep any orphaned folders exceeding TTL
    if os.path.exists(settings.TEMP_STORAGE_DIR):
        now_wall = time.time()
        for folder in os.listdir(settings.TEMP_STORAGE_DIR):
            folder_path = os.path.join(settings.TEMP_STORAGE_DIR, folder)
            if os.path.isdir(folder_path):
                try:
                    mtime = os.path.getmtime(folder_path)
                    if now_wall - mtime > settings.FILE_TTL_SECONDS:
                        shutil.rmtree(folder_path, ignore_errors=True)
                except OSError:
                    pass

    # 4. Prune expired rate-limit entries and bounded metadata cache
    try:
        from routers import inspect as inspect_router, jobs as jobs_router, clip as clip_router
        now_ts = time.time()
        for bucket_map, window in (
            (getattr(inspect_router, "ip_inspect_timestamps", None), 60.0),
            (getattr(jobs_router, "ip_job_timestamps", None), 600.0),
            (getattr(clip_router, "ip_clip_timestamps", None), 600.0),
        ):
            if isinstance(bucket_map, dict):
                for ip_key in list(bucket_map.keys()):
                    fresh = [t for t in bucket_map[ip_key] if t > now_ts - window]
                    if fresh:
                        bucket_map[ip_key] = fresh
                    else:
                        bucket_map.pop(ip_key, None)
        meta_cache = getattr(inspect_router, "METADATA_CACHE", None)
        if isinstance(meta_cache, dict):
            for k in list(meta_cache.keys()):
                ts, _ = meta_cache[k]
                if now_ts - ts > 600.0:
                    meta_cache.pop(k, None)
    except Exception:
        pass


async def run_cleanup_sweeper():
    while True:
        try:
            await asyncio.sleep(60)
            sweep_expired_jobs(force=True)
        except asyncio.CancelledError:
            break
        except Exception:
            pass
