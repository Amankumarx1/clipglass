---
id: llm-peak-anchor-sampling
trigger: "when building transcript context windows for long videos (>180 lines) in llm_scorer"
confidence: 0.9
domain: "ai-pipeline"
scope: project
project_name: "clipglass"
---
# Union Peak Anchors With Uniform Index Spacing (Never Floor Stride)

## Rule
When downsampling >180 transcript lines, select top engagement-peak indices AND evenly spaced indices (`int(k * N / budget)`), instead of `N // target` floor division which equals `1` when `N < 2 * target` and truncates late highlights. Route short/simple prompts to the fast tier and clamp max prompt characters.
