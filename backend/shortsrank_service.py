import asyncio
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    import edge_tts
except ImportError:
    edge_tts = None

from pydantic import BaseModel, Field

from downloader_service import _download_direct_asset_sync, inspect_media_url, prepare_media_file
from render_service import CLIPS_DIR, FFMPEG_EXE, _detect_hw_encoder, _format_ass_time, _hex_to_ass_color, _video_encode_args

BASE_DIR = Path(__file__).resolve().parent
SHORTSRANK_DIR = BASE_DIR / "cache" / "shortsrank"
SR_MEDIA_DIR = SHORTSRANK_DIR / "media"
SR_RENDERS_DIR = SHORTSRANK_DIR / "renders"
SR_WORK_DIR = SHORTSRANK_DIR / "work"

for d in (SHORTSRANK_DIR, SR_MEDIA_DIR, SR_RENDERS_DIR, SR_WORK_DIR):
    d.mkdir(parents=True, exist_ok=True)


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000)
    voice: str = "en-US-AriaNeural"
    rate: Union[str, float, int] = "+0%"


class LinkImportRequest(BaseModel):
    url: str = Field(..., min_length=4, max_length=2000)


class GenerateAIShotRequest(BaseModel):
    prompt: str = Field(default="Deep ocean bioluminescent wave", min_length=2, max_length=300)
    theme: str = "deep_ocean"
    duration: float = Field(default=3.0, ge=1.5, le=10.0)


class SRClipItem(BaseModel):
    filename: str
    kind: str = "video"  # video | image
    duration: float = Field(default=3.0, ge=0.4, le=600.0)
    trim_start: float = Field(default=0.0, ge=0.0)
    speed: float = Field(default=1.0, ge=0.5, le=4.0)
    rank: int = 1
    label: str = ""
    muted: bool = True


class SRHookTitle(BaseModel):
    enabled: bool = False
    text: str = "Top 5 wildest moments"
    highlighted_words: List[int] = Field(default_factory=list)
    font: str = "Archivo"
    size: int = Field(default=82, ge=40, le=140)
    height_pct: int = Field(default=18, ge=6, le=60)
    hold_sec: float = Field(default=0.0, ge=0.0, le=15.0)
    outline: int = Field(default=8, ge=0, le=18)
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FFD21F"


class SRRankingConfig(BaseModel):
    enabled: bool = True
    show_badge: bool = True
    show_segment_label: bool = True
    segment_size: int = Field(default=44, ge=28, le=80)
    segment_height_pct: int = Field(default=62, ge=25, le=90)
    show_countdown_list: bool = True
    list_size: int = Field(default=44, ge=24, le=88)
    list_line_spacing: int = Field(default=6, ge=0, le=48)
    list_text_color: str = "#FFFFFF"


class SRCaptionItem(BaseModel):
    text: str
    start: float
    end: float


class SRCaptionsConfig(BaseModel):
    enabled: bool = True
    preset: str = "clean"
    font: str = "Archivo"
    size: int = Field(default=74, ge=36, le=130)
    words_per_line: int = Field(default=3, ge=1, le=6)
    height_pct: int = Field(default=74, ge=15, le=92)
    outline: int = Field(default=9, ge=0, le=18)
    backing: str = "none"  # none | bar | word
    text_color: str = "#FFFFFF"
    spoken_color: str = "#FFD21F"
    outline_color: str = "#000000"
    backing_color: str = "#000000"
    uppercase: bool = True
    drop_shadow: bool = True
    items: List[SRCaptionItem] = Field(default_factory=list)


class ShortsRankRenderRequest(BaseModel):
    clips: List[SRClipItem]
    voiceover_filename: Optional[str] = None
    voiceover_volume: float = Field(default=1.0, ge=0.0, le=1.0)
    clip_fit: str = "fill"  # fill | fit
    canvas_bg: str = "#000000"
    hook_title: SRHookTitle = Field(default_factory=SRHookTitle)
    ranking: SRRankingConfig = Field(default_factory=SRRankingConfig)
    captions: SRCaptionsConfig = Field(default_factory=SRCaptionsConfig)


