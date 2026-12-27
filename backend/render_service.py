import asyncio
import os
import re
import shutil
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import imageio_ffmpeg
import yt_dlp

from models import (
    BatchRenderRequest,
    CaptionStyle,
    JobStatusResponse,
    PreviewRequest,
    RenderRequest,
    TranscriptSegment,
    WordTimestamp,
)

from cache_service import cache_get_json, cache_set_json, make_cache_key
from db_service import save_clip_metadata_sync
from storage_service import upload_file_to_r2

BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"
CACHE_DIR = BASE_DIR / "cache"
CLIPS_DIR = CACHE_DIR / "clips"
RENDERS_DIR = CACHE_DIR / "renders"
THUMBS_DIR = CACHE_DIR / "thumbs"
WORK_DIR = CACHE_DIR / "work"
AUDIO_DIR = CACHE_DIR / "audio"

for d in (BIN_DIR, CACHE_DIR, CLIPS_DIR, RENDERS_DIR, THUMBS_DIR, WORK_DIR, AUDIO_DIR):
    d.mkdir(parents=True, exist_ok=True)

_RAW_FFMPEG = Path(imageio_ffmpeg.get_ffmpeg_exe())
_FFMPEG_BIN = BIN_DIR / "ffmpeg.exe"
if not _FFMPEG_BIN.exists() or _FFMPEG_BIN.stat().st_size != _RAW_FFMPEG.stat().st_size:
    shutil.copy2(_RAW_FFMPEG, _FFMPEG_BIN)

FFMPEG_EXE = str(_FFMPEG_BIN)
os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")

JOBS: Dict[str, JobStatusResponse] = {}
RENDER_EXECUTOR = ThreadPoolExecutor(max_workers=2)
_LOCKS_MUTEX = threading.Lock()
_DOWNLOAD_LOCKS: Dict[str, threading.Lock] = {}
_CACHED_HW_ENCODER: Optional[str] = None


def _detect_hw_encoder() -> str:
    """Probe available hardware H.264 encoders once and fall back to libx264."""
    global _CACHED_HW_ENCODER
    if _CACHED_HW_ENCODER is not None:
        return _CACHED_HW_ENCODER
    with _LOCKS_MUTEX:
        if _CACHED_HW_ENCODER is not None:
            return _CACHED_HW_ENCODER
        for enc in ("h264_nvenc", "h264_amf", "h264_qsv"):
            try:
                res = subprocess.run(
                    [
                        FFMPEG_EXE, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=c=black:s=1080x1920:d=0.1",
                        "-pix_fmt", "yuv420p", "-c:v", enc, "-f", "null", "-",
                    ],
                    capture_output=True,
                    timeout=8,
                )
                if res.returncode == 0:
                    _CACHED_HW_ENCODER = enc
                    return enc
            except Exception:
                continue
        _CACHED_HW_ENCODER = "libx264"
        return _CACHED_HW_ENCODER


def _video_encode_args(encoder: str, is_4k: bool) -> List[str]:
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "21", "-pix_fmt", "yuv420p"]
    if encoder == "h264_amf":
        return [
            "-c:v", "h264_amf",
            "-usage", "transcoding",
            "-quality", "speed",
            "-rc", "cqp",
            "-qp_i", "21",
            "-qp_p", "22",
            "-pix_fmt", "yuv420p",
        ]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "21", "-pix_fmt", "yuv420p"]
    return [
        "-c:v", "libx264",
        "-preset", "superfast" if is_4k else "veryfast",
        "-crf", "21",
        "-profile:v", "high",
        "-level", "5.1" if is_4k else "4.2",
        "-pix_fmt", "yuv420p",
    ]


def _get_lock(key: str) -> threading.Lock:
    with _LOCKS_MUTEX:
        if key not in _DOWNLOAD_LOCKS:
            _DOWNLOAD_LOCKS[key] = threading.Lock()
        return _DOWNLOAD_LOCKS[key]

POWER_WORDS = {
    "why", "how", "secret", "truth", "never", "always", "stop", "mistake",
    "nobody", "everyone", "actually", "literally", "crazy", "insane",
    "biggest", "worst", "best", "first", "only", "million", "billion",
    "free", "hack", "trick", "rule", "reason", "warning", "exposed",
    "money", "brain", "viral", "ai", "future", "wrong", "fact", "proven",
    "instant", "dangerous", "powerful", "guarantee", "shocked", "zero",
}


def _is_power_word(word: str) -> bool:
    cleaned = re.sub(r"[^A-Za-z0-9%$]", "", word).lower()
    if not cleaned:
        return False
    if cleaned in POWER_WORDS:
        return True
    if any(ch.isdigit() for ch in cleaned) or "%" in word or "$" in word:
        return True
    return False


def _pick_font_for_language(language: str, default_font: str) -> str:
    lang = (language or "en").lower()
    base = lang.split("-")[0]
    if base in ("hi", "bn", "ta", "te", "ur"):
        return "Nirmala UI"
    if base == "zh":
        return "Microsoft YaHei"
    if base == "ja":
        return "Yu Gothic"
    if base == "ko":
        return "Malgun Gothic"
    if base == "ar":
        return "Tahoma"
    return default_font


def _hex_to_ass_color(hex_color: str, alpha: str = "00") -> str:
    h = hex_color.strip().lstrip("#")
    if len(h) != 6 or not re.fullmatch(r"[0-9A-Fa-f]{6}", h):
        h = "FFFFFF"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha.upper()}{b.upper()}{g.upper()}{r.upper()}"


