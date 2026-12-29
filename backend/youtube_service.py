import asyncio
import html
import importlib.util
import json
import logging
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger("shortcraft.youtube")

import httpx
import yt_dlp

from cache_service import cache_get_json, cache_set_json, make_cache_key
from models import (
    AnalyzeRequest,
    AnalyzeResponse,
    ClipCandidate,
    HeatmapPoint,
    SocialKit,
    TranscriptSegment,
    TranslateCaptionsRequest,
    TranslateCaptionsResponse,
    ViralityBreakdown,
    WordTimestamp,
)

SUPPORTED_CAPTION_LANGUAGES = [
    {"code": "en", "name": "English"},
    {"code": "es", "name": "Spanish"},
    {"code": "hi", "name": "Hindi"},
    {"code": "fr", "name": "French"},
    {"code": "de", "name": "German"},
    {"code": "pt", "name": "Portuguese"},
    {"code": "ar", "name": "Arabic"},
    {"code": "ja", "name": "Japanese"},
    {"code": "ko", "name": "Korean"},
    {"code": "zh-CN", "name": "Chinese (Simplified)"},
    {"code": "id", "name": "Indonesian"},
    {"code": "tr", "name": "Turkish"},
    {"code": "ru", "name": "Russian"},
    {"code": "it", "name": "Italian"},
    {"code": "tl", "name": "Filipino / Tagalog"},
    {"code": "ta", "name": "Tamil"},
    {"code": "te", "name": "Telugu"},
    {"code": "bn", "name": "Bengali"},
    {"code": "ur", "name": "Urdu"},
]

HOOK_WORDS = {
    "why", "how", "secret", "truth", "never", "always", "stop", "mistake",
    "nobody", "everyone", "actually", "literally", "crazy", "insane",
    "biggest", "worst", "best", "first", "only", "million", "billion",
    "free", "hack", "trick", "rule", "reason", "warning", "exposed",
    "imagine", "listen", "wait", "problem", "solution", "changed", "money",
    "brain", "psychology", "viral", "ai", "future", "wrong", "fact",
}

ENGAGEMENT_WORDS = {
    "because", "suddenly", "happened", "realized", "discovered", "shocked",
    "believe", "impossible", "instant", "guarantee", "proven", "science",
    "research", "study", "dangerous", "powerful", "simple", "easy",
    "fast", "step", "example", "story", "remember", "feel", "love", "hate",
}

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "is", "are", "was", "were", "be",
    "been", "being", "to", "of", "in", "on", "at", "for", "with", "about",
    "that", "this", "these", "those", "it", "its", "i", "you", "we", "they",
    "he", "she", "my", "your", "our", "their", "so", "if", "then", "than",
    "just", "like", "know", "really", "very", "going", "gonna", "want",
    "have", "has", "had", "do", "does", "did", "can", "could", "would", "should",
    "what", "when", "where", "who", "which", "there", "here", "from", "up", "out",
}