def _probe_media_info(path: Path) -> Tuple[float, bool]:
    """Return (duration_seconds, has_audio) parsed from ffmpeg -i output."""
    proc = subprocess.run([FFMPEG_EXE, "-i", str(path)], capture_output=True, text=True)
    stderr = proc.stderr or ""
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    has_audio = "Audio:" in stderr
    return round(dur, 2), has_audio


def _make_thumb(src_video: Path, thumb_path: Path) -> None:
    subprocess.run(
        [FFMPEG_EXE, "-y", "-ss", "0.2", "-i", str(src_video), "-vframes", "1", "-vf", "scale=360:-2", "-q:v", "3", str(thumb_path)],
        capture_output=True,
        timeout=20,
    )


def _normalize_tts_rate(rate: Union[str, float, int]) -> str:
    if isinstance(rate, (int, float)):
        pct = int(round((float(rate) - 1.0) * 100))
        return f"+{pct}%" if pct >= 0 else f"{pct}%"
    s = str(rate or "+0%").strip()
    if s.endswith("%"):
        return s if s.startswith(("+", "-")) else f"+{s}"
    try:
        pct = int(round((float(s) - 1.0) * 100))
        return f"+{pct}%" if pct >= 0 else f"{pct}%"
    except ValueError:
        return "+0%"


async def generate_tts_voiceover(req: TTSRequest) -> Dict[str, Any]:
    uid = uuid.uuid4().hex[:10]
    mp3_name = f"vo_ai_{uid}.mp3"
    mp3_path = SR_MEDIA_DIR / mp3_name
    word_timings: List[Dict[str, Any]] = []
    rate_str = _normalize_tts_rate(req.rate)

    try:
        if edge_tts is None:
            raise RuntimeError("edge_tts not installed in this Python interpreter")
        comm = edge_tts.Communicate(req.text.strip(), voice=req.voice, rate=rate_str)
        with open(mp3_path, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    ws = float(chunk["offset"]) / 10_000_000.0
                    wd = float(chunk["duration"]) / 10_000_000.0
                    word_timings.append({"word": chunk["text"], "start": round(ws, 3), "end": round(ws + wd, 3)})
    except Exception:
        # Offline fallback via Windows System.Speech -> WAV -> MP3
        wav_path = SR_MEDIA_DIR / f"vo_ai_{uid}.wav"
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.SetOutputToWaveFile('{str(wav_path)}'); "
            f"$s.Speak(@'\n{req.text.replace(chr(39), '')}\n'@); "
            "$s.Dispose()"
        )
        proc = await asyncio.get_running_loop().run_in_executor(
            None,
            lambda: subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, timeout=45),
        )
        if proc.returncode != 0 or not wav_path.exists():
            raise ValueError("TTS generation failed (edge-tts and offline SpeechSynthesizer unavailable).")
        subprocess.run(
            [FFMPEG_EXE, "-y", "-i", str(wav_path), "-c:a", "libmp3lame", "-q:a", "2", str(mp3_path)],
            capture_output=True,
            timeout=30,
        )
        wav_path.unlink(missing_ok=True)

    if not mp3_path.exists() or mp3_path.stat().st_size < 512:
        raise ValueError("Generated AI voiceover was empty.")

    dur, _ = await asyncio.get_running_loop().run_in_executor(None, _probe_media_info, mp3_path)
    return {
        "filename": mp3_name,
        "audio_url": f"/api/shortsrank/media/{mp3_name}",
        "duration": max(1.0, dur),
        "words": word_timings,
    }


