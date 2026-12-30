---
trigger: glob
globs:
  - "**/*.py"
---
# Python & FastAPI Rules (ECC + ClipGlass)

> Adapted cleanly from `affaan-m/ECC` `rules/python/` (`coding-style.md`, `fastapi.md`, `patterns.md`, `security.md`, `testing.md` — MIT License).

## Structure & Async Discipline
- Keep FastAPI routers (`apps/api/routers/`) thin: validate Pydantic v2 request schemas and rate limits, then delegate business/FFmpeg/yt-dlp work to `apps/api/services/` or `apps/api/engine/`.
- Never block the ASGI event loop with sync `ffmpeg`, `ffprobe`, OpenCV, or `yt_dlp` calls — use `asyncio.to_thread()` or managed worker threads with `loop.call_soon_threadsafe(...)` for SSE emission.
- Prefer immutable/frozen DTOs or strict Pydantic v2 models (`Field(...)`, `Literal[...]`) at module boundaries.
- Release IP concurrency slots in `finally` blocks across all exit paths (`ready`, `failed`, `cancelled`, ingestion error).

## LLM Cost & Resilience Discipline
- Route scoring prompts through `select_llm_tier()` and clamp prompt length to `LLM_MAX_PROMPT_CHARS` before hitting remote APIs (`apps/api/engine/scoring/llm_scorer.py`).
- Preserve deterministic heuristic fallback when remote LLM calls are unconfigured, rate-limited (`429`), or invalid JSON.

## Testing Standards
- Run `.\venv\Scripts\python.exe -m pytest tests -v --tb=short` from `apps/api` before concluding any code change.
- Keep unit, security, pipeline, and Playwright E2E checks green without skipping or weakening security assertions.
