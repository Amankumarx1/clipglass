---
id: ssrf-no-redirect-allowlist
trigger: "when validating external YouTube or Vercel Blob media URLs before HTTP/yt-dlp fetch"
confidence: 0.95
domain: "security"
scope: project
project_name: "clipglass"
---
# Combine Allowlist, Public DNS Check, and `follow_redirects=False`

## Rule
Validate scheme/userinfo/port/hostname allowlist and public resolved IP (`is_private_or_restricted_ip`), AND disable redirects (`follow_redirects=False`) in HTTP clients (`httpx`). Sanitize HTTP 500 error details so internal paths or raw exceptions never return to clients.