def validate_youtube_url(url: str) -> Tuple[str, str]:
    """Validate a YouTube URL before extraction and return (video_id, canonical_url)."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Please enter a YouTube URL.")
    if len(raw) > 2048:
        raise ValueError("YouTube URL is too long.")
    candidate = raw if re.match(r"^https?://", raw, re.IGNORECASE) else f"https://{raw}"
    parsed = urlparse(candidate)
    host = (parsed.netloc or "").lower().split(":")[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
        if parsed.scheme not in ("http", "https") or not host:
            raise ValueError("Invalid YouTube URL. Paste a valid watch, shorts, live, or youtu.be link.")
        allowed = (
            host == "youtu.be"
            or host.endswith(".youtu.be")
            or host == "youtube.com"
            or host.endswith(".youtube.com")
            or host == "youtube-nocookie.com"
            or host.endswith(".youtube-nocookie.com")
        )
        if not allowed:
            raise ValueError("URL must be a valid youtube.com or youtu.be link.")
    video_id = extract_video_id(raw)
    if not video_id:
        raise ValueError("Invalid YouTube URL. Paste a valid watch, shorts, live, or youtu.be link.")
    return video_id, f"https://www.youtube.com/watch?v={video_id}"


def extract_video_id(url: str) -> Optional[str]:
    url = (url or "").strip()
    if not url:
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        return url
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().split(":")[0]
    if host.endswith("youtu.be"):
        vid = parsed.path.strip("/").split("/")[0]
        return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else None
    if "youtube.com" in host or "youtube-nocookie.com" in host:
        qs_v = parse_qs(parsed.query).get("v", [None])[0]
        if qs_v and re.fullmatch(r"[A-Za-z0-9_-]{11}", qs_v):
            return qs_v
        for prefix in ("/shorts/", "/embed/", "/live/", "/v/"):
            if parsed.path.startswith(prefix):
                vid = parsed.path[len(prefix):].split("/")[0]
                return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else None
        # Fallback regex anywhere in URL
    m = re.search(r"(?:v=|/shorts/|/live/|/embed/|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else None


def _clean_text(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\[[^\]]*\]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _pick_subtitle_track(info: Dict[str, Any]) -> Tuple[Optional[str], Optional[str], str]:
    """Return (url, ext, lang_code) preferring manual English, then auto English, then any language."""
    preferred_langs = ["en", "en-US", "en-GB", "en-orig"]

    def find_in_dict(sub_dict: Dict[str, Any]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        if not sub_dict:
            return None, None, None
        candidates: List[Tuple[str, Any]] = []
        for lang in preferred_langs:
            if lang in sub_dict:
                candidates.append((lang, sub_dict[lang]))
        for lang, tracks in sub_dict.items():
            if lang.startswith("en") and lang not in preferred_langs:
                candidates.append((lang, tracks))
        if not candidates:
            candidates = list(sub_dict.items())

        for lang_code, tracks in candidates:
            for fmt in ("json3", "vtt"):
                for t in tracks:
                    if t.get("ext") == fmt and t.get("url"):
                        return t["url"], fmt, lang_code
        return None, None, None

    url, ext, lang = find_in_dict(info.get("subtitles") or {})
    if url and lang:
        return url, ext, lang
    url, ext, lang = find_in_dict(info.get("automatic_captions") or {})
    return url, ext, (lang or "en")


def _collect_available_languages(info: Dict[str, Any]) -> List[Dict[str, str]]:
    seen = {}
    for item in SUPPORTED_CAPTION_LANGUAGES:
        seen[item["code"]] = item["name"]
    native_codes = set((info.get("subtitles") or {}).keys()) | set((info.get("automatic_captions") or {}).keys())
    result = []
    for item in SUPPORTED_CAPTION_LANGUAGES:
        code = item["code"]
        has_native = code in native_codes or any(nc.startswith(code.split("-")[0]) for nc in native_codes)
        result.append({
            "code": code,
            "name": item["name"],
            "native": "true" if has_native else "false",
        })
    return result


def _parse_json3(raw_json: str) -> List[TranscriptSegment]:
    data = json.loads(raw_json)
    events = data.get("events", [])
    segments: List[TranscriptSegment] = []

    for idx, ev in enumerate(events):
        segs = ev.get("segs")
        if not segs:
            continue
        t_start_ms = ev.get("tStartMs", 0)
        d_dur_ms = ev.get("dDurationMs", 0)
        if d_dur_ms <= 0 and idx + 1 < len(events):
            d_dur_ms = max(400, events[idx + 1].get("tStartMs", t_start_ms + 2000) - t_start_ms)
        if d_dur_ms <= 0:
            d_dur_ms = 2500

        seg_start = round(t_start_ms / 1000.0, 3)
        seg_end = round((t_start_ms + d_dur_ms) / 1000.0, 3)

        words: List[WordTimestamp] = []
        raw_words: List[Tuple[str, float]] = []
        for s in segs:
            piece = _clean_text(s.get("utf8", ""))
            if not piece or piece == "\n":
                continue
            offset_ms = s.get("tOffsetMs", 0)
            abs_start = round((t_start_ms + offset_ms) / 1000.0, 3)
            for w in piece.split():
                raw_words.append((w, abs_start))

        if not raw_words:
            continue

        # Assign crisp non-overlapping word durations
        for i, (w_text, w_start) in enumerate(raw_words):
            if i + 1 < len(raw_words):
                next_start = raw_words[i + 1][1]
                if next_start <= w_start:
                    # Multiple words inside same seg offset: interpolate across span
                    j = i
                    while j + 1 < len(raw_words) and raw_words[j + 1][1] <= w_start:
                        j += 1
                    span_end = raw_words[j + 1][1] if j + 1 < len(raw_words) else seg_end
                    count = j - i + 1
                    step = max(0.12, (span_end - w_start) / max(1, count))
                    w_s = round(w_start + (i - i) * step, 3)
                    w_e = round(min(seg_end, w_s + step), 3)
                    # Fix subsequent words in same cluster by adjusting raw_words
                    for k in range(i + 1, j + 1):
                        raw_words[k] = (raw_words[k][0], round(w_start + (k - i) * step, 3))
                else:
                    w_s = w_start
                    w_e = round(max(w_s + 0.08, next_start), 3)
            else:
                w_s = w_start
                w_e = round(max(w_s + 0.15, seg_end), 3)

            words.append(WordTimestamp(word=w_text, start=w_s, end=w_e))

        full_text = " ".join(w.word for w in words).strip()
        if not full_text:
            continue

        # Avoid duplicate overlapping auto-caption roll-ups
        if segments and full_text == segments[-1].text:
            continue
        if segments and seg_start < segments[-1].end and len(full_text) > 0:
            segments[-1].end = max(segments[-1].start + 0.1, round(seg_start, 3))
            if segments[-1].words:
                segments[-1].words[-1].end = min(segments[-1].words[-1].end, segments[-1].end)

        segments.append(
            TranscriptSegment(
                start=seg_start,
                end=max(seg_start + 0.15, seg_end),
                text=full_text,
                words=words,
            )
        )

    return segments


def _parse_vtt_time(ts: str) -> float:
    parts = ts.replace(",", ".").split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return float(parts[0])


def _parse_vtt(raw_vtt: str) -> List[TranscriptSegment]:
    segments: List[TranscriptSegment] = []
    blocks = re.split(r"\r?\n\r?\n", raw_vtt.strip())
    time_re = re.compile(r"(\d{1,2}:?\d{2}:\d{2}[.,]\d{3})\s*-->\s*(\d{1,2}:?\d{2}:\d{2}[.,]\d{3})")

    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        match = None
        text_start_idx = 0
        for i, ln in enumerate(lines):
            m = time_re.search(ln)
            if m:
                match = m
                text_start_idx = i + 1
                break
        if not match:
            continue

        start = round(_parse_vtt_time(match.group(1)), 3)
        end = round(_parse_vtt_time(match.group(2)), 3)
        if end <= start:
            continue
        text = _clean_text(" ".join(lines[text_start_idx:]))
        if not text:
            continue
        if segments and text == segments[-1].text:
            continue
        if segments and text.startswith(segments[-1].text) and (start - segments[-1].start) < 4.0:
            # Auto-VTT progressive line: replace shorter prefix
            segments[-1].text = text
            segments[-1].end = end
            words_list = text.split()
            dur = max(0.2, segments[-1].end - segments[-1].start)
            step = dur / max(1, len(words_list))
            segments[-1].words = [
                WordTimestamp(
                    word=w,
                    start=round(segments[-1].start + idx * step, 3),
                    end=round(segments[-1].start + (idx + 1) * step, 3),
                )
                for idx, w in enumerate(words_list)
            ]
            continue

        words_list = text.split()
        step = max(0.1, (end - start) / max(1, len(words_list)))
        words = [
            WordTimestamp(
                word=w,
                start=round(start + idx * step, 3),
                end=round(min(end, start + (idx + 1) * step), 3),
            )
            for idx, w in enumerate(words_list)
        ]
        segments.append(TranscriptSegment(start=start, end=end, text=text, words=words))

    return segments


def _duration_bounds(pref: str) -> Tuple[float, float, float]:
    if pref == "60s":
        return 48.0, 60.0, 58.0
    if pref == "short":
        return 15.0, 30.0, 24.0
    if pref == "medium":
        return 28.0, 45.0, 36.0
    if pref == "long":
        return 45.0, 60.0, 56.0
    return 22.0, 59.0, 42.0


def _heatmap_score_for_window(heatmap: List[HeatmapPoint], start: float, end: float) -> float:
    if not heatmap:
        return 0.0
    vals = [
        pt.value
        for pt in heatmap
        if pt.end_time >= start and pt.start_time <= end
    ]
    if not vals:
        return 0.0
    return round(0.65 * max(vals) + 0.35 * (sum(vals) / len(vals)), 3)


def _build_social_kit(
    title: str, hook_line: str, text: str, topic_filter: Optional[str] = None
) -> SocialKit:
    words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", text)
    freq: Dict[str, int] = {}
    for w in words:
        lw = w.lower()
        if lw in STOPWORDS:
            continue
        freq[lw] = freq.get(lw, 0) + 1
    top_kws = [k for k, _ in sorted(freq.items(), key=lambda x: x[1], reverse=True)[:5]]

    topic_clean = re.sub(r"[^A-Za-z0-9]+", "", (topic_filter or "")).lower()
    hashtags = ["#shorts", "#viral", "#fyp"]
    if topic_clean:
        hashtags.append(f"#{topic_clean}")
    for kw in top_kws[:4]:
        tag = f"#{kw}"
        if tag not in hashtags:
            hashtags.append(tag)

    core_subject = (top_kws[0].capitalize() if top_kws else "This").strip()
    title_options = [
        title,
        f"Wait Until You Hear This About {core_subject}...",
        f"Why Almost Everyone Gets {core_subject} Wrong",
    ]

    snippet = " ".join(text.split()[:26]).strip()
    if len(text.split()) > 26:
        snippet += "..."
    description = f"{hook_line}\n\n{snippet}\n\nSave this clip & follow for more! {' '.join(hashtags[:5])}"
    pinned_comment = f"Do you agree with this take on {core_subject.lower()}? Drop your thoughts below 👇"

    return SocialKit(
        title_options=title_options,
        description=description,
        hashtags=hashtags[:7],
        pinned_comment=pinned_comment,
    )


def _generate_title_and_hook(text: str, topic_filter: Optional[str]) -> Tuple[str, str]:
    cleaned = re.sub(
        r"^(?:so|well|um+|uh+|yeah|okay|ok|alright|hey guys|you know|actually|basically|like)[,\s]+",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    ).strip()
    base_text = cleaned or text.strip()
    sentences = re.split(r"(?<=[.!?])\s+", base_text)
    first = (sentences[0] if sentences else base_text).strip()
    words = re.findall(r"[A-Za-z0-9'%-]+", first)
    if len(words) >= 4:
        hook_words = words[:7]
        hook_line = " ".join(hook_words).rstrip(",;:")
    else:
        hook_line = " ".join(base_text.split()[:7]).rstrip(",;:")

    all_words = re.findall(r"[A-Za-z0-9'%-]+", base_text)
    keywords = [w for w in all_words if w.lower() not in STOPWORDS and len(w) > 2]
    if len(words) >= 4:
        title = " ".join(words[:7])
    elif keywords:
        title = " ".join(keywords[:6])
    else:
        title = "High-Retention Moment"

    title = title[:56].strip(" ,;:-")
    if title:
        title = title[0].upper() + title[1:]
    hook_line = hook_line[:52].strip()
    if hook_line:
        hook_line = hook_line[0].upper() + hook_line[1:]
    return title or "Viral Clip Moment", hook_line or "Watch This Part"


def _heuristic_score_clips(
    segments: List[TranscriptSegment],
    heatmap: List[HeatmapPoint],
    duration: float,
    req: AnalyzeRequest,
) -> List[ClipCandidate]:
    min_dur, max_dur, ideal_dur = _duration_bounds(req.clip_length_pref)
    if 0 < duration < min_dur:
        min_dur = max(3.0, round(duration * 0.5, 1))
        max_dur = max(min_dur + 1.0, duration)
        ideal_dur = duration

    # Fallback if no transcript exists: use heatmap peaks or evenly spaced slices
    if not segments:
        candidates: List[ClipCandidate] = []
        if heatmap:
            sorted_peaks = sorted(heatmap, key=lambda h: h.value, reverse=True)
            chosen: List[Tuple[float, float, float]] = []
            for pt in sorted_peaks:
                mid = (pt.start_time + pt.end_time) / 2.0
                s = max(0.0, round(mid - ideal_dur * 0.4, 2))
                e = min(duration, round(s + ideal_dur, 2))
                if e - s < 12.0:
                    continue
                if any(not (e <= cs + 3 or s >= ce - 3) for cs, ce, _ in chosen):
                    continue
                chosen.append((s, e, pt.value))
                if len(chosen) >= req.max_clips:
                    break
            for idx, (s, e, val) in enumerate(chosen, 1):
                score = min(97, max(72, int(68 + val * 28)))
                candidates.append(
                    ClipCandidate(
                        id=f"clip_{idx}",
                        title=f"Replay Peak #{idx} ({int(val*100)}% Heat)",
                        hook_line="Most Replayed Moment",
                        start=s,
                        end=e,
                        duration=round(e - s, 2),
                        virality_score=score,
                        breakdown=ViralityBreakdown(
                            hook=max(70, score - 4),
                            flow=80,
                            engagement=min(99, int(65 + val * 34)),
                            trend=78,
                        ),
                        reason=f"Selected from YouTube 'Most Replayed' viewer retention spike ({int(val * 100)}% peak replay intensity).",
                        tags=["Most Replayed", "Retention Peak"],
                        transcript=[],
                        heatmap_peak=round(val, 3),
                    )
                )
        if not candidates and duration > 3:
            if duration <= 60:
                e = round(duration, 2)
                candidates.append(
                    ClipCandidate(
                        id="clip_1",
                        title="Full Short Highlight",
                        hook_line="Watch This Clip",
                        start=0.0,
                        end=e,
                        duration=e,
                        virality_score=82,
                        breakdown=ViralityBreakdown(hook=80, flow=84, engagement=82, trend=80),
                        reason="Short-form video ready for reframing, multi-language captions, and styling.",
                        tags=["Full Clip", "Ready to Edit"],
                        transcript=[],
                        heatmap_peak=0.0,
                        social_kit=_build_social_kit("Full Short Highlight", "Watch This Clip", "Short highlight clip", req.topic_filter),
                    )
                )
            else:
                step = max(ideal_dur, (duration - ideal_dur) / max(1, req.max_clips))
                cur = 0.0
                idx = 1
                while cur + 15.0 <= duration and len(candidates) < req.max_clips:
                    e = min(duration, round(cur + ideal_dur, 2))
                    candidates.append(
                        ClipCandidate(
                            id=f"clip_{idx}",
                            title=f"Highlight Segment #{idx}",
                            hook_line="Highlight Clip",
                            start=round(cur, 2),
                            end=e,
                            duration=round(e - cur, 2),
                            virality_score=76 - (idx - 1) * 3,
                            breakdown=ViralityBreakdown(hook=74, flow=78, engagement=75, trend=74),
                            reason="No captions available on this video; evenly sampled highlight segment ready for manual trimming and custom captions.",
                            tags=["Auto-Sampled", "Editable"],
                            transcript=[],
                            heatmap_peak=0.0,
                        )
                    )
                    cur += step
                    idx += 1
        return candidates

    # Build candidate windows anchored at segment starts
    scored_windows: List[Tuple[float, ClipCandidate]] = []
    topic_terms = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", req.topic_filter or "") if len(t) > 2]

    n = len(segments)
    i = 0
    while i < n:
        w_start = segments[i].start
        if w_start > max(0.0, duration - min_dur):
            break

        j = i
        while j < n and (segments[j].end - w_start) < min_dur:
            j += 1
        if j >= n:
            break

        # Expand up to max_dur looking for sentence end near ideal_dur
        best_j = j
        best_end_bonus = -1.0
        k = j
        while k < n and (segments[k].end - w_start) <= max_dur:
            cur_dur = segments[k].end - w_start
            txt = segments[k].text.strip()
            punct_bonus = 1.5 if txt.endswith((".", "!", "?")) else 0.0
            gap_bonus = 1.0 if (k + 1 < n and segments[k + 1].start - segments[k].end > 0.45) else 0.0
            dist_penalty = abs(cur_dur - ideal_dur) / ideal_dur
            val = punct_bonus + gap_bonus - dist_penalty
            if val > best_end_bonus:
                best_end_bonus = val
                best_j = k
            k += 1

        win_segs = segments[i : best_j + 1]
        w_end = win_segs[-1].end
        win_dur = round(w_end - w_start, 2)
        full_text = " ".join(s.text for s in win_segs)
        words_lower = re.findall(r"[a-z0-9']+", full_text.lower())
        if len(words_lower) < 18:
            i += 1
            continue

        first_5s_text = " ".join(s.text for s in win_segs if s.start - w_start <= 6.5).lower()
        first_words = set(re.findall(r"[a-z0-9']+", first_5s_text))
        first_tok = (words_lower[0] if words_lower else "")
        mid_clause_start = first_tok in {"and", "but", "because", "so", "or", "that", "which"}
        hook_hits = len(first_words & HOOK_WORDS)
        has_question = "?" in first_5s_text
        has_number = bool(re.search(r"\b\d+\b", first_5s_text))
        starts_clean = (
            i == 0
            or (segments[i].start - segments[i - 1].end > 0.35)
            or segments[i - 1].text.strip().endswith((".", "!", "?"))
        ) and not mid_clause_start

        hook_score = min(
            98,
            int(
                62
                + min(20, hook_hits * 7)
                + (9 if has_question else 0)
                + (6 if has_number else 0)
                + (7 if starts_clean else -10)
            ),
        )

        wps = len(words_lower) / max(1.0, win_dur)
        ends_clean = win_segs[-1].text.strip().endswith((".", "!", "?"))
        pacing_score = 18 if 2.1 <= wps <= 3.7 else (11 if 1.6 <= wps <= 4.3 else 5)
        flow_score = min(97, int(64 + pacing_score + (12 if ends_clean else 3) + (4 if starts_clean else 0)))

        engage_hits = len(set(words_lower) & ENGAGEMENT_WORDS)
        heat_val = _heatmap_score_for_window(heatmap, w_start, w_end)
        topic_hits = sum(1 for t in topic_terms if t in full_text.lower()) if topic_terms else 0

        engagement_score = min(
            99,
            int(
                60
                + min(16, engage_hits * 4)
                + int(heat_val * 24)
                + min(18, topic_hits * 9)
            ),
        )

        dur_closeness = max(0.0, 1.0 - abs(win_dur - ideal_dur) / max(1.0, ideal_dur))
        trend_score = min(96, int(64 + dur_closeness * 18 + min(12, (hook_hits + engage_hits) * 2)))

        virality = int(round(0.32 * hook_score + 0.24 * flow_score + 0.28 * engagement_score + 0.16 * trend_score))
        virality = max(55, min(98, virality))

        title, hook_line = _generate_title_and_hook(full_text, req.topic_filter)

        reasons = []
        if hook_hits > 0 or has_question:
            reasons.append("Strong opening hook in the first 5s")
        if heat_val >= 0.55:
            reasons.append(f"{int(heat_val * 100)}% YouTube 'Most Replayed' spike")
        if topic_hits > 0:
            reasons.append(f"matches topic '{req.topic_filter}'")
        if ends_clean:
            reasons.append(f"clean {int(win_dur)}s narrative arc")
        if not reasons:
            reasons.append(f"Steady {wps:.1f} words/sec pacing with self-contained payoff")

        tags = []
        if hook_hits > 0 or has_question:
            tags.append("Strong Hook")
        if heat_val >= 0.55:
            tags.append("Replay Spike")
        if 25 <= win_dur <= 42:
            tags.append("Sweet Spot Length")
        if topic_hits > 0:
            tags.append("Topic Match")
        if not tags:
            tags.append("Clean Flow")

        cand = ClipCandidate(
            id=f"cand_{i}",
            title=title,
            hook_line=hook_line,
            start=round(w_start, 2),
            end=round(w_end, 2),
            duration=win_dur,
            virality_score=virality,
            breakdown=ViralityBreakdown(
                hook=hook_score,
                flow=flow_score,
                engagement=engagement_score,
                trend=trend_score,
            ),
            reason="; ".join(reasons).capitalize() + ".",
            tags=tags[:3],
            transcript=win_segs,
            heatmap_peak=heat_val,
            social_kit=_build_social_kit(title, hook_line, full_text, req.topic_filter),
        )
        scored_windows.append((virality + topic_hits * 8, cand))
        i += max(1, (best_j - i) // 3)

    # Non-maximum suppression: pick top non-overlapping clips
    scored_windows.sort(key=lambda x: x[0], reverse=True)
    selected: List[ClipCandidate] = []
    for _, cand in scored_windows:
        overlaps = False
        for existing in selected:
            inter = max(0.0, min(cand.end, existing.end) - max(cand.start, existing.start))
            if inter > 0.25 * min(cand.duration, existing.duration):
                overlaps = True
                break
        if not overlaps:
            cand.id = f"clip_{len(selected) + 1}"
            selected.append(cand)
            if len(selected) >= req.max_clips:
                break

    if not selected and segments:
        w_start = segments[0].start
        w_end = min(duration or segments[-1].end, w_start + max_dur)
        win_segs = [s for s in segments if s.start >= w_start and s.start <= w_end] or segments
        w_end = win_segs[-1].end
        full_text = " ".join(s.text for s in win_segs)
        title, hook_line = _generate_title_and_hook(full_text, req.topic_filter)
        selected.append(
            ClipCandidate(
                id="clip_1",
                title=title,
                hook_line=hook_line,
                start=round(w_start, 2),
                end=round(w_end, 2),
                duration=round(max(1.0, w_end - w_start), 2),
                virality_score=84,
                breakdown=ViralityBreakdown(hook=82, flow=85, engagement=84, trend=82),
                reason="Best continuous spoken segment for a vertical Short.",
                tags=["Full Moment"],
                transcript=win_segs,
                heatmap_peak=_heatmap_score_for_window(heatmap, w_start, w_end),
                social_kit=_build_social_kit(title, hook_line, full_text, req.topic_filter),
            )
        )

    return selected


def _sequential_divide_clips(
    segments: List[TranscriptSegment],
    heatmap: List[HeatmapPoint],
    duration: float,
    req: AnalyzeRequest,
) -> List[ClipCandidate]:
    """Divide the video into continuous, sequential parts snapped cleanly to transcript boundaries."""
    min_dur, max_dur, ideal_dur = _duration_bounds(req.clip_length_pref)
    if duration <= 0:
        return []
    target_count = max(1, req.max_clips)

    if not segments:
        if req.clip_length_pref == "60s":
            part_len = min(60.0, max(10.0, duration))
        else:
            part_len = min(max_dur, max(10.0, duration / target_count))
        if duration <= max_dur and target_count == 1:
            part_len = duration
        parts: List[ClipCandidate] = []
        cur = 0.0
        idx = 1
        while cur + 3.0 < duration and len(parts) < target_count:
            end_t = min(duration, round(cur + part_len, 2))
            if duration - end_t < 6.0 and len(parts) + 1 >= target_count:
                end_t = round(duration, 2)
            heat_val = _heatmap_score_for_window(heatmap, cur, end_t)
            score = min(96, max(72, int(74 + heat_val * 22)))
            title = f"Part {idx} ({int(cur)}s–{int(end_t)}s)"
            parts.append(
                ClipCandidate(
                    id=f"clip_{idx}",
                    title=title,
                    hook_line=f"Part {idx}",
                    start=round(cur, 2),
                    end=end_t,
                    duration=round(end_t - cur, 2),
                    virality_score=score,
                    breakdown=ViralityBreakdown(hook=score - 2, flow=84, engagement=score, trend=78),
                    reason=f"Sequential division Part {idx} covering {int(end_t - cur)}s in story order.",
                    tags=[f"Part {idx}", "Sequential"],
                    transcript=[],
                    heatmap_peak=heat_val,
                    social_kit=_build_social_kit(title, f"Part {idx}", f"Part {idx} highlight clip", req.topic_filter),
                )
            )
            cur = end_t
            idx += 1
        return parts

    # With transcript: greedily partition segments into clean ~ideal_dur chunks
    parts = []
    n = len(segments)
    i = 0
    idx = 1
    # Adjust ideal target: honor full 60s when requested, otherwise spread across duration
    if req.clip_length_pref == "60s":
        effective_ideal = min(max_dur, max(min_dur if duration > min_dur else 4.0, ideal_dur))
    else:
        effective_ideal = min(max_dur, max(min_dur if duration > min_dur else 4.0, min(ideal_dur, duration / target_count)))

    while i < n and len(parts) < target_count:
        w_start = segments[i].start
        best_j = i
        best_diff = 1e9
        k = i
        while k < n:
            cur_dur = segments[k].end - w_start
            txt = segments[k].text.strip()
            punct_bonus = 2.0 if txt.endswith((".", "!", "?")) else 0.0
            diff = abs(cur_dur - effective_ideal) - punct_bonus
            if cur_dur >= min(min_dur, 6.0) or k == n - 1:
                if diff < best_diff:
                    best_diff = diff
                    best_j = k
            if cur_dur >= max_dur and k > i:
                break
            k += 1

        win_segs = segments[i : best_j + 1]
        w_end = win_segs[-1].end
        win_dur = round(max(1.0, w_end - w_start), 2)
        full_text = " ".join(s.text for s in win_segs)
        title_base, hook_line = _generate_title_and_hook(full_text, req.topic_filter)
        title = f"Part {idx}: {title_base}"[:64]
        heat_val = _heatmap_score_for_window(heatmap, w_start, w_end)
        words_lower = re.findall(r"[a-z0-9']+", full_text.lower())
        hook_hits = len(set(words_lower[:15]) & HOOK_WORDS)
        score = min(97, max(68, int(74 + min(12, hook_hits * 4) + int(heat_val * 14))))

        parts.append(
            ClipCandidate(
                id=f"clip_{idx}",
                title=title,
                hook_line=f"Part {idx} · {hook_line}"[:54],
                start=round(w_start, 2),
                end=round(w_end, 2),
                duration=win_dur,
                virality_score=score,
                breakdown=ViralityBreakdown(
                    hook=min(96, 72 + hook_hits * 6),
                    flow=86,
                    engagement=min(98, int(72 + heat_val * 24)),
                    trend=80,
                ),
                reason=f"Sequential Part {idx} ({int(win_dur)}s) cleanly cut at sentence boundary.",
                tags=[f"Part {idx}", "Sequential"],
                transcript=win_segs,
                heatmap_peak=heat_val,
                social_kit=_build_social_kit(title, hook_line, full_text, req.topic_filter),
            )
        )
        i = best_j + 1
        idx += 1

    return parts


def _apply_clip_order(clips: List[ClipCandidate], order: str) -> List[ClipCandidate]:
    if order == "chronological":
        clips.sort(key=lambda c: c.start)
    elif order == "heatmap":
        clips.sort(key=lambda c: (c.heatmap_peak, c.virality_score), reverse=True)
    elif order == "sequential":
        clips.sort(key=lambda c: c.start)
    else:
        clips.sort(key=lambda c: c.virality_score, reverse=True)
    for idx, c in enumerate(clips, 1):
        c.id = f"clip_{idx}"
    return clips


def _slice_transcript(
    segments: List[TranscriptSegment], start: float, end: float
) -> List[TranscriptSegment]:
    sliced: List[TranscriptSegment] = []
    for seg in segments:
        if seg.end >= start - 0.2 and seg.start <= end + 0.2:
            words = [w for w in seg.words if w.end >= start - 0.1 and w.start <= end + 0.1]
            if words:
                sliced.append(
                    TranscriptSegment(
                        start=max(start, seg.start),
                        end=min(end, seg.end),
                        text=" ".join(w.word for w in words),
                        words=words,
                    )
                )
            else:
                sliced.append(seg)
    return sliced


async def _ai_rank_clips(
    segments: List[TranscriptSegment],
    heatmap: List[HeatmapPoint],
    duration: float,
    req: AnalyzeRequest,
    provider: str,
    api_key: str,
) -> Tuple[List[ClipCandidate], str]:
    min_dur, max_dur, _ = _duration_bounds(req.clip_length_pref)

    # Compact transcript into ~12s chunks for LLM token efficiency
    compact_lines = []
    for seg in segments:
        m = int(seg.start // 60)
        s = seg.start % 60
        compact_lines.append(f"[{seg.start:.1f}s | {m:02d}:{s:04.1f}] {seg.text}")
    transcript_block = "\n".join(compact_lines)
    if len(transcript_block) > 45000:
        transcript_block = transcript_block[:45000] + "\n...[truncated]"

    top_heat = sorted(heatmap, key=lambda h: h.value, reverse=True)[:10]
    heat_str = ", ".join(f"{h.start_time:.0f}s-{h.end_time:.0f}s ({int(h.value*100)}%)" for h in top_heat)

    topic_instruction = (
        f"Prioritize moments directly related to this topic/keyword: '{req.topic_filter}'."
        if req.topic_filter
        else "Pick the highest-retention, most shareable moments overall."
    )

    prompt = f"""You are an expert viral short-form video editor (like OpusClip).