def save_uploaded_media_sync(orig_filename: str, content: bytes) -> Dict[str, Any]:
    ext = (Path(orig_filename).suffix or ".mp4").lower()
    uid = uuid.uuid4().hex[:10]
    safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(orig_filename).stem).strip("_")[:32] or "clip"
    fname = f"up_{safe_stem}_{uid}{ext}"
    out_path = SR_MEDIA_DIR / fname
    out_path.write_bytes(content)

    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        return {
            "id": uid,
            "filename": fname,
            "name": Path(orig_filename).name,
            "kind": "image",
            "url": f"/api/shortsrank/media/{fname}",
            "thumb_url": f"/api/shortsrank/media/{fname}",
            "duration": 3.0,
            "has_audio": False,
        }
    if ext in (".mp3", ".wav", ".m4a", ".webm", ".ogg") and "audio" in orig_filename.lower() or ext in (".mp3", ".wav", ".m4a", ".ogg"):
        dur, _ = _probe_media_info(out_path)
        return {
            "id": uid,
            "filename": fname,
            "name": Path(orig_filename).name,
            "kind": "audio",
            "url": f"/api/shortsrank/media/{fname}",
            "thumb_url": "",
            "duration": max(1.0, dur),
            "has_audio": True,
        }

    dur, has_audio = _probe_media_info(out_path)
    thumb_name = f"th_{uid}.jpg"
    thumb_path = SR_MEDIA_DIR / thumb_name
    _make_thumb(out_path, thumb_path)
    return {
        "id": uid,
        "filename": fname,
        "name": Path(orig_filename).name,
        "kind": "video",
        "url": f"/api/shortsrank/media/{fname}",
        "thumb_url": f"/api/shortsrank/media/{thumb_name}" if thumb_path.exists() else "",
        "duration": max(1.0, float(dur or 4.0)),
        "has_audio": has_audio,
    }


async def import_link_media(url: str) -> Dict[str, Any]:
    info = await inspect_media_url(url)
    formats = info.get("formats") or []
    images = info.get("images") or []
    title = info.get("title") or "Imported Clip"
    uid = uuid.uuid4().hex[:10]

    loop = asyncio.get_running_loop()
    if formats:
        vid_fmt = next((f for f in formats if f.get("kind") == "video"), formats[0])
        prep = await prepare_media_file(url, vid_fmt["id"], title, vid_fmt.get("direct_url"))
        dl_name = Path(prep["filename"]).name
        src_dl = BASE_DIR / "cache" / "downloads" / dl_name
        ext = src_dl.suffix.lower()
        dest_name = f"imp_{uid}{ext}"
        dest_path = SR_MEDIA_DIR / dest_name
        dest_path.write_bytes(src_dl.read_bytes())
        dur, has_audio = await loop.run_in_executor(None, _probe_media_info, dest_path)
        thumb_name = f"th_{uid}.jpg"
        thumb_path = SR_MEDIA_DIR / thumb_name
        if ext in (".mp4", ".mov", ".webm", ".mkv"):
            await loop.run_in_executor(None, _make_thumb, dest_path, thumb_path)
            kind = "video"
        else:
            kind = "image"
            thumb_name = dest_name
        return {
            "id": uid,
            "filename": dest_name,
            "name": title[:42],
            "kind": kind,
            "url": f"/api/shortsrank/media/{dest_name}",
            "thumb_url": f"/api/shortsrank/media/{thumb_name}" if (SR_MEDIA_DIR / thumb_name).exists() else "",
            "duration": max(1.0, float(dur or 4.0)),
            "has_audio": has_audio,
        }

    if images:
        img_url = images[0]["url"]
        ext = f".{images[0].get('ext', 'jpg')}"
        dest_name = f"imp_{uid}{ext}"
        dest_path = SR_MEDIA_DIR / dest_name
        await loop.run_in_executor(None, _download_direct_asset_sync, img_url, dest_path, url)
        return {
            "id": uid,
            "filename": dest_name,
            "name": title[:42],
            "kind": "image",
            "url": f"/api/shortsrank/media/{dest_name}",
            "thumb_url": f"/api/shortsrank/media/{dest_name}",
            "duration": 3.0,
            "has_audio": False,
        }

    raise ValueError("No importable video or image found at that URL.")


