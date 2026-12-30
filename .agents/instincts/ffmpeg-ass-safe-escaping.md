---
id: ffmpeg-ass-safe-escaping
trigger: "when writing ASS captions or FFmpeg filter strings from user input or subtitles"
confidence: 0.9
domain: "video-pipeline"
scope: project
project_name: "clipglass"
---
# Escape Curly Braces and Use Relative Paths for FFmpeg `.ass` Filter

## Rule
Strip `{\r\n}` from caption words and hook titles to prevent ASS override injection, pass relative `subs_<id>.ass` paths inside `cwd=job_dir` to avoid Windows `C:\` colon-filter escaping issues, and avoid nested `import concurrent.futures` inside functions already referencing module-level `concurrent`.