Analyze this timestamped YouTube transcript (total duration {duration:.1f}s) and find the top {req.max_clips} non-overlapping viral YouTube Shorts / TikTok / Reels clips.
Each clip MUST be between {int(min_dur)} and {int(max_dur)} seconds long, start on a strong hook, and end cleanly on a complete thought.
{topic_instruction}
YouTube Most-Replayed peaks: {heat_str or 'Not available'}.

Return ONLY valid JSON matching this exact structure:
{{
  "clips": [
    {{
      "title": "Catchy 4-8 word title",
      "hook_line": "Punchy 3-6 word top caption hook",
      "start": 12.5,
      "end": 48.2,
      "virality_score": 94,
      "hook": 96,
      "flow": 91,
      "engagement": 95,
      "trend": 89,
      "reason": "1-2 sentences explaining why this hook, pacing, and payoff go viral.",
      "tags": ["Strong Hook", "Story Arc"],
      "title_options": ["Curiosity title", "Bold claim title", "Direct value title"],
      "pinned_comment": "Engaging question to spark comments"
    }}
  ]
}}

Transcript:
{transcript_block}"""

    raw_json_text = ""
    used_mode = provider

    async with httpx.AsyncClient(timeout=45.0) as client:
        if provider == "gemini":
            endpoint = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-flash:generateContent?key={api_key}"
            )
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "temperature": 0.4,
                },
            }
            resp = await client.post(endpoint, json=payload)
            resp.raise_for_status()
            data = resp.json()
            raw_json_text = data["candidates"][0]["content"]["parts"][0]["text"]
            used_mode = "gemini-2.5-flash"
        elif provider == "openai":
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": "gpt-4o-mini",
                    "response_format": {"type": "json_object"},
                    "temperature": 0.4,
                    "messages": [
                        {"role": "system", "content": "Return strictly valid JSON."},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            resp.raise_for_status()
            data = resp.json()
            raw_json_text = data["choices"][0]["message"]["content"]
            used_mode = "openai-gpt-4o-mini"

    parsed = json.loads(raw_json_text)
    raw_clips = parsed.get("clips", [])
    clips: List[ClipCandidate] = []
    for idx, c in enumerate(raw_clips[: req.max_clips], 1):
        s = max(0.0, float(c.get("start", 0)))
        e = min(duration, float(c.get("end", s + 30)))
        if e - s < 10.0:
            continue
        # Snap to nearest transcript segment boundaries
        sliced = _slice_transcript(segments, s, e)
        if sliced:
            s = round(sliced[0].start, 2)
            e = round(sliced[-1].end, 2)
        heat_val = _heatmap_score_for_window(heatmap, s, e)
        clip_title = str(c.get("title", f"Viral Clip #{idx}"))[:64]
        clip_hook = str(c.get("hook_line", "Watch This"))[:54]
        full_clip_txt = " ".join(seg.text for seg in sliced)
        fallback_kit = _build_social_kit(clip_title, clip_hook, full_clip_txt, req.topic_filter)
        if c.get("title_options"):
            fallback_kit.title_options = [str(t) for t in c["title_options"][:3]]
        if c.get("pinned_comment"):
            fallback_kit.pinned_comment = str(c["pinned_comment"])
        clips.append(
            ClipCandidate(
                id=f"clip_{idx}",
                title=clip_title,
                hook_line=clip_hook,
                start=s,
                end=e,
                duration=round(e - s, 2),
                virality_score=max(60, min(99, int(c.get("virality_score", 85)))),
                breakdown=ViralityBreakdown(
                    hook=max(50, min(99, int(c.get("hook", 85)))),
                    flow=max(50, min(99, int(c.get("flow", 84)))),
                    engagement=max(50, min(99, int(c.get("engagement", 86)))),
                    trend=max(50, min(99, int(c.get("trend", 82)))),
                ),
                reason=str(c.get("reason", "AI-curated high-retention moment.")),
                tags=[str(t) for t in (c.get("tags") or ["AI Curated"])[:3]],
                transcript=sliced,
                heatmap_peak=heat_val,
                social_kit=fallback_kit,
            )
        )
    clips.sort(key=lambda x: x.virality_score, reverse=True)
    return clips, used_mode


class YouTubeExtractionError(Exception):
    """Structured, safe YouTube extraction error with classification code and HTTP status."""

    def __init__(self, code: str, title: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.title = title
        self.message = message
        self.status_code = status_code


class _YtdlpCaptureLogger:
    """Capture yt-dlp warnings and errors without exposing tokens or paths to clients."""

    def __init__(self) -> None:
        self.warnings: List[str] = []
        self.errors: List[str] = []

    def debug(self, msg: str) -> None:
        return

    def info(self, msg: str) -> None:
        return

    def warning(self, msg: str) -> None:
        if msg:
            self.warnings.append(str(msg))

    def error(self, msg: str) -> None:
        if msg:
            self.errors.append(str(msg))


_JS_ENV_LOCK = threading.Lock()
_JS_ENV_LOGGED = False
_ANALYZE_LOCK = threading.Lock()
_INFLIGHT_ANALYZE: Dict[str, asyncio.Future] = {}
_EXTRACT_SEMAPHORE: Optional[asyncio.Semaphore] = None
_EXTRACT_SEM_LOOP: Optional[asyncio.AbstractEventLoop] = None


def _get_extract_semaphore() -> asyncio.Semaphore:
    """Return a bounded concurrency semaphore bound to the active event loop."""
    global _EXTRACT_SEMAPHORE, _EXTRACT_SEM_LOOP
    loop = asyncio.get_running_loop()
    if _EXTRACT_SEMAPHORE is None or _EXTRACT_SEM_LOOP is not loop:
        _EXTRACT_SEMAPHORE = asyncio.Semaphore(3)
        _EXTRACT_SEM_LOOP = loop
    return _EXTRACT_SEMAPHORE


def detect_yt_js_environment() -> Dict[str, Any]:
    """Detect available JS runtime and EJS challenge solver dependencies."""
    global _JS_ENV_LOGGED
    override = (os.getenv("YOUTUBE_JS_RUNTIME") or "").strip().lower()
    candidates = [override] if override else ["node", "deno", "bun", "quickjs"]
    runtime_name: Optional[str] = None
    runtime_path: Optional[str] = None

    for name in candidates:
        if not name:
            continue
        exe_names = ["qjs", "quickjs"] if name == "quickjs" else [name]
        for exe in exe_names:
            found = shutil.which(exe)
            if found:
                runtime_name = name
                runtime_path = found
                break
        if runtime_name:
            break

    ejs_installed = importlib.util.find_spec("yt_dlp_ejs") is not None
    remote_raw = (os.getenv("YOUTUBE_EJS_REMOTE_COMPONENTS") or "ejs:github").strip()
    remote_enabled = bool(remote_raw and remote_raw.lower() not in ("none", "off", "false", "0"))

    with _JS_ENV_LOCK:
        if not _JS_ENV_LOGGED:
            _JS_ENV_LOGGED = True
            if not runtime_name:
                logger.warning(
                    "No supported JavaScript runtime (node, deno, bun, quickjs) detected for yt-dlp EJS challenge solving."
                )
            elif not ejs_installed:
                logger.warning(
                    "Python package 'yt-dlp-ejs' is not installed; falling back to remote_components=%s when enabled.",
                    remote_raw if remote_enabled else "disabled",
                )
            else:
                logger.info(
                    "yt-dlp JS challenge runtime ready: runtime=%s ejs_package=installed remote_components=%s",
                    runtime_name,
                    remote_enabled,
                )

    return {
        "runtime": runtime_name,
        "runtime_path": runtime_path,
        "ejs_installed": ejs_installed,
        "remote_components": remote_raw if remote_enabled else None,
        "yt_dlp_version": getattr(yt_dlp.version, "__version__", "unknown"),
    }


def resolve_optional_po_tokens() -> List[str]:
    """Read optional documented PO Token specs from YOUTUBE_PO_TOKEN without logging secrets."""
    raw = (os.getenv("YOUTUBE_PO_TOKEN") or "").strip()
    if not raw:
        return []
    tokens = [part.strip() for part in re.split(r"[,;]+", raw) if part.strip() and "+" in part]
    return tokens


def resolve_cookies_file() -> Optional[Path]:
    """Return an optional local Netscape cookies.txt path if configured or present in backend/."""
    env_val = (os.getenv("YOUTUBE_COOKIES_FILE") or "").strip()
    if env_val:
        p = Path(env_val)
        if not p.exists() or not p.is_file() or not os.access(p, os.R_OK) or p.stat().st_size == 0:
            logger.warning("Configured YOUTUBE_COOKIES_FILE is missing, empty, or unreadable.")
            raise YouTubeExtractionError(
                code="YOUTUBE_AUTH_REQUIRED",
                title="YouTube Authentication Configuration Error",
                message="Configured server YouTube authentication file is missing or unreadable.",
                status_code=500,
            )
        return p
    local_p = Path(__file__).resolve().parent / "cookies.txt"
    if local_p.exists() and local_p.is_file() and os.access(local_p, os.R_OK) and local_p.stat().st_size > 0:
        return local_p
    return None


def apply_optional_yt_cookies(ydl_opts: Dict[str, Any]) -> Dict[str, Any]:
    """Attach optional local-dev cookiefile or cookiesfrombrowser to yt-dlp options without exposing secrets."""
    cookies_file = resolve_cookies_file()
    if cookies_file:
        ydl_opts["cookiefile"] = str(cookies_file)
        return ydl_opts

    browser_spec = (os.getenv("YOUTUBE_COOKIES_FROM_BROWSER") or "").strip()
    if browser_spec:
        # Format: "brave" or "chrome:Profile 1"
        parts = [p.strip() for p in browser_spec.split(":", 1) if p.strip()]
        if parts:
            ydl_opts["cookiesfrombrowser"] = tuple(parts)
    return ydl_opts


def build_yt_dlp_base_opts(
    *,
    capture_logger: Optional[_YtdlpCaptureLogger] = None,
    include_cookies: bool = True,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build consistent yt-dlp options with JS runtime, optional PO Token, and optional cookies."""
    env_info = detect_yt_js_environment()
    opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": capture_logger is None,
        "socket_timeout": 20,
        "retries": 4,
        "fragment_retries": 4,
    }
    if capture_logger is not None:
        opts["logger"] = capture_logger
    if env_info.get("runtime") and env_info.get("runtime_path"):
        opts["js_runtimes"] = {env_info["runtime"]: {"path": env_info["runtime_path"]}}
    if env_info.get("remote_components"):
        opts["remote_components"] = {env_info["remote_components"]}

    po_tokens = resolve_optional_po_tokens()
    clients_raw = (os.getenv("YOUTUBE_PLAYER_CLIENTS") or "").strip()
    yt_args: Dict[str, Any] = {}
    if po_tokens:
        yt_args["po_token"] = po_tokens
    if clients_raw:
        clients = [c.strip() for c in clients_raw.split(",") if c.strip()]
        if clients:
            yt_args["player_client"] = clients
    if yt_args:
        opts["extractor_args"] = {"youtube": yt_args}

    if include_cookies:
        apply_optional_yt_cookies(opts)

    if extra:
        for k, v in extra.items():
            if k == "extractor_args" and isinstance(v, dict) and isinstance(opts.get("extractor_args"), dict):
                merged = {**opts["extractor_args"]}
                for ek, ev in v.items():
                    if ek in merged and isinstance(merged[ek], dict) and isinstance(ev, dict):
                        merged[ek] = {**merged[ek], **ev}
                    else:
                        merged[ek] = ev
                opts["extractor_args"] = merged
            else:
                opts[k] = v
    return {k: v for k, v in opts.items() if v is not None}