def list_or_seed_samples_sync() -> List[Dict[str, Any]]:
    """Return 5 ready-to-use vertical demo clips (using cached clips or fast generated gradient loops)."""
    palette = [
        ("#1d4ed8", "5. Deep Ocean", 5),
        ("#7c3aed", "4. Neon Pulse", 4),
        ("#059669", "3. Emerald Peak", 3),
        ("#d97706", "2. Solar Flare", 2),
        ("#e11d48", "1. Number One", 1),
    ]
    samples: List[Dict[str, Any]] = []
    cached_mp4s = [p for p in CLIPS_DIR.glob("prev_*.mp4") if p.stat().st_size > 20_000][:5]

    for idx, (color, label, rank) in enumerate(palette):
        fname = f"sample_rank_{rank}.mp4"
        dest = SR_MEDIA_DIR / fname
        thumb = SR_MEDIA_DIR / f"sample_rank_{rank}.jpg"
        if not dest.exists() or dest.stat().st_size < 10_000:
            if idx < len(cached_mp4s):
                subprocess.run(
                    [
                        FFMPEG_EXE, "-y", "-ss", "0", "-i", str(cached_mp4s[idx]), "-t", "3.0",
                        "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280",
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-an", "-pix_fmt", "yuv420p", str(dest),
                    ],
                    capture_output=True,
                    timeout=30,
                )
            if not dest.exists() or dest.stat().st_size < 10_000:
                subprocess.run(
                    [
                        FFMPEG_EXE, "-y", "-f", "lavfi", "-i", f"color=c={color}:s=720x1280:r=30:d=3",
                        "-vf", f"drawbox=x=80:y=220:w=560:h=840:color=white@0.08:t=4",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(dest),
                    ],
                    capture_output=True,
                    timeout=20,
                )
        if dest.exists() and (not thumb.exists() or thumb.stat().st_size < 500):
            _make_thumb(dest, thumb)
        samples.append({
            "id": f"sample_{rank}",
            "filename": fname,
            "name": label,
            "kind": "video",
            "source": "sample",
            "rank": rank,
            "label": label.split(". ", 1)[1],
            "url": f"/api/shortsrank/media/{fname}",
            "thumb_url": f"/api/shortsrank/media/{thumb.name}" if thumb.exists() else "",
            "duration": 3.0,
            "has_audio": False,
        })
    return samples


def generate_ai_shot_sync(req: GenerateAIShotRequest) -> Dict[str, Any]:
    """Generate a stylized 9:16 animated motion shot clip cleanly without third-party auth walls."""
    themes = {
        "deep_ocean": ("#0b1d45", "#1d4ed8"),
        "cyber_neon": ("#1e0a3c", "#f43f6b"),
        "emerald_grid": ("#042f2e", "#10b981"),
        "solar_flare": ("#451a03", "#f59e0b"),
        "noir_gold": ("#0d0d12", "#ffd21f"),
    }
    bg_hex, accent_hex = themes.get(req.theme, themes["deep_ocean"])
    uid = uuid.uuid4().hex[:10]
    fname = f"ai_{uid}.mp4"
    thumb_name = f"ai_{uid}.jpg"
    dest = SR_MEDIA_DIR / fname
    thumb = SR_MEDIA_DIR / thumb_name
    dur = max(1.5, min(10.0, float(req.duration)))

    vf = (
        f"drawbox=x=0:y='mod(t*220,1280)':w=720:h=160:color={accent_hex}@0.18:t=fill,"
        f"drawbox=x=64:y=160:w=592:h=960:color={accent_hex}@0.22:t=3"
    )
    proc = subprocess.run(
        [
            FFMPEG_EXE, "-y", "-f", "lavfi", "-i", f"color=c={bg_hex}:s=720x1280:r=30:d={dur:.2f}",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p", str(dest),
        ],
        capture_output=True, text=True, timeout=30,
    )
    if proc.returncode != 0 or not dest.exists():
        raise RuntimeError(f"AI shot render failed: {proc.stderr[-300:]}")
    _make_thumb(dest, thumb)
    clean_name = re.sub(r"\s+", " ", req.prompt).strip()[:36] or "AI Shot"
    return {
        "id": uid,
        "filename": fname,
        "name": clean_name,
        "kind": "video",
        "source": "ai",
        "url": f"/api/shortsrank/media/{fname}",
        "thumb_url": f"/api/shortsrank/media/{thumb_name}" if thumb.exists() else "",
        "duration": dur,
        "has_audio": False,
    }


