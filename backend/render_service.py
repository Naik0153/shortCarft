import asyncio
import os
import re
import shutil
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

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

BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"
CACHE_DIR = BASE_DIR / "cache"
CLIPS_DIR = CACHE_DIR / "clips"
RENDERS_DIR = CACHE_DIR / "renders"
WORK_DIR = CACHE_DIR / "work"
AUDIO_DIR = CACHE_DIR / "audio"

for d in (BIN_DIR, CACHE_DIR, CLIPS_DIR, RENDERS_DIR, WORK_DIR, AUDIO_DIR):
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
Style: HookBanner,Segoe UI,44,&H00111111,&H00111111,&H00FFFFFF,&HFAFFFFFF,-1,0,0,0,100,100,0,0,3,18,0,8,80,80,145,1
Style: Watermark,Segoe UI,32,&H55FFFFFF,&H55FFFFFF,&H80000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,1,2,60,60,64,1
Style: Credit,Segoe UI,28,&H30FFFFFF,&H30FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,3,10,0,7,44,44,44,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events: List[str] = []
    clip_dur = max(1.0, (clip_end - clip_start) / pacing_speed)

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
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "ffmpeg_location": str(BIN_DIR),
        "merge_output_format": "mp4",
        "overwrites": True,
        "retries": 5,
        "fragment_retries": 5,
        "remote_components": {"ejs:github"},
    }
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
    return opts