def classify_yt_error(exc: Exception, warnings: Optional[List[str]] = None) -> YouTubeExtractionError:
    """Classify raw yt-dlp/network errors into safe, actionable YouTubeExtractionError codes."""
    if isinstance(exc, YouTubeExtractionError):
        return exc

    combined = " ".join([str(exc or ""), *(warnings or [])]).lower()

    if ("confirm you" in combined and "not a bot" in combined) or "sign in to confirm you" in combined:
        return YouTubeExtractionError(
            code="YOUTUBE_BOT_VERIFICATION_REQUIRED",
            title="YouTube Verification Required",
            message=(
                "YouTube is currently preventing unauthenticated access to this video (bot verification required). "
                "Try another publicly accessible video or upload your own video."
            ),
            status_code=403,
        )
    if "po token" in combined or "gvs" in combined and "token" in combined or "potoken" in combined:
        return YouTubeExtractionError(
            code="YOUTUBE_PO_TOKEN_REQUIRED",
            title="YouTube PO Token Required",
            message=(
                "YouTube requested a Proof-of-Origin (PO) token for this stream. "
                "Try another publicly accessible video or upload your own video."
            ),
            status_code=403,
        )
    if "private video" in combined or "this video is private" in combined:
        return YouTubeExtractionError(
            code="YOUTUBE_PRIVATE_VIDEO",
            title="Private YouTube Video",
            message="This YouTube video is private and cannot be accessed.",
            status_code=403,
        )
    if (
        "members-only" in combined
        or "join this channel" in combined
        or "confirm your age" in combined
        or "age-restricted" in combined
        or "sign in to view" in combined
        or "login_required" in combined
    ):
        return YouTubeExtractionError(
            code="YOUTUBE_AUTH_REQUIRED",
            title="YouTube Sign-In Required",
            message="This YouTube video requires sign-in, membership, or age verification and cannot be accessed publicly.",
            status_code=403,
        )
    if (
        "not available in your country" in combined
        or "uploader has not made this video available" in combined
        or "geo-restricted" in combined
        or "blocked it in your country" in combined
    ):
        return YouTubeExtractionError(
            code="YOUTUBE_REGION_RESTRICTED",
            title="Region-Restricted Video",
            message="This YouTube video is restricted in the server's region and cannot be accessed.",
            status_code=403,
        )
    if (
        "video unavailable" in combined
        or "has been removed" in combined
        or "does not exist" in combined
        or "account associated with this video has been terminated" in combined
        or "copyright claim" in combined
    ):
        return YouTubeExtractionError(
            code="YOUTUBE_VIDEO_UNAVAILABLE",
            title="YouTube Video Unavailable",
            message="This YouTube video is unavailable or has been removed.",
            status_code=404,
        )
    if "http error 429" in combined or "too many requests" in combined or "rate limit" in combined:
        return YouTubeExtractionError(
            code="YOUTUBE_RATE_LIMITED",
            title="YouTube Rate Limited",
            message="YouTube temporarily rate-limited requests from this server. Please wait a moment and try again.",
            status_code=429,
        )
    if "http error 403" in combined or "403: forbidden" in combined:
        return YouTubeExtractionError(
            code="YOUTUBE_HTTP_403",
            title="YouTube Access Denied (403)",
            message="YouTube denied media stream access (HTTP 403) for this video. Try another public link or upload a clip.",
            status_code=403,
        )
    if any(
        tok in combined
        for tok in (
            "timed out",
            "timeout",
            "connection",
            "network",
            "name resolution",
            "temporary failure in name",
            "urlopen error",
            "ssl",
            "eof occurred",
            "remote end closed",
        )
    ):
        return YouTubeExtractionError(
            code="YOUTUBE_NETWORK_ERROR",
            title="YouTube Network Error",
            message="Temporary network failure while reaching YouTube. Please try again in a moment.",
            status_code=503,
        )
    return YouTubeExtractionError(
        code="YOUTUBE_EXTRACTION_FAILED",
        title="YouTube Extraction Failed",
        message="Could not extract this YouTube video right now. Please try another public URL or upload your own video.",
        status_code=422,
    )


