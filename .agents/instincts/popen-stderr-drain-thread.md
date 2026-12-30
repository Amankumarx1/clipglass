---
id: popen-stderr-drain-thread
trigger: "when wrapping subprocess.Popen for ffmpeg or external CLI tools with cancel support"
confidence: 0.95
domain: "concurrency"
scope: project
project_name: "clipglass"
---
# Drain Popen stderr Continuously on a Daemon Thread

## Rule
Never loop on `proc.poll()` before draining `proc.stderr` when `stderr=subprocess.PIPE` is set; use `stdin=subprocess.DEVNULL` and read `proc.stderr` continuously on a bounded daemon thread (`drainer.join(timeout=0.5)` on exit).

## Evidence
Observed Windows OS pipe buffer (~4-64 KB) deadlock causing `ffmpeg` and noisy `stderr` test children to block indefinitely until timeout inside `services/process_registry.py`.
