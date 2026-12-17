import asyncio
import subprocess
import tempfile
import time
from pathlib import Path

from models import (
    AnalyzeRequest,
    CaptionStyle,
    HeatmapPoint,
    TranscriptSegment,
    TranslateCaptionsRequest,
    WordTimestamp,
)
from render_service import FFMPEG_EXE, generate_ass_subtitles
from youtube_service import (
    _apply_clip_order,
    _heuristic_score_clips,
    _sequential_divide_clips,
    extract_video_id,
    translate_transcript_segments,
)


def run_tests():
    assert extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=10") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/shorts/abcDEF12345") == "abcDEF12345"
    print("1. URL extraction passed.")

    segs = []
    t = 0.0
    sample_lines = [
        "Why nobody talks about this massive productivity mistake in 2026?",
        "Most people waste three hours every morning checking notifications.",
        "Here is the simple rule that changed everything for our team.",
        "First you block ninety minutes before opening any inbox or chat.",
        "Studies show deep focus increases output by forty percent instantly.",
        "Let us look at a second example from yesterday's build session.",
        "That is why top creators guard their morning energy closely.",
    ]
    for line in sample_lines:
        dur = 4.2
        words_raw = line.split()
        step = dur / len(words_raw)
        words = [
            WordTimestamp(word=w, start=round(t + i * step, 2), end=round(t + (i + 1) * step, 2))
            for i, w in enumerate(words_raw)
        ]
        segs.append(TranscriptSegment(start=t, end=t + dur, text=line, words=words))
        t += dur + 0.3

    heatmap = [HeatmapPoint(start_time=0.0, end_time=10.0, value=0.92)]
    clips = _heuristic_score_clips(
        segs,
        heatmap,
        t,
        AnalyzeRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", clip_length_pref="short", max_clips=3),
    )
    assert len(clips) >= 1
    assert len(clips[0].social_kit.title_options) == 3

    seq_clips = _sequential_divide_clips(
        segs,
        heatmap,
        t,
        AnalyzeRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", clip_length_pref="short", max_clips=3, clip_order="sequential"),
    )
    assert len(seq_clips) >= 1
    assert seq_clips[0].start <= seq_clips[-1].start
    assert seq_clips[0].title.startswith("Part 1:")
    ordered_chrono = _apply_clip_order(list(clips), "chronological")
    assert all(ordered_chrono[k].start <= ordered_chrono[k + 1].start for k in range(len(ordered_chrono) - 1))
    print(f"2. Heuristic + Sequential Divide + Social SEO Kit passed: {len(seq_clips)} sequential part(s), top score={clips[0].virality_score}")

    # Test multi-language translation (Hindi + Bilingual)
    tx_resp = asyncio.run(
        translate_transcript_segments(
            TranslateCaptionsRequest(target_lang="hi", bilingual=True, segments=segs[:2])
        )
    )
    assert len(tx_resp.segments) == 2
    assert tx_resp.segments[0].secondary_text == segs[0].text
    assert len(tx_resp.segments[0].words) >= 3
    print(f"3. Multi-language translation (hi, bilingual=True) passed: {tx_resp.segments[0].text}")

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        src = td_path / "test_src.mp4"
        vo = td_path / "vo.wav"
        subprocess.run(
            [
                FFMPEG_EXE, "-y",
                "-f", "lavfi", "-i", "testsrc=duration=2.5:size=1280x720:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2.5",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(src),
            ],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                FFMPEG_EXE, "-y",
                "-f", "lavfi", "-i", "sine=frequency=660:duration=2.0",
                str(vo),
            ],
            check=True,
            capture_output=True,
        )

        ass = td_path / "captions.ass"
        style = CaptionStyle(
            preset="opus_classic",
            language="hi",
            bilingual=True,
            power_word_highlight=True,
            show_hook_banner=True,
            hook_banner_text="THE BIG SECRET",
            watermark_text="@MyStudio",
            credit_text="Source: @OriginalCreator",
        )
        generate_ass_subtitles(tx_resp.segments[:1], 0.0, 2.5, style, ass, pacing_speed=1.04)
        ass_text = ass.read_text(encoding="utf-8")
        assert "Nirmala UI" in ass_text
        assert "Source: @OriginalCreator" in ass_text
        assert "BilingualSub" in ass_text

        t1 = time.time()
        out1 = td_path / "out_multilang_remix.mp4"
        final_dur = 2.5 / 1.04
        fc = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=1080:1920:x='(iw-1080)*0.500':y='(ih-1920)/2',setsar=1,"
            "eq=contrast=1.06:saturation=1.10:brightness=0.01,unsharp=5:5:0.35,"
            "setpts=PTS/1.0400,"
            "scale=w='trunc(1080*(1+0.08*max(0,1-t/2.5))/2)*2':"
            "h='trunc(1920*(1+0.08*max(0,1-t/2.5))/2)*2':eval=frame:flags=lanczos,"
            "crop=1080:1920[vbase];"
            f"[vbase][1:v]overlay=x='-1080+1080*min(1,t/{final_dur:.3f})':y=0:shortest=1,ass=captions.ass[vout];"
            "[0:a]atempo=1.0400,volume=0.30[asrc];"
            "[2:a]loudnorm=I=-14:TP=-1.5:LRA=11[avo];"
            "[asrc][avo]amix=inputs=2:duration=first:dropout_transition=0[aout]"
        )
        proc1 = subprocess.run(
            [
                FFMPEG_EXE, "-y", "-i", str(src),
                "-f", "lavfi", "-t", f"{final_dur:.3f}", "-i", "color=c=#22C55E:s=1080x10:r=30",
                "-i", str(vo),
                "-filter_complex", fc,
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out1),
            ],
            cwd=str(td_path),
            capture_output=True,
            text=True,
        )
        assert proc1.returncode == 0, proc1.stderr[-600:]
        print(f"4. Multi-lang Bilingual + Attribution + Remix + Voiceover Mix passed ({out1.stat().st_size} bytes) in {time.time() - t1:.1f}s")


if __name__ == "__main__":
    run_tests()
