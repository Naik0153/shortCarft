# ShortCraft — Turn YouTube Videos into Ready-to-Share Shorts

Turn any YouTube video URL into 60-second **1080×1920 MP4** vertical Shorts with multi-language animated captions, audience replay detection, visual & audio enhancement, and copyright-safety attribution tools.

## Features
- **60s Short Default + Divide & Order Modes**:
  - `Best Moments First` (Virality Score), `Story Order (Start → End)`, `Sequential Split (Part 1, 2, 3...)`, and `Most Replayed Peaks First`.
  - Built-in **Hook + YouTube Most-Replayed Heatmap** engine (zero API key required) plus optional **Gemini** or **OpenAI** AI curation.
- **Multi-Language & Bilingual Captions (19 Languages)**:
  - Translate captions into Spanish, Hindi, French, German, Portuguese, Arabic, Japanese, Korean, Chinese, Tamil, Telugu, Bengali, Urdu, and more—with optional **Bilingual Dual Captions** and automatic Unicode font selection.
- **Visual & Sound Enhancement**:
  - Curated looks (`Vivid Creator`, `Warm Cinema`, `Crisp Studio`, `Original`), FFmpeg `hqdn3d` + `cas` HD sharpening, opening hook zoom + engagement motion pulse, studio voice compression (`acompressor`), and `-14 LUFS` loudness normalization.
- **Copyright Safety & Transformative Remix**:
  - Detects YouTube video license (`Creative Commons` vs `Standard License`), auto-adds original creator attribution (`Source: @Channel`), and lets you record or upload voice commentary mixed over ducked original audio.
- **Batch Export & Social SEO Copy**:
  - One-click **Export Top 3** queue and ready-to-copy titles, descriptions, hashtags, and pinned comment prompts.

## Quick Start (Windows)
1. Ensure **Python 3.11+** and **Node.js** (used by `yt-dlp` for YouTube JS challenge solving) are installed.
2. Run:
   ```powershell
   .\start.ps1
   ```
3. Open `http://127.0.0.1:8000` in your browser.
