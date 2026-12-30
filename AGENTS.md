# ClipGlass Engineering Guidelines (ECC + Antigravity)

> Repository guidelines & workflow harness configured cleanly with patterns from `affaan-m/ECC` (`v2.2.3`, MIT License).

## Stack & Layout
- **Backend**: Python (FastAPI, Pydantic v2, asyncio, `yt-dlp`, `ffmpeg`/`ffprobe`, `faster-whisper`, `edge-tts`, OpenCV YuNet, optional Redis + Sentry) under `apps/api/`.
- **Frontend**: Jinja2 templates + vanilla JS + Tailwind CSS + `.glass-rim` CSS tokens under `apps/api/templates/` and `apps/api/static/`.
- **Deploy Targets**: Single-process Uvicorn (`--workers 1`) or `USE_REDIS=true` with Vercel Fluid Compute (`Dockerfile.vercel`, `vercel.json`) and Docker (`docker/Dockerfile.api`, `docker-compose.yml`).

## Verification Commands
```powershell
cd apps\api
.\venv\Scripts\python.exe -m pytest tests -v --tb=short
npx --yes ecc-agentshield scan --path ..\.. --format json
```

## Non-Negotiable Rules
1. **License Compliance**: Zero AGPL code or dependencies (`ultralytics`/YOLO, `Clips Kitty` code/prompts); no CC BY-NC docs copied from `lemo-opuscar`. Document every dependency in `THIRD_PARTY.md`.
2. **SSRF & Sandbox Safety**: Accept only allowlisted YouTube hosts or HTTPS `*.blob.vercel-storage.com` URLs; resolve DNS against private/reserved IP ranges; use `follow_redirects=False`; call `ffmpeg`/`yt-dlp` exclusively with argument lists (`shell=False`), never interpolated shell strings; validate job file paths with `os.path.realpath` + `os.path.commonpath`.
3. **Subprocess Cancellation**: Run long FFmpeg jobs via `services.process_registry.run_cancellable_subprocess` so stderr is continuously drained and job cancellation halts child processes cleanly.
4. **Error & Privacy Discipline**: Never return raw `str(e)`, tracebacks, local paths, API keys, or persistent IP logs to clients on 500 errors. Keep temp artifacts inside the 15-minute `sweeper_service.py` lifecycle.
5. **Memory & Instincts**: Check `.agents/MEMORY.md` and `.agents/instincts/` before debugging recurring pipeline, FFmpeg, Playwright, or UI bugs; record newly solved pitfalls concisely.

## Workspace Skills & Rules
- Rules: `.agents/rules/common-security.md`, `.agents/rules/python-clipglass.md`
- Skills (loaded on demand from `.agents/skills/`): `security-review`, `fastapi-patterns`, `python-patterns`, `python-testing`, `e2e-testing`, `production-audit`, `cost-aware-llm-pipeline`, `continuous-learning-v2`
