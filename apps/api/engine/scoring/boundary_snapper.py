from typing import List, Tuple
from schemas.clip import TranscriptSentence, TranscriptWord
from .schema import ScoredMoment

def snap_to_sentence_boundaries(
    raw_start: float,
    raw_end: float,
    sentences: List[TranscriptSentence],
    words: List[TranscriptWord],
    min_duration: float = 20.0,
    max_duration: float = 60.0,
    video_duration: float = 3600.0
) -> Tuple[float, float]:
    """
    Snaps raw segment start and end points to natural sentence boundaries
    and pauses, while strictly respecting min and max duration bounds.
    """
    eff_min = min(float(min_duration), max(1.0, float(video_duration)))
    raw_start = max(0.0, min(raw_start, max(0.0, video_duration - eff_min)))
    raw_end = min(video_duration, max(raw_start + eff_min, min(raw_end, video_duration)))

    best_start = raw_start
    best_end = raw_end

    if sentences:
        # 1. Snap start to nearest sentence start (within +/- 4.0s)
        candidates_start = [s.start for s in sentences if abs(s.start - raw_start) <= 4.0]
        if candidates_start:
            # Prefer sentence start slightly before or very close to raw_start
            best_start = min(candidates_start, key=lambda s: abs(s - raw_start))

        # 2. Snap end to nearest sentence end (within +/- 5.0s)
        candidates_end = [s.end for s in sentences if s.end > best_start and abs(s.end - raw_end) <= 5.0]
        if candidates_end:
            best_end = min(candidates_end, key=lambda e: abs(e - raw_end))
    elif words:
        # Snap to nearest word boundaries if only words exist
        w_starts = [w.start for w in words if abs(w.start - raw_start) <= 2.5]
        if w_starts:
            best_start = min(w_starts, key=lambda s: abs(s - raw_start))
        w_ends = [w.end for w in words if w.end > best_start and abs(w.end - raw_end) <= 3.0]
        if w_ends:
            best_end = min(w_ends, key=lambda e: abs(e - raw_end))

    # 3. Enforce duration bounds strictly within video_duration
    best_end = min(float(video_duration), best_end)
    dur = best_end - best_start
    if dur < eff_min:
        best_end = min(float(video_duration), best_start + eff_min)
        if best_end - best_start < eff_min and best_start > 0:
            best_start = max(0.0, best_end - eff_min)
    elif dur > max_duration:
        best_end = best_start + max_duration

    return round(best_start, 2), round(best_end, 2)

def enforce_anti_overlap(
    candidates: List[ScoredMoment],
    max_overlap_ratio: float = 0.15,
    target_count: int = 0
) -> List[ScoredMoment]:
    """
    Eliminates overlapping finalists with multi-tier relaxation so that if a target_count
    is requested (e.g. 3, 5, 10 clips), the engine fulfills the user's requested count
    without returning near-duplicate segments.
    """
    if not candidates:
        return []

    # Sort candidates by overall composite score descending
    sorted_candidates = sorted(candidates, key=lambda c: c.score, reverse=True)
    accepted: List[ScoredMoment] = []

    def can_accept(cand: ScoredMoment, current_accepted: List[ScoredMoment], max_ratio: float, max_secs: float) -> bool:
        c_dur = max(1.0, cand.end - cand.start)
        for acc in current_accepted:
            overlap_start = max(cand.start, acc.start)
            overlap_end = min(cand.end, acc.end)
            overlap_len = max(0.0, overlap_end - overlap_start)
            if overlap_len > 0:
                acc_dur = max(1.0, acc.end - acc.start)
                ratio_c = overlap_len / c_dur
                ratio_acc = overlap_len / acc_dur
                if ratio_c > max_ratio or ratio_acc > max_ratio or overlap_len >= max_secs:
                    return False
        return True

    # Pass 1: Strict overlap (<= 15% overlap and < 6s)
    for cand in sorted_candidates:
        if can_accept(cand, accepted, max_overlap_ratio, 6.0):
            accepted.append(cand)
            if target_count > 0 and len(accepted) >= target_count:
                return accepted

    # Pass 2: If we still need more clips to reach target_count, relax to <= 35% overlap and < 12s
    if target_count > 0 and len(accepted) < target_count:
        for cand in sorted_candidates:
            if cand in accepted:
                continue
            if can_accept(cand, accepted, 0.35, 12.0):
                accepted.append(cand)
                if len(accepted) >= target_count:
                    return accepted

    # Pass 3: If still under target_count, pick remaining candidates that minimize maximum overlap
    if target_count > 0 and len(accepted) < target_count:
        remaining = [c for c in sorted_candidates if c not in accepted]
        while remaining and len(accepted) < target_count:
            def overlap_ratio_to_accepted(cand: ScoredMoment) -> float:
                c_dur = max(1.0, cand.end - cand.start)
                max_ov = 0.0
                for acc in accepted:
                    overlap_start = max(cand.start, acc.start)
                    overlap_end = min(cand.end, acc.end)
                    overlap_len = max(0.0, overlap_end - overlap_start)
                    if overlap_len > 0:
                        ov_r = overlap_len / c_dur
                        if ov_r > max_ov:
                            max_ov = ov_r
                return max_ov

            best_cand = min(remaining, key=lambda c: (overlap_ratio_to_accepted(c), -c.score))
            accepted.append(best_cand)
            remaining.remove(best_cand)

    return accepted
