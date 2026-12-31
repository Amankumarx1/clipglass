import os
import json
import logging
import uuid
import httpx
from typing import List, Dict, Any, Optional
from app.config import settings
from schemas.clip import TranscriptSentence, TranscriptWord
from engine.signals.timeline_aligner import TimelineSignals
from .schema import ScoredMoment
from .heuristic_scorer import score_heuristic_moments
from .boundary_snapper import snap_to_sentence_boundaries, enforce_anti_overlap

logger = logging.getLogger(__name__)

LLM_SYSTEM_PROMPT = """You are a senior short-form video editor specializing in YouTube Shorts, TikTok, and Instagram Reels.
Your task is to analyze the timestamped transcript and multimodal engagement signals to find the absolute strongest, high-retention clips.
Criteria:
1. Hook (first 3-4s must grip attention immediately with curiosity or surprise).
2. Standalone Cohesion (the clip must make complete sense without requiring the full video).
3. Pacing & Energy (select moments with continuous speech cadence and audience peaks).
Respond ONLY with a valid JSON array of clip objects adhering strictly to the schema."""


def select_llm_tier(prompt_chars: int, clip_count: int) -> str:
    """Cost-aware model tier routing: use fast model on short/simple prompts, flagship only on dense transcripts."""
    threshold = int(getattr(settings, "LLM_COMPLEXITY_CHAR_THRESHOLD", 9000) or 9000)
    if prompt_chars <= threshold and clip_count <= 4:
        return "fast"
    return "flagship"