def _download_clip_segment_sync(video_id: str, youtube_url: str, start: float, end: float) -> Path:
    s_buf = max(0.0, int(start) - 2)
    e_buf = int(end) + 3
    target_path = CLIPS_DIR / f"{video_id}_{int(s_buf)}_{int(e_buf)}.mp4"

    # Serialize downloads for the same video/segment to avoid Windows file lock collisions
    lock = _get_lock(f"{video_id}_{int(s_buf)}_{int(e_buf)}")
    with lock:
        if target_path.exists() and target_path.stat().st_size > 10_000:
            return target_path

        full_path = CLIPS_DIR / f"{video_id}_full.mp4"
        if full_path.exists() and full_path.stat().st_size > 10_000:
            return full_path

        temp_tpl = str(CLIPS_DIR / f"{video_id}_{int(s_buf)}_{int(e_buf)}.%(ext)s")
        partial_attempts = [
            {
                "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
                "download_ranges": yt_dlp.utils.download_range_func(None, [(s_buf, e_buf)]),
                "force_keyframes_at_cuts": False,
            },
            {
                "format": "bv*[height<=720]+ba/b[height<=720]/18/b",
                "download_ranges": yt_dlp.utils.download_range_func(None, [(s_buf, e_buf)]),
                "force_keyframes_at_cuts": False,
                "extractor_args": {"youtube": {"player_client": ["android_vr", "tv", "ios", "mweb"]}},
            },
        ]

        for extra in partial_attempts:
            for stale in CLIPS_DIR.glob(f"{video_id}_{int(s_buf)}_{int(e_buf)}*.part"):
                stale.unlink(missing_ok=True)
            opts = {**_base_ydl_opts(), "outtmpl": temp_tpl, **extra}
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([youtube_url])
            except Exception:
                pass
            if target_path.exists() and target_path.stat().st_size > 10_000:
                return target_path
            matches = [
                m for m in CLIPS_DIR.glob(f"{video_id}_{int(s_buf)}_{int(e_buf)}.*")
                if not m.name.endswith(".part") and m.stat().st_size > 10_000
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
                    "extractor_args": {"youtube": {"player_client": ["android_vr", "tv", "ios", "mweb"]}},
                },
                {
                    "format": "18/b[ext=mp4]/b",
                    "extractor_args": {"youtube": {"player_client": ["android", "ios", "tv"]}},
                },
            ]
            last_err: Optional[Exception] = None
            for idx, extra in enumerate(full_attempts):
                for stale in CLIPS_DIR.glob(f"{video_id}_full*.part"):
                    stale.unlink(missing_ok=True)
                opts = {**_base_ydl_opts(), "outtmpl": str(CLIPS_DIR / f"{video_id}_full.%(ext)s"), **extra}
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
                    continue

                if full_path.exists() and full_path.stat().st_size > 10_000:
                    return full_path
                full_matches = [
                    m for m in CLIPS_DIR.glob(f"{video_id}_full.*")
                    if not m.name.endswith(".part") and m.stat().st_size > 10_000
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
    if preview_path.exists() and preview_path.stat().st_size > 10_000:
        return preview_path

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
        str(preview_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg preview trim failed: {proc.stderr[-400:]}")
    return preview_path


async def prepare_preview_clip(req: PreviewRequest) -> str:
    loop = asyncio.get_running_loop()
    src_path = await loop.run_in_executor(
        None, _download_clip_segment_sync, req.video_id, req.youtube_url, req.start, req.end
    )
    prev_path = await loop.run_in_executor(
        None, _trim_exact_preview_sync, src_path, req.video_id, req.start, req.end
    )
    return f"/api/media/clips/{prev_path.name}"


def save_uploaded_audio(content: bytes, ext: str = "webm") -> str:
    audio_id = f"vo_{uuid.uuid4().hex[:10]}.{ext.lstrip('.')}"
    target = AUDIO_DIR / audio_id
    target.write_bytes(content)
    return audio_id


def _render_short_sync(job_id: str, req: RenderRequest) -> None:
    job = JOBS[job_id]
    try:
        job.status = "downloading"
        job.progress = 15
        job.message = "Fetching video segment..."

        src_path = _download_clip_segment_sync(
            req.video_id, req.youtube_url, req.start, req.end
        )

        job.status = "rendering"
        job.progress = 42
        job.message = "Building multi-language captions & visual polish..."

        job_work = WORK_DIR / job_id
        job_work.mkdir(parents=True, exist_ok=True)
        ass_path = job_work / "captions.ass"
        speed = max(0.95, min(1.15, float(req.pacing_speed or 1.0)))

        generate_ass_subtitles(
            req.transcript, req.start, req.end, req.caption_style, ass_path, pacing_speed=speed
        )

        s_buf = max(0.0, int(req.start) - 2)
        is_full = "_full." in src_path.name
        rel_start = req.start if is_full else max(0.0, req.start - s_buf)
        raw_dur = max(1.0, req.end - req.start)
        final_dur = raw_dur / speed

        safe_title = re.sub(r"[^A-Za-z0-9_-]+", "_", req.title).strip("_")[:40] or "shortcraft_clip"
        out_filename = f"{safe_title}_{job_id[:6]}.mp4"
        out_path = RENDERS_DIR / out_filename

        has_subs = (
            req.caption_style.preset != "none"
            or (req.caption_style.show_hook_banner and bool((req.caption_style.hook_banner_text or "").strip()))
            or bool((req.caption_style.watermark_text or "").strip())
            or bool((req.caption_style.credit_text or "").strip())
        )
        sub_filter = ",ass=captions.ass" if has_subs else ""

        extra_v_filters = []
        if req.mirror_video:
            extra_v_filters.append("hflip")
        if req.hd_sharpen:
            extra_v_filters.append("hqdn3d=1.0:1.0:2.5:2.5,cas=0.42")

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

        if req.hook_zoom and req.motion_pulse:
            zoom_expr = "1+0.07*max(0,1-t/2.4)+0.025*(0.5-0.5*cos(t*PI/5))"
        elif req.hook_zoom:
            zoom_expr = "1+0.08*max(0,1-t/2.5)"
        elif req.motion_pulse:
            zoom_expr = "1+0.03*(0.5-0.5*cos(t*PI/5))"
        else:
            zoom_expr = None

        if zoom_expr:
            extra_v_filters.append(
                f"scale=w='trunc(1080*({zoom_expr})/2)*2':"
                f"h='trunc(1920*({zoom_expr})/2)*2':eval=frame:flags=lanczos,"
                "crop=1080:1920"
            )
        extra_v_str = ("," + ",".join(extra_v_filters)) if extra_v_filters else ""

        if req.layout == "blur_fit":
            base_chain = (
                "[0:v]split=2[bg][fg];"
                "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,gblur=sigma=28,eq=brightness=-0.12[bgb];"
                "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fgb];"
                f"[bgb][fgb]overlay=(W-w)/2:(H-h)/2,setsar=1{extra_v_str}[vbase]"
            )
        else:
            x_off = max(0.0, min(1.0, req.crop_x_offset))
            base_chain = (
                f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop=1080:1920:x='(iw-1080)*{x_off:.3f}':y='(ih-1920)/2',setsar=1{extra_v_str}[vbase]"
            )

        cmd = [
            FFMPEG_EXE,
            "-y",
            "-ss",
            f"{rel_start:.3f}",
            "-i",
            str(src_path),
            "-t",
            f"{raw_dur:.3f}",
        ]

        next_input_idx = 1
        filter_parts = [base_chain]

        if req.retention_bar != "none":
            bar_hex = req.caption_style.highlight_color.strip().lstrip("#")
            if not re.fullmatch(r"[0-9A-Fa-f]{6}", bar_hex):
                bar_hex = "F97316"
            bar_y = "0" if req.retention_bar == "top" else "H-10"
            cmd.extend(["-f", "lavfi", "-t", f"{final_dur:.3f}", "-i", f"color=c=#{bar_hex}:s=1080x10:r=30"])
            bar_idx = next_input_idx
            next_input_idx += 1
            filter_parts.append(
                f"[vbase][{bar_idx}:v]overlay=x='-1080+1080*min(1,t/{final_dur:.3f})':y={bar_y}:shortest=1{sub_filter}[vout]"
            )
        else:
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

        cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vout]"])
        cmd.extend(audio_map)
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "18",
                "-profile:v",
                "high",
                "-level",
                "4.2",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
        )

        job.progress = 68
        job.message = "Rendering your finished Short..."

        proc = subprocess.run(cmd, cwd=str(job_work), capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg render error: {proc.stderr[-600:]}")

        job.status = "completed"
        job.progress = 100
        job.message = "Ready to download!"
        job.filename = out_filename
        job.output_url = f"/api/media/renders/{out_filename}"
    except Exception as exc:
        job.status = "failed"
        job.progress = 0
        job.message = "Render failed."
        job.error = str(exc)


async def start_render_job(req: RenderRequest) -> JobStatusResponse:
    job_id = uuid.uuid4().hex[:12]
    job = JobStatusResponse(
        job_id=job_id,
        clip_id=req.clip_id,
        title=req.title,
        status="queued",
        progress=5,
        message="Queued for rendering...",
    )
    JOBS[job_id] = job
    loop = asyncio.get_running_loop()
    loop.run_in_executor(RENDER_EXECUTOR, _render_short_sync, job_id, req)
    return job


async def start_batch_render_jobs(batch: BatchRenderRequest) -> List[JobStatusResponse]:
    jobs: List[JobStatusResponse] = []
    for req in batch.clips:
        jobs.append(await start_render_job(req))
    return jobs