def _format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = seconds % 60
    cs = int(round((secs - int(secs)) * 100))
    if cs >= 100:
        secs += 1
        cs = 0
    return f"{hrs}:{mins:02d}:{int(secs):02d}.{cs:02d}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _build_word_stream(
    transcript: List[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    uppercase: bool,
    speed: float = 1.0,
) -> List[WordTimestamp]:
    words: List[WordTimestamp] = []
    for seg in transcript:
        if seg.words:
            for w in seg.words:
                if w.end < clip_start - 0.1 or w.start > clip_end + 0.1:
                    continue
                ws = max(0.0, w.start - clip_start) / speed
                we = max(ws + 0.08, min(clip_end - clip_start, w.end - clip_start) / speed)
                txt = w.word.strip()
                if not txt:
                    continue
                words.append(WordTimestamp(word=txt.upper() if uppercase else txt, start=ws, end=we))
        else:
            raw_tokens = seg.text.strip().split()
            if not raw_tokens:
                continue
            s_rel = max(0.0, seg.start - clip_start) / speed
            e_rel = max(s_rel + 0.2, min(clip_end - clip_start, seg.end - clip_start) / speed)
            step = (e_rel - s_rel) / len(raw_tokens)
            for idx, tok in enumerate(raw_tokens):
                ws = s_rel + idx * step
                we = max(ws + 0.08, s_rel + (idx + 1) * step)
                words.append(WordTimestamp(word=tok.upper() if uppercase else tok, start=ws, end=we))
    words.sort(key=lambda x: x.start)
    return words