def estimate_llm_cost_usd(tier: str, input_chars: int, output_chars: int) -> float:
    """Rough token-budget telemetry (~4 chars/token) for cost monitoring without network overhead."""
    in_tok = max(1, input_chars // 4)
    out_tok = max(1, output_chars // 4)
    if tier == "fast":
        return round((in_tok * 0.8 + out_tok * 4.0) / 1_000_000, 6)
    return round((in_tok * 3.0 + out_tok * 15.0) / 1_000_000, 6)

async def score_with_llm(
    signals: TimelineSignals,
    sentences: List[TranscriptSentence],
    words: List[TranscriptWord],
    target_duration_min: int = 20,
    target_duration_max: int = 60,
    clip_count: int = 5,
    video_duration: int = 3600
) -> List[ScoredMoment]:
    """
    Multimodal LLM scoring engine with automatic fallback to deterministic heuristic fusion.
    Supports Anthropic API, OpenRouter, Hugging Face Inference API / Router, or local Ollama.
    """
    anthropic_key = os.getenv("ANTHROPIC_API_KEY") or getattr(settings, "ANTHROPIC_API_KEY", "")
    openrouter_key = os.getenv("OPENROUTER_API_KEY") or getattr(settings, "OPENROUTER_API_KEY", "")
    hf_key = os.getenv("HUGGINGFACE_API_KEY") or os.getenv("HF_TOKEN") or getattr(settings, "HUGGINGFACE_API_KEY", "")
    hf_model = os.getenv("HUGGINGFACE_MODEL") or getattr(settings, "HUGGINGFACE_MODEL", "meta-llama/Llama-3.2-3B-Instruct")
    hf_base_url = os.getenv("HUGGINGFACE_BASE_URL") or getattr(settings, "HUGGINGFACE_BASE_URL", "https://router.huggingface.co/v1")
    ollama_host = os.getenv("OLLAMA_HOST") or getattr(settings, "OLLAMA_BASE_URL", "")

    # If no LLM key is configured, immediately run deterministic heuristic scorer
    if not anthropic_key and not openrouter_key and not hf_key and not ollama_host:
        return score_heuristic_moments(
            signals, sentences, words,
            target_duration_min, target_duration_max, clip_count, video_duration
        )

    # Build signal-prioritized evenly distributed transcript windows so long 30-240m videos aren't truncated at sentence 150
    scored_blocks = []
    for s in sentences:
        sec = int(s.start)
        hm = signals.heatmap[sec] if sec < len(signals.heatmap) else 0.0
        burst = signals.burst[sec] if sec < len(signals.burst) else 0.0
        loud = signals.loudness[sec] if sec < len(signals.loudness) else 0.0
        note = []
        if hm > 0.5:
            note.append(f"Heatmap Peak {int(hm * 100)}%")
        if burst > 0.3:
            note.append("Energy Burst")
        note_str = f" [{', '.join(note)}]" if note else ""
        line = f"[{s.start:.1f}s - {s.end:.1f}s]{note_str} {s.text}"
        scored_blocks.append((hm * 2.0 + burst * 1.5 + loud * 0.5, s.start, line))

    if len(scored_blocks) <= 180:
        selected_lines = [b[2] for b in scored_blocks]
    else:
        # Guarantee top peak anchors anywhere in the timeline + evenly spaced context up to 180 lines
        indexed = list(enumerate(scored_blocks))
        top_anchors = sorted(indexed, key=lambda item: item[1][0], reverse=True)[:45]
        chosen_indices = {idx for idx, _ in top_anchors}
        remaining_budget = max(1, 180 - len(chosen_indices))
        n_total = len(scored_blocks)
        for k in range(remaining_budget):
            even_idx = min(n_total - 1, int(k * n_total / remaining_budget))
            chosen_indices.add(even_idx)
        selected_lines = [scored_blocks[idx][2] for idx in sorted(chosen_indices)[:180]]

    schema_block = f"""Output JSON schema:
[
  {{
    "start": 15.0,
    "end": 45.0,
    "score": 92,
    "hook_score": 95,
    "engagement_score": 90,
    "value_score": 88,
    "shareability_score": 93,
    "hook_title": "THE SHOCKING TRUTH",
    "title": "Why Everyone Got This Wrong",
    "hashtags": ["#viral", "#shorts"],
    "reason": "Explosive curiosity hook with punchy payoff.",
    "evidence": ["Heatmap Peak 85%", "Sentence Snapped"]
  }}
]"""

    header_block = (
        f"Video Duration: {video_duration}s\n"
        f"Target Clip Duration: {target_duration_min} to {target_duration_max} seconds.\n"
        f"Find top {clip_count} viral moments.\n\n"
        "Transcript with Aligned Engagement Signals:\n"
    )
    max_prompt_chars = int(getattr(settings, "LLM_MAX_PROMPT_CHARS", 24000) or 24000)
    transcript_budget = max(1200, max_prompt_chars - len(header_block) - len(schema_block) - 16)
    transcript_text = "\n".join(selected_lines)
    if len(transcript_text) > transcript_budget:
        transcript_text = transcript_text[:transcript_budget].rsplit("\n", 1)[0]

    user_prompt = f"{header_block}{transcript_text}\n\n{schema_block}"
    tier = select_llm_tier(len(user_prompt), clip_count)
    max_tokens = int(getattr(settings, "LLM_MAX_OUTPUT_TOKENS", 1200) or 1200)

    providers: List[str] = []
    if anthropic_key:
        providers.append("anthropic")
    if openrouter_key:
        providers.append("openrouter")
    if hf_key:
        providers.append("huggingface")
    if ollama_host:
        providers.append("ollama")

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for provider in providers:
                raw_reply = None
                model_used = ""
                try:
                    if provider == "anthropic":
                        model_used = (
                            os.getenv("ANTHROPIC_FAST_MODEL") or getattr(settings, "ANTHROPIC_FAST_MODEL", "claude-3-5-haiku-20241022")
                            if tier == "fast"
                            else os.getenv("ANTHROPIC_MODEL") or getattr(settings, "ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
                        )
                        resp = await client.post(
                            "https://api.anthropic.com/v1/messages",
                            headers={
                                "x-api-key": anthropic_key,
                                "anthropic-version": "2023-06-01",
                                "content-type": "application/json"
                            },
                            json={
                                "model": model_used,
                                "max_tokens": max_tokens,
                                "system": LLM_SYSTEM_PROMPT,
                                "messages": [{"role": "user", "content": user_prompt}]
                            }
                        )
                        if resp.status_code == 200:
                            raw_reply = resp.json()["content"][0]["text"]
                    elif provider == "openrouter":
                        model_used = (
                            os.getenv("OPENROUTER_FAST_MODEL") or getattr(settings, "OPENROUTER_FAST_MODEL", "anthropic/claude-3.5-haiku")
                            if tier == "fast"
                            else os.getenv("OPENROUTER_MODEL") or getattr(settings, "OPENROUTER_MODEL", "anthropic/claude-3.5-sonnet")
                        )
                        resp = await client.post(
                            "https://openrouter.ai/api/v1/chat/completions",
                            headers={
                                "Authorization": f"Bearer {openrouter_key}",
                                "content-type": "application/json"
                            },
                            json={
                                "model": model_used,
                                "max_tokens": max_tokens,
                                "messages": [
                                    {"role": "system", "content": LLM_SYSTEM_PROMPT},
                                    {"role": "user", "content": user_prompt}
                                ]
                            }
                        )
                        if resp.status_code == 200:
                            raw_reply = resp.json()["choices"][0]["message"]["content"]
                    elif provider == "huggingface":
                        model_used = hf_model
                        resp = await client.post(
                            f"{hf_base_url.rstrip('/')}/chat/completions",
                            headers={
                                "Authorization": f"Bearer {hf_key}",
                                "Content-Type": "application/json"
                            },
                            json={
                                "model": model_used,
                                "messages": [
                                    {"role": "system", "content": LLM_SYSTEM_PROMPT},
                                    {"role": "user", "content": user_prompt}
                                ],
                                "max_tokens": max_tokens
                            }
                        )
                        if resp.status_code == 200:
                            raw_reply = resp.json()["choices"][0]["message"]["content"]
                    elif provider == "ollama":
                        model_used = os.getenv("OLLAMA_MODEL") or getattr(settings, "OLLAMA_MODEL", "llama3.2")
                        resp = await client.post(
                            f"{ollama_host.rstrip('/')}/api/generate",
                            json={
                                "model": model_used,
                                "prompt": f"{LLM_SYSTEM_PROMPT}\n\n{user_prompt}",
                                "stream": False,
                                "format": "json"
                            }
                        )
                        if resp.status_code == 200:
                            raw_reply = resp.json().get("response")
                except Exception as exc:
                    logger.warning("llm_scorer provider=%s failed type=%s", provider, type(exc).__name__)
                    continue

                if not raw_reply:
                    continue

                est_cost = estimate_llm_cost_usd(tier, len(user_prompt), len(raw_reply))
                logger.info("llm_scorer provider=%s tier=%s model=%s est_cost_usd=%.6f", provider, tier, model_used, est_cost)

                clean_json_str = raw_reply.strip()
                if "```json" in clean_json_str:
                    clean_json_str = clean_json_str.split("```json")[1].split("```")[0].strip()
                elif "```" in clean_json_str:
                    clean_json_str = clean_json_str.split("```")[1].split("```")[0].strip()

                parsed = json.loads(clean_json_str)
                if isinstance(parsed, list):
                    candidates = []
                    for item in parsed:
                        r_start = float(item.get("start", 0))
                        r_end = float(item.get("end", r_start + target_duration_min))

                        # Snap boundaries
                        eff_min = min(float(target_duration_min), max(3.0, float(video_duration))) if video_duration else float(target_duration_min)
                        eff_max = max(eff_min, min(float(target_duration_max), float(video_duration or target_duration_max)))
                        s_start, s_end = snap_to_sentence_boundaries(
                            raw_start=r_start,
                            raw_end=r_end,
                            sentences=sentences,
                            words=words,
                            min_duration=eff_min,
                            max_duration=eff_max,
                            video_duration=float(video_duration)
                        )

                        moment_words = [w for w in words if s_start <= w.start <= s_end]
                        moment_text = " ".join(w.word for w in moment_words)

                        candidates.append(ScoredMoment(
                            clip_id=uuid.uuid4().hex[:10],
                            start=s_start,
                            end=s_end,
                            duration=round(s_end - s_start, 2),
                            score=int(item.get("score", 90)),
                            hook_score=int(item.get("hook_score", 90)),
                            engagement_score=int(item.get("engagement_score", 90)),
                            value_score=int(item.get("value_score", 90)),
                            shareability_score=int(item.get("shareability_score", 90)),
                            hook_title=item.get("hook_title") or "KEY MOMENT",
                            title=item.get("title") or "Viral Highlight",
                            hashtags=item.get("hashtags") or ["#viral", "#shorts"],
                            reason=item.get("reason") or "Strong opening hook with clear narrative arc.",
                            evidence=item.get("evidence") or ["LLM Multimodal Selection", "Sentence Snapped"],
                            words=moment_words,
                            transcript_text=moment_text
                        ))

                    deduped = enforce_anti_overlap(candidates, max_overlap_ratio=0.15)
                    if deduped:
                        return deduped[:clip_count]
    except Exception as exc:
        logger.warning("llm_scorer pipeline fallback type=%s", type(exc).__name__)

    # Automatic fallback
    return score_heuristic_moments(
        signals, sentences, words,
        target_duration_min, target_duration_max, clip_count, video_duration
    )