_EMOJI_RE = re.compile(
    r"([\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E0-\U0001F1FF]"
    r"(?:\uFE0F|\u200D[\U0001F300-\U0001FAFF\U00002600-\U000027BF])*)"
)


def _ass_esc_keep_emoji(txt: str, restore_color: str, restore_bord: int = 4, restore_shad: int = 2) -> str:
    """Escape ASS text while stripping tint/outline from emojis so their original colors remain intact."""
    parts = _EMOJI_RE.split(txt or "")
    out = []
    for i, part in enumerate(parts):
        if not part:
            continue
        if i % 2 == 1:
            out.append(
                f"{{\\1c&H00FFFFFF&\\3a&HFF&\\bord0\\shad0}}{_ass_esc(part)}"
                f"{{\\1c{restore_color}\\3a&H00&\\bord{restore_bord}\\shad{restore_shad}}}"
            )
        else:
            out.append(_ass_esc(part))
    return "".join(out)


def _ass_esc(txt: str) -> str:
    return (txt or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def _build_shortsrank_ass(req: ShortsRankRenderRequest, total_dur: float, out_path: Path) -> None:
    ht = req.hook_title
    rk = req.ranking
    cp = req.captions

    font_map = {
        "Archivo": "Arial Black",
        "Rubik": "Segoe UI",
        "Anton": "Impact",
        "Bebas": "Impact",
    }
    # libass sizes fonts by (usWinAscent + usWinDescent) while CSS uses unitsPerEm
    font_scale_map = {
        "Arial Black": 1.4102,
        "Segoe UI": 1.3301,
        "Impact": 1.2197,
    }
    def _ass_size(css_px: float, ass_font: str) -> int:
        return max(12, int(round(float(css_px) * font_scale_map.get(ass_font, 1.33))))

    ht_font = font_map.get(ht.font, "Arial Black")
    ht_fg = _hex_to_ass_color(ht.text_color)
    ht_hl = _hex_to_ass_color(ht.highlight_color)

    ht_margin_v = max(24, int(round(1920 * (ht.height_pct / 100.0))))
    seg_margin_v = max(24, int(round(1920 * (rk.segment_height_pct / 100.0))))
    cap_margin_v = max(24, int(round(1920 * (cp.height_pct / 100.0))))
    cd_margin_v = int(round(1920 * 0.30))

    cap_font = font_map.get(cp.font, "Arial Black")
    cap_ass_size = _ass_size(cp.size, cap_font)
    ht_ass_size = _ass_size(ht.size, ht_font)
    seg_ass_size = _ass_size(rk.segment_size, ht_font)
    cd_ass_size = _ass_size(rk.list_size, "Segoe UI")
    cap_fg = _hex_to_ass_color(cp.text_color)
    cap_spoken = _hex_to_ass_color(cp.spoken_color)
    cap_ol = _hex_to_ass_color(cp.outline_color)
    cap_back = _hex_to_ass_color(cp.backing_color, "18" if cp.backing == "bar" else "08")
    cap_shadow = 2 if cp.drop_shadow else 0
    # Use Alignment=8 (top-center) for HookTitle, SegLabel, and SRCaption to match CSS top:% positioning
    if cp.backing == "bar":
        cap_style = f"Style: SRCaption,{cap_font},{cap_ass_size},{cap_fg},{cap_spoken},{cap_back},{cap_back},-1,0,0,0,100,100,0,0,3,{max(10, cp.outline + 8)},{cap_shadow},8,65,65,{cap_margin_v},1"
    else:
        cap_style = f"Style: SRCaption,{cap_font},{cap_ass_size},{cap_fg},{cap_spoken},{cap_ol},{cap_back},-1,0,0,0,100,100,0,0,1,{cp.outline},{cap_shadow},8,65,65,{cap_margin_v},1"

    cd_fg = _hex_to_ass_color(rk.list_text_color)
    cd_style = f"Style: RankList,Segoe UI,{cd_ass_size},{cd_fg},{ht_hl},&H00000000,&H88000000,-1,0,0,0,100,100,0,0,1,4,2,7,65,65,{cd_margin_v},1"
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: HookTitle,{ht_font},{ht_ass_size},{ht_fg},{ht_hl},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,{ht.outline},2,8,76,76,{ht_margin_v},1
Style: RankBadge,Segoe UI,58,&H00FFFFFF,&H00FFFFFF,{_hex_to_ass_color('#FF4500','00')},{_hex_to_ass_color('#FF4500','00')},-1,0,0,0,100,100,0,0,3,16,0,9,54,54,86,1
Style: SegLabel,{ht_font},{seg_ass_size},{ht_fg},{ht_hl},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,{max(3, ht.outline // 2)},2,8,76,76,{seg_margin_v},1
{cd_style}
{cap_style}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: List[str] = []

    # 1. Hook Title (uppercase to match CSS .sr-overlay-hook, held until end when hold_sec<=0 or ranking is On)
    if ht.enabled and ht.text.strip():
        hold_end = total_dur if rk.enabled else (total_dur if ht.hold_sec <= 0 else min(total_dur, ht.hold_sec))
        words = ht.text.strip().upper().split()
        hl_set = set(ht.highlighted_words or [])
        parts = []
        for idx, w in enumerate(words):
            if idx in hl_set:
                ew = _ass_esc_keep_emoji(w, ht_hl, ht.outline, 2)
                parts.append(f"{{\\1c{ht_hl}}}{ew}{{\\1c{ht_fg}}}")
            else:
                parts.append(_ass_esc_keep_emoji(w, ht_fg, ht.outline, 2))
        fade = "{\\fad(0,280)}" if (not rk.enabled and hold_end < total_dur) else ""
        events.append(f"Dialogue: 4,0:00:00.00,{_format_ass_time(hold_end)},HookTitle,,0,0,0,,{fade}{' '.join(parts)}")

    # 2. Ranking overlays per clip segment
    if rk.enabled and req.clips:
        cursor = 0.0
        clip_spans: List[Tuple[float, float, SRClipItem]] = []
        for c in req.clips:
            d = max(0.4, float(c.duration))
            clip_spans.append((cursor, cursor + d, c))
            cursor += d

        for idx, (cs, ce, c) in enumerate(clip_spans):
            if rk.show_badge:
                events.append(f"Dialogue: 5,{_format_ass_time(cs)},{_format_ass_time(ce)},RankBadge,,0,0,0,,#{c.rank}")
            if rk.show_segment_label and (c.label or "").strip():
                seg_ol = max(3, ht.outline // 2)
                lbl = _ass_esc_keep_emoji(f"{c.rank}. {c.label.strip()}", ht_fg, seg_ol, 2)
                events.append(f"Dialogue: 4,{_format_ass_time(cs)},{_format_ass_time(ce)},SegLabel,,0,0,0,,{lbl}")
            if rk.show_countdown_list:
                # Emit each row with explicit \pos(65, y) for exact line spacing control
                line_step = int(round(rk.list_size * 1.15 + max(0, rk.list_line_spacing)))
                for j, (_, _, item) in enumerate(clip_spans):
                    row_y = cd_margin_v + j * line_step
                    if j <= idx:
                        row_color = ht_hl if j == idx else cd_fg
                        txt = _ass_esc_keep_emoji(item.label.strip() or f"Clip {item.rank}", row_color, 4, 2)
                        row_str = f"{{\\pos(65,{row_y})\\1c{row_color}}}{item.rank}. {txt}"
                    else:
                        row_str = f"{{\\pos(65,{row_y})\\alpha&H80&}}{item.rank}."
                    events.append(f"Dialogue: 3,{_format_ass_time(cs)},{_format_ass_time(ce)},RankList,,0,0,0,,{row_str}")

    # 3. Captions (exact per-word active highlighting matching live preview!)
    if cp.enabled and cp.items:
        for item in cp.items:
            t = (item.text or "").strip()
            if not t:
                continue
            if cp.uppercase:
                t = t.upper()
            s_t = max(0.0, float(item.start))
            e_t = max(s_t + 0.2, float(item.end))
            words = t.split()
            if len(words) > 0 and (cp.spoken_color.lower() != cp.text_color.lower() or cp.backing == "word"):
                w_dur = (e_t - s_t) / len(words)
                for active_idx in range(len(words)):
                    ws = s_t + active_idx * w_dur
                    we = e_t if active_idx == len(words) - 1 else (s_t + (active_idx + 1) * w_dur)
                    rendered = []
                    for j, w in enumerate(words):
                        if j == active_idx:
                            if cp.backing == "word":
                                ew = _ass_esc_keep_emoji(w, cap_spoken, 12, 0)
                                rendered.append(
                                    f"{{\\1c{cap_spoken}\\3c{cap_back}\\4c{cap_back}\\bord12\\shad0}}{ew}"
                                    f"{{\\1c{cap_fg}\\3c{cap_ol}\\bord{cp.outline}\\shad{cap_shadow}}}"
                                )
                            else:
                                ew = _ass_esc_keep_emoji(w, cap_spoken, cp.outline, cap_shadow)
                                rendered.append(f"{{\\1c{cap_spoken}}}{ew}{{\\1c{cap_fg}}}")
                        else:
                            rendered.append(_ass_esc_keep_emoji(w, cap_fg, cp.outline, cap_shadow))
                    events.append(
                        f"Dialogue: 6,{_format_ass_time(ws)},{_format_ass_time(we)},SRCaption,,0,0,0,,{' '.join(rendered)}"
                    )
            else:
                events.append(f"Dialogue: 6,{_format_ass_time(s_t)},{_format_ass_time(e_t)},SRCaption,,0,0,0,,{_ass_esc_keep_emoji(t, cap_fg, cp.outline, cap_shadow)}")

    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def _render_shortsrank_sync(req: ShortsRankRenderRequest) -> Dict[str, Any]:
    if not req.clips:
        raise ValueError("Add at least one clip to the timeline before rendering.")

    uid = uuid.uuid4().hex[:10]
    work = SR_WORK_DIR / uid
    work.mkdir(parents=True, exist_ok=True)
    ass_path = work / "shortsrank.ass"
    out_filename = f"shortsrank_{uid}.mp4"
    out_path = SR_RENDERS_DIR / out_filename

    total_dur = sum(max(0.4, float(c.duration)) for c in req.clips)
    _build_shortsrank_ass(req, total_dur, ass_path)

    bg_hex = req.canvas_bg.strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", bg_hex):
        bg_hex = "000000"

    cmd: List[str] = [FFMPEG_EXE, "-y", "-threads", "0"]
    filter_parts: List[str] = []
    v_labels: List[str] = []
    a_labels: List[str] = []

    input_idx = 0
    for idx, clip in enumerate(req.clips):
        safe_name = Path(clip.filename).name
        clip_path = SR_MEDIA_DIR / safe_name
        if not clip_path.exists():
            raise ValueError(f"Timeline media file missing: {safe_name}")
        dur = max(0.4, float(clip.duration))
        spd = max(0.5, min(4.0, float(clip.speed or 1.0)))
        if clip.kind == "image":
            cmd.extend(["-loop", "1", "-t", f"{dur:.3f}", "-i", str(clip_path)])
            has_aud = False
            pts_prefix = ""
        else:
            src_dur = dur * spd
            cmd.extend(["-ss", f"{max(0.0, clip.trim_start):.3f}", "-t", f"{src_dur:.3f}", "-i", str(clip_path)])
            _, has_aud = (0.0, False) if clip.muted else _probe_media_info(clip_path)
            pts_prefix = f"setpts=PTS/{spd:.3f}," if abs(spd - 1.0) > 0.01 else ""

        if req.clip_fit == "fit":
            v_chain = (
                f"[{input_idx}:v]{pts_prefix}fps=30,scale=1080:1920:force_original_aspect_ratio=decrease:flags=bicubic,"
                f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=#{bg_hex},setsar=1[v{idx}]"
            )
        else:
            v_chain = (
                f"[{input_idx}:v]{pts_prefix}fps=30,scale=1080:1920:force_original_aspect_ratio=increase:flags=bicubic,"
                f"crop=1080:1920,setsar=1[v{idx}]"
            )
        filter_parts.append(v_chain)
        v_labels.append(f"[v{idx}]")

        if has_aud and not clip.muted:
            tempo_chain = ""
            if abs(spd - 1.0) > 0.01:
                rem = spd
                parts = []
                while rem > 2.0:
                    parts.append("atempo=2.0")
                    rem /= 2.0
                parts.append(f"atempo={rem:.3f}")
                tempo_chain = ",".join(parts) + ","
            filter_parts.append(f"[{input_idx}:a]{tempo_chain}aresample=44100,aformat=channel_layouts=stereo,atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[a{idx}]")
            a_labels.append(f"[a{idx}]")
        else:
            # Silent audio chunk matching clip duration so concat stays aligned
            cmd.extend(["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])
            sil_idx = input_idx + 1
            a_labels.append(f"[{sil_idx}:a]")
            input_idx += 1

        input_idx += 1

    concat_inputs = "".join(f"{v}{a}" for v, a in zip(v_labels, a_labels))
    filter_parts.append(f"{concat_inputs}concat=n={len(req.clips)}:v=1:a=1[vcat][acat]")
    filter_parts.append("[vcat]ass=shortsrank.ass[vout]")

    # Mix optional Voiceover track
    if req.voiceover_filename:
        vo_path = SR_MEDIA_DIR / Path(req.voiceover_filename).name
        if vo_path.exists() and vo_path.stat().st_size > 256:
            cmd.extend(["-i", str(vo_path)])
            vo_idx = input_idx
            filter_parts.append(f"[{vo_idx}:a]aresample=44100,volume={req.voiceover_volume:.2f}[avo]")
            filter_parts.append("[acat][avo]amix=inputs=2:duration=first:dropout_transition=0[aout]")
            a_map = "[aout]"
        else:
            a_map = "[acat]"
    else:
        a_map = "[acat]"

    encoder = _detect_hw_encoder()
    base_cmd = cmd + ["-filter_complex", ";".join(filter_parts), "-map", "[vout]", "-map", a_map]
    tail_args = ["-t", f"{total_dur:.3f}", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out_path)]

    proc = subprocess.run(base_cmd + _video_encode_args(encoder, is_4k=False) + tail_args, cwd=str(work), capture_output=True, text=True, timeout=240)
    if proc.returncode != 0 and encoder != "libx264":
        out_path.unlink(missing_ok=True)
        proc = subprocess.run(base_cmd + _video_encode_args("libx264", is_4k=False) + tail_args, cwd=str(work), capture_output=True, text=True, timeout=240)
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"ShortsRank render error: {proc.stderr[-500:]}")

    size_bytes = out_path.stat().st_size
    return {
        "filename": out_filename,
        "preview_url": f"/api/shortsrank/renders/{out_filename}",
        "download_url": f"/api/shortsrank/renders/{out_filename}?download=1",
        "duration": round(total_dur, 2),
        "size_bytes": size_bytes,
    }


async def render_shortsrank_video(req: ShortsRankRenderRequest) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _render_shortsrank_sync, req)