def generate_ass_subtitles(
    transcript: List[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    style: CaptionStyle,
    out_path: Path,
    pacing_speed: float = 1.0,
    retention_bar: str = "none",
) -> None:
    preset = style.preset
    primary_ass = _hex_to_ass_color(style.primary_color)
    highlight_ass = _hex_to_ass_color(style.highlight_color)
    power_ass = _hex_to_ass_color(style.power_word_color)

    align = {"bottom": 2, "center": 5, "top": 8}.get(style.position, 2)
    margin_v = {"bottom": 265, "center": 0, "top": 220}.get(style.position, 265)

    font_name = "Arial"
    outline = 5
    shadow = 2
    border_style = 1
    back_color = "&H80000000"
    outline_color = "&H00000000"
    bold = -1
    pop_scale = 114

    if preset == "hormozi_pop":
        font_name = "Impact"
        outline = 6
        shadow = 3
        pop_scale = 118
    elif preset == "minimal_clean":
        font_name = "Segoe UI"
        outline = 2
        shadow = 0
        border_style = 3
        back_color = "&H78000000"
        pop_scale = 104
    elif preset == "neon_cyber":
        font_name = "Arial"
        outline = 4
        shadow = 0
        outline_color = _hex_to_ass_color(style.highlight_color, "40")
        pop_scale = 112
    elif preset == "mrbeast_impact":
        font_name = "Impact"
        outline = 7
        shadow = 4
        pop_scale = 120

    font_name = _pick_font_for_language(style.language, font_name)
    bilingual_margin_v = max(120, margin_v - 95) if style.position == "bottom" else margin_v + 120

    def _ass_pos_metrics(pos_key: str) -> tuple[int, int]:
        return {
            "top_left": (7, 52),
            "top_center": (8, 52),
            "top_right": (9, 52),
            "center": (5, 0),
            "bottom_left": (1, 64),
            "bottom_center": (2, 64),
            "bottom_right": (3, 64),
        }.get(pos_key, (2, 64))

    # Hook Banner styling
    hb_align, hb_mv = {"top": (8, 145), "center": (5, 0), "bottom": (2, 180)}.get(style.hook_banner_position, (8, 145))
    hb_size = max(24, int(round(44 * max(0.6, min(1.6, float(style.hook_banner_scale or 1.0))))))
    hb_fg = _hex_to_ass_color(style.hook_banner_color)
    hb_bg = _hex_to_ass_color(style.hook_banner_bg, "05")
    if style.hook_banner_style == "dark_glass":
        hb_style_line = f"Style: HookBanner,Segoe UI,{hb_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H99111111,-1,0,0,0,100,100,0,0,3,18,0,{hb_align},80,80,{hb_mv},1"
    elif style.hook_banner_style == "accent_pill":
        hb_style_line = f"Style: HookBanner,Segoe UI,{hb_size},&H00FFFFFF,&H00FFFFFF,&H00000000,{_hex_to_ass_color('#FF4500', '08')},-1,0,0,0,100,100,0,0,3,18,0,{hb_align},80,80,{hb_mv},1"
    elif style.hook_banner_style == "bold_outline":
        hb_style_line = f"Style: HookBanner,Segoe UI,{hb_size},{hb_fg},{hb_fg},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,5,2,{hb_align},80,80,{hb_mv},1"
    else:
        hb_style_line = f"Style: HookBanner,Segoe UI,{hb_size},{hb_fg},{hb_fg},{hb_bg},{hb_bg},-1,0,0,0,100,100,0,0,3,18,0,{hb_align},80,80,{hb_mv},1"

    # Creator Handle styling
    wm_align, wm_mv = _ass_pos_metrics(style.watermark_position)
    wm_size = max(18, int(round(32 * max(0.6, min(2.0, float(style.watermark_scale or 1.0))))))
    if style.watermark_style == "pill":
        wm_col = _hex_to_ass_color(style.watermark_color, "05")
        wm_style_line = f"Style: Watermark,Segoe UI,{wm_size},{wm_col},{wm_col},&H00000000,&H99111111,-1,0,0,0,100,100,0,0,3,12,0,{wm_align},56,56,{wm_mv},1"
    elif style.watermark_style == "neon":
        wm_col = _hex_to_ass_color(style.watermark_color, "00")
        wm_glow = _hex_to_ass_color("#FF4500", "20")
        wm_style_line = f"Style: Watermark,Segoe UI,{wm_size},{wm_col},{wm_col},{wm_glow},&H00000000,-1,0,0,0,100,100,0,0,1,4,0,{wm_align},56,56,{wm_mv},1"
    elif style.watermark_style == "bold_outline":
        wm_col = _hex_to_ass_color(style.watermark_color, "00")
        wm_style_line = f"Style: Watermark,Segoe UI,{wm_size},{wm_col},{wm_col},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,5,2,{wm_align},56,56,{wm_mv},1"
    else:
        wm_col = _hex_to_ass_color(style.watermark_color, "40")
        wm_style_line = f"Style: Watermark,Segoe UI,{wm_size},{wm_col},{wm_col},&H80000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,1,{wm_align},56,56,{wm_mv},1"

    # Permanent Watermark ("Made with ShortCraft") styling
    pw_align, pw_mv = _ass_pos_metrics(style.perm_watermark_position)
    pw_size = max(16, int(round(30 * max(0.6, min(2.0, float(style.perm_watermark_scale or 1.0))))))
    if style.perm_watermark_style == "minimal":
        pw_style_line = f"Style: PermanentWatermark,Segoe UI,{pw_size},&H30FFFFFF,&H30FFFFFF,&H80000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,1,{pw_align},44,44,{pw_mv},1"
    elif style.perm_watermark_style == "outline":
        pw_style_line = f"Style: PermanentWatermark,Segoe UI,{pw_size},&H10FFFFFF,&H10FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,{pw_align},44,44,{pw_mv},1"
    elif style.perm_watermark_style == "accent":
        pw_style_line = f"Style: PermanentWatermark,Segoe UI,{pw_size},&H00FFFFFF,&H00FFFFFF,&H00000000,{_hex_to_ass_color('#FF4500', '18')},-1,0,0,0,100,100,0,0,3,10,0,{pw_align},44,44,{pw_mv},1"
    else:
        pw_style_line = f"Style: PermanentWatermark,Segoe UI,{pw_size},&H20FFFFFF,&H20FFFFFF,&H00000000,&H99000000,-1,0,0,0,100,100,0,0,3,10,0,{pw_align},44,44,{pw_mv},1"

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{style.font_size},{primary_ass},{highlight_ass},{outline_color},{back_color},{bold},0,0,0,100,100,0,0,{border_style},{outline},{shadow},{align},70,70,{margin_v},1
Style: BilingualSub,Segoe UI,34,&H00E2E8F0,&H00E2E8F0,&H00000000,&H88000000,0,0,0,0,100,100,0,0,3,8,0,{align},80,80,{bilingual_margin_v},1
{hb_style_line}
{wm_style_line}
{pw_style_line}
Style: Credit,Segoe UI,28,&H30FFFFFF,&H30FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,3,10,0,7,44,44,44,1
Style: RetBar,Arial,20,{highlight_ass},{highlight_ass},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events: List[str] = []
    clip_dur = max(1.0, (clip_end - clip_start) / pacing_speed)

    if retention_bar in ("top", "bottom"):
        bar_y = 0 if retention_bar == "top" else 1912
        dur_ms = max(100, int(round(clip_dur * 1000)))
        events.append(
            f"Dialogue: 5,0:00:00.00,{_format_ass_time(clip_dur)},RetBar,,0,0,0,,{{\\an7\\bord0\\shad0\\p1\\move(-1080,{bar_y},0,{bar_y},0,{dur_ms})}}m 0 0 l 1080 0 1080 8 0 8{{\\p0}}"
        )

    if style.show_hook_banner and style.hook_banner_text and style.hook_banner_text.strip():
        banner_txt = _ass_escape(style.hook_banner_text.strip())
        events.append(
            f"Dialogue: 2,0:00:00.00,{_format_ass_time(clip_dur)},HookBanner,,0,0,0,,{banner_txt}"
        )

    if style.watermark_text and style.watermark_text.strip():
        wm_txt = _ass_escape(style.watermark_text.strip())
        events.append(
            f"Dialogue: 2,0:00:00.00,{_format_ass_time(clip_dur)},Watermark,,0,0,0,,{wm_txt}"
        )

    if style.permanent_watermark_text and style.permanent_watermark_text.strip():
        pwm_txt = _ass_escape(style.permanent_watermark_text.strip())
        events.append(
            f"Dialogue: 3,0:00:00.00,{_format_ass_time(clip_dur)},PermanentWatermark,,0,0,0,,{pwm_txt}"
        )

    if style.credit_text and style.credit_text.strip():
        cr_txt = _ass_escape(style.credit_text.strip())
        events.append(
            f"Dialogue: 2,0:00:00.00,{_format_ass_time(clip_dur)},Credit,,0,0,0,,{cr_txt}"
        )

    if preset != "none":
        words = _build_word_stream(transcript, clip_start, clip_end, style.uppercase, pacing_speed)
        chunk_size = max(1, min(6, style.words_per_line))
        chunks: List[List[WordTimestamp]] = []
        cur: List[WordTimestamp] = []
        for w in words:
            if cur and (len(cur) >= chunk_size or (w.start - cur[-1].end) > 0.7):
                chunks.append(cur)
                cur = []
            cur.append(w)
        if cur:
            chunks.append(cur)

        for chunk in chunks:
            chunk_end = chunk[-1].end
            for active_idx, w in enumerate(chunk):
                seg_s = w.start
                seg_e = chunk[active_idx + 1].start if active_idx + 1 < len(chunk) else chunk_end
                if seg_e <= seg_s:
                    seg_e = seg_s + 0.12
                parts = []
                for idx, cw in enumerate(chunk):
                    escaped = _ass_escape(cw.word)
                    if idx == active_idx:
                        parts.append(
                            f"{{\\c{highlight_ass}\\fscx{pop_scale}\\fscy{pop_scale}}}{escaped}{{\\c{primary_ass}\\fscx100\\fscy100}}"
                        )
                    elif style.power_word_highlight and _is_power_word(cw.word):
                        parts.append(f"{{\\c{power_ass}}}{escaped}{{\\c{primary_ass}}}")
                    else:
                        parts.append(escaped)
                line_text = " ".join(parts)
                events.append(
                    f"Dialogue: 1,{_format_ass_time(seg_s)},{_format_ass_time(seg_e)},Default,,0,0,0,,{line_text}"
                )

        if style.bilingual:
            for seg in transcript:
                sec = (seg.secondary_text or "").strip()
                if not sec:
                    continue
                s_rel = max(0.0, seg.start - clip_start) / pacing_speed
                e_rel = max(s_rel + 0.25, min(clip_end - clip_start, seg.end - clip_start) / pacing_speed)
                events.append(
                    f"Dialogue: 0,{_format_ass_time(s_rel)},{_format_ass_time(e_rel)},BilingualSub,,0,0,0,,{_ass_escape(sec)}"
                )

    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def _has_audio_stream(src_path: Path) -> bool:
    proc = subprocess.run([FFMPEG_EXE, "-i", str(src_path)], capture_output=True, text=True)
    return "Audio:" in (proc.stderr or "")


def _base_ydl_opts() -> dict:
    from youtube_service import build_yt_dlp_base_opts

    return build_yt_dlp_base_opts(
        extra={
            "ffmpeg_location": str(BIN_DIR),
            "merge_output_format": "mp4",
            "overwrites": True,
            "retries": 5,
            "fragment_retries": 5,
            "concurrent_fragment_downloads": 4,
        }
    )


_INFLIGHT_PREVIEWS: Dict[str, asyncio.Task] = {}


def ingest_uploaded_video_sync(orig_filename: str, content: bytes) -> Dict[str, Any]:
    """Save/normalize an uploaded video file to CLIPS_DIR/{video_id}_full.mp4 and extract metadata + thumb."""
    ext = Path(orig_filename or "upload.mp4").suffix.lower()
    if ext not in (".mp4", ".mov", ".webm", ".mkv", ".m4v"):
        raise ValueError("Unsupported video format. Upload an MP4, MOV, WebM, or MKV file.")
    if not content or len(content) < 1024:
        raise ValueError("Uploaded video file is empty or too small.")
    max_bytes = 500 * 1024 * 1024
    if len(content) > max_bytes:
        raise ValueError("Uploaded video exceeds the 500 MB limit.")

    video_id = f"up_{uuid.uuid4().hex[:10]}"
    raw_path = CLIPS_DIR / f".raw_{video_id}{ext}"
    full_path = CLIPS_DIR / f"{video_id}_full.mp4"
    thumb_path = THUMBS_DIR / f"{video_id}_thumb.jpg"

    raw_path.write_bytes(content)
    try:
        if ext == ".mp4":
            raw_path.replace(full_path)
        else:
            proc = subprocess.run(
                [
                    FFMPEG_EXE, "-y", "-i", str(raw_path),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart", str(full_path),
                ],
                capture_output=True, text=True, timeout=240,
            )
            if proc.returncode != 0 or not full_path.exists() or full_path.stat().st_size < 1024:
                raise ValueError("Could not process that uploaded video file. Please try an MP4 file.")
    finally:
        raw_path.unlink(missing_ok=True)

    probe = subprocess.run([FFMPEG_EXE, "-i", str(full_path)], capture_output=True, text=True, timeout=20)
    stderr = probe.stderr or ""
    duration = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m_dur:
        duration = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))
    width: Optional[int] = None
    height: Optional[int] = None
    m_dim = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})(?:\s|,|\[)", stderr)
    if m_dim:
        width = int(m_dim.group(1))
        height = int(m_dim.group(2))
    if duration < 1.0:
        full_path.unlink(missing_ok=True)
        raise ValueError("Uploaded video is too short (must be at least 1 second).")

    seek_t = min(1.0, max(0.0, duration * 0.2))
    subprocess.run(
        [FFMPEG_EXE, "-y", "-ss", f"{seek_t:.2f}", "-i", str(full_path), "-vframes", "1", "-q:v", "3", str(thumb_path)],
        capture_output=True, text=True, timeout=20,
    )

    return {
        "video_id": video_id,
        "title": Path(orig_filename or "Uploaded Video").stem[:80] or "Uploaded Video",
        "duration": round(duration, 2),
        "width": width,
        "height": height,
        "thumbnail_url": f"/api/media/thumbs/{thumb_path.name}" if thumb_path.exists() else "",
    }


def _download_clip_segment_sync(
    video_id: str, youtube_url: str, start: float, end: float, for_preview: bool = False
) -> Path:
    s_buf = max(0.0, int(start) - 2)
    e_buf = int(end) + 3
    hq_path = CLIPS_DIR / f"{video_id}_{int(s_buf)}_{int(e_buf)}.mp4"
    full_path = CLIPS_DIR / f"{video_id}_full.mp4"

    # Reuse already-cached HQ segment or full video immediately if present
    if hq_path.exists() and hq_path.stat().st_size > 10_000:
        return hq_path
    if full_path.exists() and full_path.stat().st_size > 10_000:
        return full_path
    if (youtube_url or "").startswith("local://"):
        raise ValueError("Uploaded video file is no longer in temporary storage. Please upload the video again.")

    prefix = "prevsrc_" if for_preview else ""
    target_path = CLIPS_DIR / f"{prefix}{video_id}_{int(s_buf)}_{int(e_buf)}.mp4"
    lock_key = f"{prefix}{video_id}_{int(s_buf)}_{int(e_buf)}"

    # Serialize downloads for the same video/segment to avoid Windows file lock collisions
    lock = _get_lock(lock_key)
    with lock:
        if hq_path.exists() and hq_path.stat().st_size > 10_000:
            return hq_path
        if target_path.exists() and target_path.stat().st_size > 10_000:
            return target_path
        if full_path.exists() and full_path.stat().st_size > 10_000:
            return full_path

        temp_tpl = str(CLIPS_DIR / f"{prefix}{video_id}_{int(s_buf)}_{int(e_buf)}.%(ext)s")
        if for_preview:
            partial_attempts = [
                {
                    "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/18/b",
                    "download_ranges": yt_dlp.utils.download_range_func(None, [(s_buf, e_buf)]),
                    "force_keyframes_at_cuts": False,
                },
                {
                    "format": "18/b[height<=720][ext=mp4]/b[height<=720]/b",
                    "download_ranges": yt_dlp.utils.download_range_func(None, [(s_buf, e_buf)]),
                    "force_keyframes_at_cuts": False,
                    "extractor_args": {"youtube": {"player_client": ["tv", "mweb", "android_vr"]}},
                },
            ]
        else:
            partial_attempts = [
                {
                    "format": "bv*[height<=2160][ext=mp4]+ba[ext=m4a]/bv*[height<=2160]+ba/bv*[height<=1080]+ba/b",
                    "download_ranges": yt_dlp.utils.download_range_func(None, [(s_buf, e_buf)]),
                    "force_keyframes_at_cuts": False,
                },
                {
                    "format": "bv*[height<=1080]+ba/b[height<=1080]/18/b",
                    "download_ranges": yt_dlp.utils.download_range_func(None, [(s_buf, e_buf)]),
                    "force_keyframes_at_cuts": False,
                    "extractor_args": {"youtube": {"player_client": ["tv", "mweb", "android_vr"]}},
                },
            ]

        last_err: Optional[Exception] = None
        for idx, extra in enumerate(partial_attempts):
            for stale in CLIPS_DIR.glob(f"{prefix}{video_id}_{int(s_buf)}_{int(e_buf)}*"):
                if stale.name.endswith(".part") or re.search(r"\.f\d+\.", stale.name):
                    stale.unlink(missing_ok=True)
            opts = {**_base_ydl_opts(), "outtmpl": temp_tpl, **extra}
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    if idx > 0:
                        try:
                            ydl.cache.remove()
                        except Exception:
                            pass
                    ydl.download([youtube_url])
            except Exception as exc:
                last_err = exc
            if target_path.exists() and target_path.stat().st_size > 10_000:
                return target_path
            matches = [
                m for m in CLIPS_DIR.glob(f"{prefix}{video_id}_{int(s_buf)}_{int(e_buf)}.*")
                if not m.name.endswith(".part")
                and not re.search(r"\.f\d+\.", m.name)
                and m.suffix.lower() in (".mp4", ".mkv", ".webm")
                and m.stat().st_size > 10_000
            ]
            if matches:
                return matches[0]

        # Full-video cached fallback with multi-client & 403 cache-reset retries
        full_lock = _get_lock(f"full_{video_id}")
        with full_lock:
            if full_path.exists() and full_path.stat().st_size > 10_000:
                return full_path
            full_attempts = [
                {"format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b"},
                {
                    "format": "bv*[height<=720]+ba/b[height<=720]/18/b[ext=mp4]/b",
                    "extractor_args": {"youtube": {"player_client": ["tv", "mweb", "android_vr"]}},
                },
                {
                    "format": "18/b[ext=mp4]/b",
                    "extractor_args": {"youtube": {"player_client": ["android", "ios", "tv"]}},
                },
            ]
            for idx, extra in enumerate(full_attempts):
                for stale in CLIPS_DIR.glob(f"{video_id}_full*"):
                    if stale.name.endswith(".part") or re.search(r"\.f\d+\.", stale.name):
                        stale.unlink(missing_ok=True)
                opts = {**_base_ydl_opts(), "outtmpl": str(CLIPS_DIR / f"{video_id}_full.%(ext)s"), **extra}
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        try:
                            ydl.cache.remove()
                        except Exception:
                            pass
                        ydl.download([youtube_url])
                except Exception as exc:
                    last_err = exc
                    continue

                if full_path.exists() and full_path.stat().st_size > 10_000:
                    return full_path
                full_matches = [
                    m for m in CLIPS_DIR.glob(f"{video_id}_full.*")
                    if not m.name.endswith(".part")
                    and not re.search(r"\.f\d+\.", m.name)
                    and m.suffix.lower() in (".mp4", ".mkv", ".webm")
                    and m.stat().st_size > 10_000
                ]
                if full_matches:
                    return full_matches[0]

            if last_err:
                raise last_err

    raise RuntimeError("Failed to download video segment from YouTube.")


def _trim_exact_preview_sync(src_path: Path, video_id: str, start: float, end: float) -> Path:
    s_buf = max(0.0, int(start) - 2)
    is_full = "_full." in src_path.name
    rel_start = start if is_full else max(0.0, start - s_buf)
    dur = max(1.0, end - start)

    preview_name = f"prev_{video_id}_{int(start * 10)}_{int(end * 10)}.mp4"
    preview_path = CLIPS_DIR / preview_name
    trim_lock = _get_lock(f"trim_{preview_name}")
    with trim_lock:
        if preview_path.exists() and preview_path.stat().st_size > 10_000:
            return preview_path

        temp_preview = CLIPS_DIR / f".tmp_{preview_name}"
        temp_preview.unlink(missing_ok=True)
        cmd = [
            FFMPEG_EXE,
            "-y",
            "-ss",
            f"{rel_start:.3f}",
            "-i",
            str(src_path),
            "-t",
            f"{dur:.3f}",
            "-vf",
            "scale='min(720,iw)':-2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            "-threads",
            "0",
            str(temp_preview),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not temp_preview.exists() or temp_preview.stat().st_size < 10_000:
            temp_preview.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg preview trim failed: {proc.stderr[-400:]}")
        temp_preview.replace(preview_path)
        return preview_path


async def _build_preview_clip(req: PreviewRequest, cache_key: str) -> str:
    start = max(0.0, float(req.start))
    end = max(start + 1.0, float(req.end))
    loop = asyncio.get_running_loop()
    src_path = await loop.run_in_executor(
        None, _download_clip_segment_sync, req.video_id, req.youtube_url, start, end, True
    )
    prev_path = await loop.run_in_executor(
        None, _trim_exact_preview_sync, src_path, req.video_id, start, end
    )
    url = f"/api/media/clips/{prev_path.name}"
    cache_set_json(cache_key, url, ttl_seconds=21600)
    return url


async def prepare_preview_clip(req: PreviewRequest) -> str:
    start = max(0.0, float(req.start))
    end = max(start + 1.0, float(req.end))
    cache_key = make_cache_key("preview", req.video_id, round(start, 1), round(end, 1))
    cached_url = cache_get_json(cache_key)
    if cached_url:
        fname = Path(cached_url).name
        fpath = CLIPS_DIR / fname
        if fpath.exists() and fpath.stat().st_size > 10_000:
            return cached_url

    preview_name = f"prev_{req.video_id}_{int(start * 10)}_{int(end * 10)}.mp4"
    direct_path = CLIPS_DIR / preview_name
    if direct_path.exists() and direct_path.stat().st_size > 10_000:
        url = f"/api/media/clips/{direct_path.name}"
        cache_set_json(cache_key, url, ttl_seconds=21600)
        return url

    task = _INFLIGHT_PREVIEWS.get(cache_key)
    if task is None or task.done():
        task = asyncio.create_task(_build_preview_clip(req, cache_key))
        _INFLIGHT_PREVIEWS[cache_key] = task

    try:
        return await asyncio.shield(task)
    finally:
        if task.done() and _INFLIGHT_PREVIEWS.get(cache_key) is task:
            _INFLIGHT_PREVIEWS.pop(cache_key, None)


def save_uploaded_audio(content: bytes, ext: str = "webm") -> str:
    audio_id = f"vo_{uuid.uuid4().hex[:10]}.{ext.lstrip('.')}"
    target = AUDIO_DIR / audio_id
    target.write_bytes(content)
    return audio_id


def _sync_job_cache(job: JobStatusResponse) -> None:
    cache_set_json(f"shortcraft:job:{job.job_id}", job.model_dump(), ttl_seconds=3600)


def get_job_status(job_id: str) -> Optional[JobStatusResponse]:
    job = JOBS.get(job_id)
    if job:
        return job
    cached = cache_get_json(f"shortcraft:job:{job_id}")
    if cached:
        return JobStatusResponse(**cached)
    return None


def _render_short_sync(job_id: str, req: RenderRequest) -> None:
    job = JOBS[job_id]
    try:
        job.status = "downloading"
        job.progress = 15
        job.message = "Fetching video segment..."
        _sync_job_cache(job)

        src_path = _download_clip_segment_sync(
            req.video_id, req.youtube_url, req.start, req.end
        )

        job.status = "rendering"
        job.progress = 42
        job.message = "Building multi-language captions & visual polish..."
        _sync_job_cache(job)

        job_work = WORK_DIR / job_id
        job_work.mkdir(parents=True, exist_ok=True)
        ass_path = job_work / "captions.ass"
        speed = max(0.95, min(1.15, float(req.pacing_speed or 1.0)))

        generate_ass_subtitles(
            req.transcript,
            req.start,
            req.end,
            req.caption_style,
            ass_path,
            pacing_speed=speed,
            retention_bar=req.retention_bar,
        )

        s_buf = max(0.0, int(req.start) - 2)
        is_full = "_full." in src_path.name
        rel_start = req.start if is_full else max(0.0, req.start - s_buf)
        raw_dur = max(1.0, req.end - req.start)
        final_dur = raw_dur / speed

        is_4k = req.resolution == "4k"
        out_w, out_h = (2160, 3840) if is_4k else (1080, 1920)

        safe_title = re.sub(r"[^A-Za-z0-9_-]+", "_", req.title).strip("_")[:40] or "shortcraft_clip"
        out_filename = f"{safe_title}_{req.resolution}_{job_id[:6]}.mp4"
        out_path = RENDERS_DIR / out_filename
        thumb_filename = f"{safe_title}_{req.resolution}_{job_id[:6]}.jpg"
        thumb_path = THUMBS_DIR / thumb_filename

        has_subs = (
            req.caption_style.preset != "none"
            or req.retention_bar != "none"
            or (req.caption_style.show_hook_banner and bool((req.caption_style.hook_banner_text or "").strip()))
            or bool((req.caption_style.watermark_text or "").strip())
            or bool((req.caption_style.permanent_watermark_text or "").strip())
            or bool((req.caption_style.credit_text or "").strip())
        )
        sub_filter = ",ass=captions.ass" if has_subs else ""

        extra_v_filters = []
        if req.mirror_video:
            extra_v_filters.append("hflip")
        if req.hd_sharpen and not is_4k:
            extra_v_filters.append("cas=0.35")

        look = req.enhance_look
        if look == "vivid_creator":
            extra_v_filters.append("eq=contrast=1.07:saturation=1.14:brightness=0.015")
        elif look == "warm_cinema":
            extra_v_filters.append("eq=contrast=1.10:saturation=1.06,colorbalance=rs=0.04:gs=0.01:bs=-0.04,vignette=PI/6")
        elif look == "crisp_clean":
            extra_v_filters.append("eq=contrast=1.05:gamma=1.03:saturation=1.05")
        elif look == "original" and req.color_polish:
            # Backward compat if caller didn't set enhance_look explicitly
            pass

        if abs(speed - 1.0) > 0.005:
            extra_v_filters.append(f"setpts=PTS/{speed:.4f}")

        if req.layout == "original":
            zoom_expr = None
        elif req.hook_zoom and req.motion_pulse:
            zoom_expr = "1+0.07*max(0,1-it/2.4)+0.02*(0.5-0.5*cos(it*PI/5))"
        elif req.hook_zoom:
            zoom_expr = "1+0.08*max(0,1-it/2.5)"
        elif req.motion_pulse:
            zoom_expr = "1+0.025*(0.5-0.5*cos(it*PI/5))"
        else:
            zoom_expr = None

        if zoom_expr:
            extra_v_filters.append(
                f"fps=30,zoompan=z='{zoom_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d=1:s={out_w}x{out_h}:fps=30"
            )
        extra_v_str = ("," + ",".join(extra_v_filters)) if extra_v_filters else ""

        x_off = max(0.0, min(1.0, req.crop_x_offset))
        y_off = max(0.0, min(1.0, req.crop_y_offset))
        f_zoom = max(0.6, min(2.2, float(req.frame_zoom or 1.0)))

        if req.layout == "original":
            fg_w = max(320, int(round(out_w * f_zoom / 2.0) * 2))
            fg_h = max(480, int(round(out_h * f_zoom / 2.0) * 2))
            if f_zoom <= 1.01:
                base_chain = (
                    f"[0:v]scale={fg_w}:{fg_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
                    f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1{extra_v_str}[vbase]"
                )
            else:
                base_chain = (
                    f"[0:v]scale={fg_w}:{fg_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
                    f"pad=w='max({out_w},iw)':h='max({out_h},ih)':x='(ow-iw)/2':y='(oh-ih)/2':color=black,"
                    f"crop={out_w}:{out_h}:x='(iw-{out_w})*{x_off:.3f}':y='(ih-{out_h})*{y_off:.3f}',setsar=1{extra_v_str}[vbase]"
                )
        elif req.layout == "blur_fit" or f_zoom < 0.99:
            fg_w = max(320, int(round(out_w * f_zoom / 2.0) * 2))
            if req.layout == "blur_fit":
                # Blur at 270x480 proxy then upscale cleanly (~60x faster than 4K gblur with identical visual look)
                bg_filter = (
                    f"[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                    f"gblur=sigma=8,eq=brightness=-0.12,scale={out_w}:{out_h}:flags=fast_bilinear[bgb];"
                )
                fg_filter = f"[fg]scale={fg_w}:-2:force_original_aspect_ratio=decrease:flags=bicubic[fgb];"
            else:
                # Zoomed-out (<1.0x) in Full Screen mode: subtle dark blurred pad behind zoomed-out frame
                bg_filter = (
                    f"[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                    f"gblur=sigma=6,eq=brightness=-0.35,scale={out_w}:{out_h}:flags=fast_bilinear[bgb];"
                )
                fg_filter = f"[fg]scale=-2:{max(480, int(round(out_h * f_zoom / 2.0) * 2))}:flags=bicubic[fgb];"
            base_chain = (
                f"[0:v]split=2[bg][fg];"
                f"{bg_filter}"
                f"{fg_filter}"
                f"[bgb][fgb]overlay=x='(W-w)*{x_off:.3f}':y='(H-h)*{y_off:.3f}',"
                f"crop={out_w}:{out_h},setsar=1{extra_v_str}[vbase]"
            )
        else:
            zw = max(out_w, int(round(out_w * f_zoom / 2.0) * 2))
            zh = max(out_h, int(round(out_h * f_zoom / 2.0) * 2))
            base_chain = (
                f"[0:v]scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=bicubic,"
                f"crop={out_w}:{out_h}:x='(iw-{out_w})*{x_off:.3f}':y='(ih-{out_h})*{y_off:.3f}',setsar=1{extra_v_str}[vbase]"
            )

        cmd = [
            FFMPEG_EXE,
            "-y",
            "-threads",
            "0",
            "-ss",
            f"{rel_start:.3f}",
            "-i",
            str(src_path),
            "-t",
            f"{raw_dur:.3f}",
        ]

        next_input_idx = 1
        filter_parts = [f"{base_chain.replace('[vbase]', '')}{sub_filter}[vout]"]

        # Audio pipeline (pacing, voice clarity, loudnorm, and optional commentary voiceover mix)
        has_src_audio = _has_audio_stream(src_path)
        commentary_path: Optional[Path] = None
        if req.commentary_audio_id:
            cand = AUDIO_DIR / Path(req.commentary_audio_id).name
            if cand.exists() and cand.stat().st_size > 1000:
                commentary_path = cand

        audio_map = []
        if commentary_path:
            cmd.extend(["-i", str(commentary_path)])
            vo_idx = next_input_idx
            next_input_idx += 1
            if has_src_audio:
                src_a_chain = []
                if abs(speed - 1.0) > 0.005:
                    src_a_chain.append(f"atempo={speed:.4f}")
                src_a_chain.append(f"volume={req.original_audio_duck:.2f}")
                filter_parts.append(f"[0:a]{','.join(src_a_chain)}[asrc]")
                vo_chain = ["loudnorm=I=-14:TP=-1.5:LRA=11"] if req.loudnorm else ["anull"]
                filter_parts.append(f"[{vo_idx}:a]{','.join(vo_chain)}[avo]")
                filter_parts.append("[asrc][avo]amix=inputs=2:duration=first:dropout_transition=0[aout]")
                audio_map = ["-map", "[aout]"]
            else:
                vo_chain = ["loudnorm=I=-14:TP=-1.5:LRA=11"] if req.loudnorm else ["anull"]
                filter_parts.append(f"[{vo_idx}:a]{','.join(vo_chain)}[aout]")
                audio_map = ["-map", "[aout]"]
        elif has_src_audio:
            src_a_chain = []
            if abs(speed - 1.0) > 0.005:
                src_a_chain.append(f"atempo={speed:.4f}")
            if req.studio_audio:
                src_a_chain.append(
                    "highpass=f=75,acompressor=threshold=-18dB:ratio=2.8:attack=5:release=90,"
                    "equalizer=f=3000:width_type=h:width=800:g=2.0"
                )
            elif req.voice_clarity:
                src_a_chain.append("highpass=f=85,equalizer=f=3000:width_type=h:width=800:g=2.5")
            if req.loudnorm:
                src_a_chain.append("loudnorm=I=-14:TP=-1.5:LRA=11")
            if src_a_chain:
                filter_parts.append(f"[0:a]{','.join(src_a_chain)}[aout]")
                audio_map = ["-map", "[aout]"]
            else:
                audio_map = ["-map", "0:a?"]

        encoder = _detect_hw_encoder()
        base_cmd = list(cmd)
        base_cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vout]"])
        base_cmd.extend(audio_map)

        tail_args = [
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(out_path),
        ]

        job.progress = 68
        enc_label = "GPU" if encoder != "libx264" else "CPU"
        job.message = f"Rendering {out_w}×{out_h} {'4K UHD' if is_4k else '1080p HD'} MP4 ({enc_label})..."
        _sync_job_cache(job)

        run_cmd = base_cmd + _video_encode_args(encoder, is_4k) + tail_args
        proc = subprocess.run(run_cmd, cwd=str(job_work), capture_output=True, text=True)
        if proc.returncode != 0 and encoder != "libx264":
            # Automatic software fallback if GPU encoder rejects stream parameters
            out_path.unlink(missing_ok=True)
            job.message = f"Retrying {out_w}×{out_h} MP4 with CPU encoder..."
            _sync_job_cache(job)
            fallback_cmd = base_cmd + _video_encode_args("libx264", is_4k) + tail_args
            proc = subprocess.run(fallback_cmd, cwd=str(job_work), capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg render error: {proc.stderr[-600:]}")

        # Generate thumbnail frame from rendered clip
        job.progress = 88
        job.message = "Generating thumbnail & syncing storage..."
        thumb_ss = min(1.5, final_dur * 0.25)
        subprocess.run(
            [
                FFMPEG_EXE, "-y", "-ss", f"{thumb_ss:.2f}",
                "-i", str(out_path), "-vframes", "1",
                "-vf", "scale=720:-2", "-q:v", "2", str(thumb_path),
            ],
            capture_output=True,
        )

        uid = req.user_id or "anonymous"
        local_clip_url = f"/api/media/renders/{out_filename}"
        local_thumb_url = f"/api/media/thumbs/{thumb_filename}" if thumb_path.exists() else ""

        # Upload original segment, generated clip, and thumbnail to Cloudflare R2 if configured
        upload_file_to_r2(src_path, f"originals/{uid}/{req.video_id}.mp4", "video/mp4")
        r2_clip_key, final_clip_url = upload_file_to_r2(
            out_path, f"clips/{uid}/{out_filename}", "video/mp4", local_clip_url
        )
        r2_thumb_key, final_thumb_url = upload_file_to_r2(
            thumb_path, f"thumbnails/{uid}/{thumb_filename}", "image/jpeg", local_thumb_url
        )

        if req.user_id:
            save_clip_metadata_sync(
                user_id=req.user_id,
                youtube_video_id=req.video_id,
                title=req.title,
                start_sec=req.start,
                end_sec=req.end,
                duration_sec=final_dur,
                resolution=req.resolution,
                caption_language=req.caption_style.language,
                r2_clip_key=r2_clip_key,
                r2_clip_url=final_clip_url,
                r2_thumbnail_key=r2_thumb_key,
                r2_thumbnail_url=final_thumb_url,
                virality_score=req.virality_score,
            )

        job.status = "completed"
        job.progress = 100
        job.message = f"Ready! ({'4K UHD' if is_4k else '1080p HD'})"
        job.filename = out_filename
        job.output_url = final_clip_url
        job.thumbnail_url = final_thumb_url or None
        _sync_job_cache(job)
    except Exception as exc:
        from youtube_service import YouTubeExtractionError, classify_yt_error
        raw_err = str(exc)
        if isinstance(exc, YouTubeExtractionError) or any(
            m in raw_err.lower() for m in ("confirm you", "cookies", "403", "po token", "private video", "unavailable")
        ):
            safe_err = classify_yt_error(exc).message
        else:
            safe_err = raw_err
        job.status = "failed"
        job.progress = 0
        job.message = "Render failed."
        job.error = safe_err
        _sync_job_cache(job)


async def start_render_job(req: RenderRequest) -> JobStatusResponse:
    job_id = uuid.uuid4().hex[:12]
    job = JobStatusResponse(
        job_id=job_id,
        clip_id=req.clip_id,
        title=req.title,
        status="queued",
        progress=5,
        message="Queued for rendering...",
        resolution=req.resolution,
    )
    JOBS[job_id] = job
    _sync_job_cache(job)
    loop = asyncio.get_running_loop()
    loop.run_in_executor(RENDER_EXECUTOR, _render_short_sync, job_id, req)
    return job


async def start_batch_render_jobs(batch: BatchRenderRequest) -> List[JobStatusResponse]:
    jobs: List[JobStatusResponse] = []
    for req in batch.clips:
        jobs.append(await start_render_job(req))
    return jobs