def sanitize_yt_error(exc: Exception) -> str:
    """Convert raw yt-dlp/network errors into safe user-facing messages without CLI flags or cookie paths."""
    return classify_yt_error(exc).message


def _summarize_available_formats(info: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Inspect yt-dlp formats and return clean, deduplicated available resolution/audio options."""
    fmts = info.get("formats") or []
    best_by_height: Dict[int, Dict[str, Any]] = {}
    has_audio = False
    for f in fmts:
        vcodec = f.get("vcodec") or "none"
        acodec = f.get("acodec") or "none"
        if acodec != "none":
            has_audio = True
        h = f.get("height")
        if vcodec != "none" and h and int(h) >= 144:
            h_int = int(h)
            prev = best_by_height.get(h_int)
            fps = int(f.get("fps") or 0)
            if prev is None or fps > prev.get("fps", 0):
                best_by_height[h_int] = {
                    "height": h_int,
                    "fps": fps,
                    "ext": f.get("ext") or "mp4",
                    "has_audio": acodec != "none",
                }
    summary = [best_by_height[h] for h in sorted(best_by_height.keys(), reverse=True)]
    if has_audio:
        summary.append({"kind": "audio", "ext": "m4a"})
    return summary


def analyze_uploaded_video(
    video_id: str,
    title: str,
    duration: float,
    width: Optional[int],
    height: Optional[int],
    thumbnail_url: str,
    clip_length_pref: str = "60s",
    max_clips: int = 5,
    clip_order: str = "virality",
    topic_filter: Optional[str] = None,
) -> AnalyzeResponse:
    """Build AnalyzeResponse clips and metadata for a locally uploaded video file."""
    is_short = bool(width and height and int(height) > int(width) and duration <= 180.0)
    req = AnalyzeRequest(
        url=f"local://upload/{video_id}",
        clip_length_pref=clip_length_pref if clip_length_pref in ("60s", "auto", "short", "medium", "long") else "60s",
        max_clips=max(1, min(10, int(max_clips or 5))),
        clip_order=clip_order if clip_order in ("virality", "chronological", "sequential", "heatmap") else "virality",
        topic_filter=topic_filter,
    )
    segments: List[TranscriptSegment] = []
    heatmap: List[HeatmapPoint] = []

    if is_short and duration > 1.0:
        full_end = round(duration, 2)
        full_title = (title or "Uploaded Vertical Short")[:64]
        hook_line = full_title[:54]
        clips = [
            ClipCandidate(
                id="clip_1",
                title=full_title,
                hook_line=hook_line,
                start=0.0,
                end=full_end,
                duration=full_end,
                virality_score=90,
                breakdown=ViralityBreakdown(hook=88, flow=92, engagement=90, trend=88),
                reason="Uploaded vertical video kept at its full original duration (no auto-trimming).",
                tags=["Uploaded Video", "Full Short"],
                transcript=[],
                heatmap_peak=0.0,
                social_kit=_build_social_kit(full_title, hook_line, full_title, topic_filter),
            )
        ]
        analysis_mode = "full-short"
    elif req.clip_order == "sequential":
        clips = _sequential_divide_clips(segments, heatmap, duration, req)
        analysis_mode = "sequential-split"
    else:
        clips = _heuristic_score_clips(segments, heatmap, duration, req)
        clips = _apply_clip_order(clips, req.clip_order)
        analysis_mode = "upload-smart-split"

    return AnalyzeResponse(
        video_id=video_id,
        youtube_url=f"local://upload/{video_id}",
        title=title or "Uploaded Video",
        channel="Uploaded File",
        duration=duration,
        thumbnail=thumbnail_url,
        license="Uploaded Media (User Owned / Authorized)",
        is_creative_commons=True,
        source_language="en",
        available_languages=SUPPORTED_CAPTION_LANGUAGES,
        analysis_mode=analysis_mode,
        has_transcript=False,
        has_heatmap=False,
        heatmap=[],
        clips=clips,
        notice="Video uploaded directly! Trim timestamps, add custom captions, hook banners, zoom/pan, and export in 4K.",
        is_short=is_short,
        source_width=width,
        source_height=height,
    )


async def analyze_youtube_video(req: AnalyzeRequest) -> AnalyzeResponse:
    video_id, canonical_url = validate_youtube_url(req.url)

    cache_key = make_cache_key(
        "analyze",
        video_id,
        req.clip_length_pref,
        req.max_clips,
        req.clip_order,
        (req.topic_filter or "").strip().lower(),
        req.ai_provider,
    )
    if not req.api_key:
        cached = cache_get_json(cache_key)
        if cached and not cached.get("error_code"):
            res_cached = AnalyzeResponse(**cached)
            if "/shorts/" in req.url.lower():
                res_cached.is_short = True
            stale_trimmed_short = (
                res_cached.is_short
                and res_cached.duration > 1.0
                and (
                    len(res_cached.clips) != 1
                    or res_cached.clips[0].start > 0.1
                    or abs(res_cached.clips[0].end - res_cached.duration) > 0.5
                )
            )
            if not stale_trimmed_short:
                return res_cached

    # Singleflight deduplication so simultaneous identical requests do not hammer YouTube
    loop = asyncio.get_running_loop()
    created_future = False
    with _ANALYZE_LOCK:
        fut = _INFLIGHT_ANALYZE.get(cache_key)
        if fut is None and not req.api_key:
            fut = loop.create_future()
            _INFLIGHT_ANALYZE[cache_key] = fut
            created_future = True

    if fut is not None and not created_future:
        return await asyncio.shield(fut)

    try:
        result = await _analyze_youtube_video_impl(req, video_id, canonical_url, cache_key)
        if fut is not None and not fut.done():
            fut.set_result(result)
        return result
    except Exception as exc:
        if fut is not None and not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        if created_future:
            with _ANALYZE_LOCK:
                if _INFLIGHT_ANALYZE.get(cache_key) is fut:
                    _INFLIGHT_ANALYZE.pop(cache_key, None)


def _extract_youtube_info_sync(canonical_url: str, video_id: str) -> Dict[str, Any]:
    """Run yt-dlp metadata/subtitle extraction with captured diagnostics and safe client fallback."""
    attempt_extras: List[Dict[str, Any]] = [
        {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitlesformat": "json3/vtt/best",
        },
        {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitlesformat": "json3/vtt/best",
            "extractor_args": {"youtube": {"player_client": ["tv", "mweb", "android_vr"]}},
        },
    ]

    last_err: Optional[YouTubeExtractionError] = None
    non_retryable = {
        "YOUTUBE_BOT_VERIFICATION_REQUIRED",
        "YOUTUBE_PRIVATE_VIDEO",
        "YOUTUBE_VIDEO_UNAVAILABLE",
        "YOUTUBE_REGION_RESTRICTED",
        "YOUTUBE_RATE_LIMITED",
    }

    for idx, extra in enumerate(attempt_extras):
        cap = _YtdlpCaptureLogger()
        opts = build_yt_dlp_base_opts(capture_logger=cap, extra=extra)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(canonical_url, download=False)
            if info:
                return info
        except YouTubeExtractionError:
            raise
        except Exception as exc:
            classified = classify_yt_error(exc, cap.warnings + cap.errors)
            last_err = classified
            logger.warning(
                "YouTube analysis attempt %d failed for video_id=%s code=%s (%s)",
                idx + 1,
                video_id,
                classified.code,
                type(exc).__name__,
            )
            if classified.code in non_retryable:
                raise classified from exc

    if last_err:
        raise last_err
    raise YouTubeExtractionError(
        code="YOUTUBE_EXTRACTION_FAILED",
        title="YouTube Extraction Failed",
        message="Could not extract metadata for this YouTube video.",
        status_code=422,
    )


async def _analyze_youtube_video_impl(
    req: AnalyzeRequest, video_id: str, canonical_url: str, cache_key: str
) -> AnalyzeResponse:
    worker_url = (os.getenv("YOUTUBE_FETCH_WORKER_URL") or "").strip().rstrip("/")
    worker_token = (os.getenv("YOUTUBE_FETCH_WORKER_TOKEN") or "").strip()
    if worker_url and worker_token and not req.api_key:
        async with _get_extract_semaphore():
            try:
                async with httpx.AsyncClient(timeout=35.0) as client:
                    wr = await client.post(
                        f"{worker_url}/worker/analyze",
                        headers={"Authorization": f"Bearer {worker_token}"},
                        json=req.model_dump(),
                    )
                if wr.status_code == 200:
                    data = wr.json()
                    res_w = AnalyzeResponse(**data)
                    cache_set_json(cache_key, res_w.model_dump(), ttl_seconds=21600)
                    return res_w
                err_body = wr.json() if wr.headers.get("content-type", "").startswith("application/json") else {}
                raise YouTubeExtractionError(
                    code=err_body.get("error_code") or "YOUTUBE_EXTRACTION_FAILED",
                    title=err_body.get("title") or "YouTube Extraction Failed",
                    message=err_body.get("detail") or "Could not extract this YouTube video from the fetch worker.",
                    status_code=wr.status_code if wr.status_code in (403, 404, 422, 429, 503) else 422,
                )
            except YouTubeExtractionError:
                raise
            except Exception as exc:
                logger.warning("Fetch worker request failed for video_id=%s: %s", video_id, type(exc).__name__)
                raise YouTubeExtractionError(
                    code="YOUTUBE_NETWORK_ERROR",
                    title="Fetch Worker Unavailable",
                    message="Could not reach the dedicated fetch worker right now. Try again or upload your own video.",
                    status_code=503,
                ) from exc

    loop = asyncio.get_running_loop()
    async with _get_extract_semaphore():
        info = await loop.run_in_executor(None, _extract_youtube_info_sync, canonical_url, video_id)
    available_formats = _summarize_available_formats(info)

    title = info.get("title") or "Untitled YouTube Video"
    channel = info.get("channel") or info.get("uploader") or "YouTube Creator"
    duration = float(info.get("duration") or 0.0)
    src_w = info.get("width")
    src_h = info.get("height")
    is_short = ("/shorts/" in req.url.lower()) or bool(src_w and src_h and int(src_h) > int(src_w))
    thumbnail = info.get("thumbnail") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    raw_license = info.get("license") or "Standard YouTube License"
    is_cc = "creative commons" in raw_license.lower()
    available_languages = _collect_available_languages(info)

    raw_heatmap = info.get("heatmap") or []
    heatmap = [
        HeatmapPoint(
            start_time=float(pt.get("start_time", 0.0)),
            end_time=float(pt.get("end_time", 0.0)),
            value=float(pt.get("value", 0.0)),
        )
        for pt in raw_heatmap
    ]

    sub_url, sub_ext, source_lang = _pick_subtitle_track(info)
    segments: List[TranscriptSegment] = []
    if sub_url:
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                r = await client.get(sub_url)
                r.raise_for_status()
                if sub_ext == "json3":
                    segments = _parse_json3(r.text)
                else:
                    segments = _parse_vtt(r.text)
        except Exception:
            segments = []

    notice: Optional[str] = None
    analysis_mode = "heuristic+heatmap"
    clips: List[ClipCandidate] = []

    gemini_key = (req.api_key if req.ai_provider in ("auto", "gemini") else None) or os.getenv("GEMINI_API_KEY")
    openai_key = (req.api_key if req.ai_provider in ("auto", "openai") else None) or os.getenv("OPENAI_API_KEY")

    # Detect key type automatically when ai_provider == "auto" and user passed api_key
    chosen_provider = None
    chosen_key = None
    if req.ai_provider == "gemini" and gemini_key:
        chosen_provider, chosen_key = "gemini", gemini_key
    elif req.ai_provider == "openai" and openai_key:
        chosen_provider, chosen_key = "openai", openai_key
    elif req.ai_provider == "auto":
        if req.api_key:
            if req.api_key.startswith("sk-"):
                chosen_provider, chosen_key = "openai", req.api_key
            else:
                chosen_provider, chosen_key = "gemini", req.api_key
        elif gemini_key:
            chosen_provider, chosen_key = "gemini", gemini_key
        elif openai_key:
            chosen_provider, chosen_key = "openai", openai_key

    if is_short and duration > 1.0:
        full_end = round(duration, 2)
        full_transcript = _slice_transcript(segments, 0.0, duration)
        full_text = " ".join(seg.text for seg in full_transcript)
        full_title = (title or "Original YouTube Short")[:64]
        hook_line = (full_transcript[0].text[:54] if full_transcript else "Watch This Short")
        clips = [
            ClipCandidate(
                id="clip_1",
                title=full_title,
                hook_line=hook_line,
                start=0.0,
                end=full_end,
                duration=full_end,
                virality_score=90,
                breakdown=ViralityBreakdown(hook=88, flow=92, engagement=90, trend=88),
                reason="YouTube Short kept at its full original duration (no auto-trimming).",
                tags=["Original Duration", "Full Short"],
                transcript=full_transcript,
                heatmap_peak=_heatmap_score_for_window(heatmap, 0.0, full_end),
                social_kit=_build_social_kit(full_title, hook_line, full_text or full_title, req.topic_filter),
            )
        ]
        analysis_mode = "full-short"
    elif req.clip_order == "sequential":
        clips = _sequential_divide_clips(segments, heatmap, duration, req)
        analysis_mode = "sequential-split"
    else:
        if chosen_provider and chosen_key and segments:
            try:
                clips, analysis_mode = await _ai_rank_clips(
                    segments, heatmap, duration, req, chosen_provider, chosen_key
                )
            except Exception as exc:
                notice = f"AI ranking fell back to local heuristic+heatmap engine ({exc})."
                clips = []

        if not clips:
            clips = _heuristic_score_clips(segments, heatmap, duration, req)
            analysis_mode = "heuristic+heatmap"

        clips = _apply_clip_order(clips, req.clip_order)

    if not segments and not notice:
        notice = "This video has no YouTube captions/subtitles; clips were selected from replay heatmap/segments and you can add custom captions."

    res = AnalyzeResponse(
        video_id=video_id,
        youtube_url=canonical_url,
        title=title,
        channel=channel,
        duration=duration,
        thumbnail=thumbnail,
        license=raw_license,
        is_creative_commons=is_cc,
        source_language=source_lang.split("-")[0] if source_lang else "en",
        available_languages=available_languages,
        analysis_mode=analysis_mode,
        has_transcript=bool(segments),
        has_heatmap=bool(heatmap),
        heatmap=heatmap,
        clips=clips,
        notice=notice,
        is_short=is_short,
        source_width=int(src_w) if src_w else None,
        source_height=int(src_h) if src_h else None,
        available_formats=available_formats,
    )
    if not req.api_key:
        cache_set_json(cache_key, res.model_dump(), ttl_seconds=21600)
    return res


def _align_translated_words(text: str, start: float, end: float) -> List[WordTimestamp]:
    tokens = [t for t in text.strip().split() if t]
    if not tokens:
        return []
    total_dur = max(0.2, end - start)
    weights = [max(1, len(tok)) for tok in tokens]
    total_w = sum(weights)
    words: List[WordTimestamp] = []
    cur = start
    for tok, w in zip(tokens, weights):
        dur = total_dur * (w / total_w)
        nxt = min(end, cur + dur)
        words.append(WordTimestamp(word=tok, start=round(cur, 3), end=round(max(cur + 0.08, nxt), 3)))
        cur = nxt
    return words


async def translate_transcript_segments(req: TranslateCaptionsRequest) -> TranslateCaptionsResponse:
    if not req.segments:
        return TranslateCaptionsResponse(target_lang=req.target_lang, bilingual=req.bilingual, segments=[])

    # Use original source line if already preserved in secondary_text, else current text
    source_texts = [(seg.secondary_text or seg.text).strip() for seg in req.segments]
    tx_cache_key = make_cache_key("tx", req.target_lang, source_texts)
    cached_tx = cache_get_json(tx_cache_key) if not req.api_key else None
    translated_texts: Optional[List[str]] = cached_tx

    gemini_key = (req.api_key if req.ai_provider in ("auto", "gemini") else None) or os.getenv("GEMINI_API_KEY")
    openai_key = (req.api_key if req.ai_provider in ("auto", "openai") else None) or os.getenv("OPENAI_API_KEY")

    provider = None
    key = None
    if req.ai_provider == "gemini" and gemini_key:
        provider, key = "gemini", gemini_key
    elif req.ai_provider == "openai" and openai_key:
        provider, key = "openai", openai_key
    elif req.ai_provider == "auto":
        if req.api_key:
            provider, key = ("openai", req.api_key) if req.api_key.startswith("sk-") else ("gemini", req.api_key)
        elif gemini_key:
            provider, key = "gemini", gemini_key
        elif openai_key:
            provider, key = "openai", openai_key

    if provider and key:
        try:
            prompt = (
                f"Translate each line below naturally for short-form video captions into language code '{req.target_lang}'. "
                f"Keep each line concise and punchy. Return ONLY a JSON object {{\"lines\": [...]}} with exactly {len(source_texts)} strings.\n\n"
                + json.dumps(source_texts, ensure_ascii=False)
            )
            async with httpx.AsyncClient(timeout=30.0) as client:
                if provider == "gemini":
                    ep = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
                    r = await client.post(
                        ep,
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
                        },
                    )
                    r.raise_for_status()
                    parsed = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                else:
                    r = await client.post(
                        "https://api.openai.com/v1/chat/completions",
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": "gpt-4o-mini",
                            "response_format": {"type": "json_object"},
                            "temperature": 0.2,
                            "messages": [{"role": "user", "content": prompt}],
                        },
                    )
                    r.raise_for_status()
                    parsed = json.loads(r.json()["choices"][0]["message"]["content"])
                lines = parsed.get("lines") or []
                if len(lines) == len(source_texts):
                    translated_texts = [str(x).strip() for x in lines]
        except Exception:
            translated_texts = None

    if translated_texts is None:
        async with httpx.AsyncClient(timeout=20.0) as client:
            async def _tx_one(txt: str) -> str:
                if not txt:
                    return txt
                r = await client.get(
                    "https://translate.googleapis.com/translate_a/single",
                    params={"client": "gtx", "sl": "auto", "tl": req.target_lang, "dt": "t", "q": txt},
                )
                r.raise_for_status()
                chunks = r.json()[0] or []
                return "".join(part[0] for part in chunks if part and part[0]).strip()

            import asyncio
            translated_texts = list(await asyncio.gather(*[_tx_one(t) for t in source_texts]))

    if translated_texts and not req.api_key:
        cache_set_json(tx_cache_key, translated_texts, ttl_seconds=86400)

    out_segments: List[TranscriptSegment] = []
    for seg, orig, tx in zip(req.segments, source_texts, translated_texts):
        final_text = tx or orig
        out_segments.append(
            TranscriptSegment(
                start=seg.start,
                end=seg.end,
                text=final_text,
                secondary_text=orig if orig != final_text else seg.secondary_text,
                words=_align_translated_words(final_text, seg.start, seg.end),
            )
        )

    return TranslateCaptionsResponse(
        target_lang=req.target_lang,
        bilingual=req.bilingual,
        segments=out_segments,
    )
