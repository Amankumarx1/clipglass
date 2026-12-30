# ClipGlass Session Memory Ledger

Maintained using ECC `continuous-learning-v2` / memory patterns (`affaan-m/ECC`, MIT License). Capture hard-won architectural invariants and verified constraints across sessions without bloating active chat context.

## Verified Architecture & Deployment Invariants
- **Process Topology**: Default runtime runs single-worker Uvicorn (`--workers 1` in `start.py`, `docker/Dockerfile.api`, `docker-compose.yml`, `Dockerfile.vercel`). Multi-worker or serverless horizontal deployments must enable `USE_REDIS=true` with `REDIS_URL` and `RATE_LIMIT_SALT`.
- **Storage & Vercel Compatibility**: On Vercel (`VERCEL` env or read-only workspace root), `TEMP_STORAGE_DIR` automatically falls back to `<tmp>/clipglass_downloads`. Large (>4.5 MB) external uploads stream from verified HTTPS `*.blob.vercel-storage.com` URLs via `/api/v1/jobs/trim-blob` and `ClipJobCreateRequest.blobUrl` with `follow_redirects=False`.
- **Live Telemetry & Cancellation**: Background worker threads emit SSE updates via `loop.call_soon_threadsafe`. Long-running FFmpeg processes execute via `run_cancellable_subprocess` (continuous stderr thread drain + PID termination on cancel/timeout).
- **Audio Preview & Explainer Short**: Range requests (`206 Partial Content`) serve finished audio to `GlassAudioPreview`; `edge-tts` (`>=6.1.0`) + procedural frames generate 9:16 Explainer Shorts via `POST /api/v1/explainer/generate`.
- **Monitoring**: `GET /healthz` and `GET /metrics` (`?format=prometheus` supported) expose non-PII job counts and ephemeral temp byte usage; optional `SENTRY_DSN` initializes telemetry at app startup.

## Active License Guardrails
- Strictly permissive (`MIT`, `Apache-2.0`, `BSD`, `Unlicense`, `LGPL-3.0`/`MIT`) Python stack; **zero AGPL (`ultralytics` YOLO / `Clips Kitty` code/prompts)**.
- ECC skills/rules imported from `affaan-m/ECC` (`v2.2.3`) are **MIT-licensed** and used strictly as developer/agent workflow rules, CI checks (`ecc-agentshield`), and architectural patterns.
