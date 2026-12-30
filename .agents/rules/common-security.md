---
trigger: always_on
---
# Security & Compliance Rules (ECC + ClipGlass)

> Adapted cleanly from `affaan-m/ECC` `rules/common/security.md` (MIT License) for ClipGlass.

## Mandatory Pre-Commit Checks
- No hardcoded secrets, API keys, passwords, or `.env` values committed to git or templates.
- All untrusted inputs (URLs, filenames, job IDs, timestamps, hex colors, subtitle text) validated and sanitized at API boundaries before service execution.
- SSRF prevention: allowlist hosts (`youtube.com`, `youtu.be`, `*.blob.vercel-storage.com`), verify resolved DNS is public, allow only ports 80/443, and set `follow_redirects=False` on HTTP fetches.
- Command/Path safety: never pass `shell=True`; pass `ffmpeg`/`ffprobe` argument arrays; verify resolved output paths stay strictly within `TEMP_STORAGE_DIR` via `os.path.commonpath`.
- XSS & Header safety: escape untrusted media titles/descriptions/scripts with `escapeHtml()` or `textContent`; keep hardened CSP and security headers intact in `app/main.py`.
- Error hygiene: log error types internally and return clean, non-leaking error messages on unexpected HTTP 500 failures.
- Privacy: ephemeral 15-minute temp cleanup via `sweeper_service.py`; never persist user IP addresses to disk or metrics endpoints.
