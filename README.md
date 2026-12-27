# ShortCraft.4K — Open Vertical Shorts, Ranking & Downloader Suite

Turn YouTube links, public social media clips, and uploaded footage into **4K UHD (`2160×3840`)** or **1080p (`1080×1920`)** vertical Shorts with **zero sign-in walls or credit limits**.

## Workspaces

1. **Shorts Studio (`/`)** — YouTube to 4K Vertical Shorts Maker
   - Extracts viral 60s moments (or keeps **YouTube Shorts** at their full **original duration** and **Original Scale** automatically).
   - 19-language caption translation + bilingual dual captions, 6 caption presets, Hook Banner styling, creator watermark & handle customization (with free removal toggle).
   - Screen framing (`Full Screen 9:16`, `Fit + Soft Blur`, `Original Scale`, zoom in/out, X/Y pan), jitter-free export, voiceover mic/file mix, and batch Top-3 4K MP4 export.
2. **ShortsRank (`/shortsrank`, `/studio`)** — Vertical Ranking & Facts Shorts Studio
   - Build Top-N countdown & facts Shorts with **Script & voice** (`edge_tts` / offline Windows SAPI `AI read`, mic recording, audio upload), **Media** (`AI Shots` procedural 9:16 generator, drag-and-drop `Upload`, public `Link` import, starter `Samples`), and **Ranking** (`#N` badge, `Segment label`, `Countdown list` with configurable **Text size**, **Line space**, **Text colour**, and native-color emoji preservation).
   - **Captions** (`Clean`, `Karaoke`, `Boxed`, `Minimal` presets, custom font/size/words-per-line/outline/backing/colors, `.SRT` export, clickable timestamp lines) & **Canvas & title** (Hook Title held until end of video by default, tap-to-highlight words).
   - **Timeline & Clip Inspector** (`Ctrl+Z` / `Undo`, `Split`, `Delete`, `Fit to voiceover`, drag-and-drop reorder, **Speed of clip** `1×` / `1.5×` / `2×`, hold duration, start offset, mute/unmute) + `1080×1920` FFmpeg MP4 export matching preview metrics 1:1.
3. **ShortCraft Video Downloader (`/downloader`)** — Multi-Platform Media Downloader
   - Inspect and download public videos, audio (`MP3`), animated `GIF`s, and images from **YouTube**, **Reddit**, **Instagram**, **Pinterest**, **RedGifs**, **Imgur**, **Giphy**, **Streamable**, and **Suno AI**.

## Architecture Overview

```text
viral-shorts-app/
├── start.ps1                        # One-command Windows launcher (uvicorn on :8000)
├── README.md                        # Project overview & setup
├── backend/
│   ├── README.md                    # Backend modules & API endpoints
│   ├── main.py                      # FastAPI routes, Range-friendly GZip bypass & no-cache middleware
│   ├── youtube_service.py           # yt-dlp metadata/heatmap/transcripts, Shorts preservation, 19-lang translation
│   ├── render_service.py            # FFmpeg 4K (2160×3840) & 1080p render, sub-pixel zoompan & thumbnails
│   ├── shortsrank_service.py        # ShortsRank TTS, AI shots, ASS parity renderer & clip speed
│   ├── downloader_service.py        # 8-platform + YouTube inspector & MP4/MP3/GIF preparer
│   ├── cache_service.py             # Redis TTL cache (with in-memory fallback)
│   ├── storage_service.py           # Optional Cloudflare R2 uploader
│   ├── rate_limiter.py              # Redis-backed / in-memory rate limiter
│   └── .env.example                 # Optional configuration template
└── frontend/
    ├── index.html                   # Shorts Studio (/)
    ├── shortsrank.html              # ShortsRank Studio (/shortsrank, /studio)
    ├── downloader.html              # ShortCraft Video Downloader (/downloader)
    ├── styles.css                   # Shared ShortCraft Dark/Light theme (Shorts Studio & Downloader)
    ├── shortsrank.css               # ShortsRank Dark/Light theme matching Shorts Studio
    ├── app.js                       # Shorts Studio client logic
    ├── shortsrank.js                # ShortsRank preview engine, timeline, undo & export
    └── downloader.js                # Multi-platform downloader client logic
```

## Quick Start (Local Development)

1. **Prerequisites**: Python `3.11+` (with `backend/.venv`), Node.js `18+` (for `yt-dlp` EJS solver), and optionally Redis (`redis://127.0.0.1:6379/0` — automatically falls back to in-memory TTL caching when offline).
2. **Configure environment (optional)**:
   ```powershell
   Copy-Item backend\.env.example backend\.env
   ```
   - Optional AI ranking/translation keys: `GEMINI_API_KEY` or `OPENAI_API_KEY`.
   - **Optional local-development YouTube cookies**: Cookies are **never** required to start or use the app, and public website visitors are never asked for cookies (a remote server cannot read a visitor's local Chrome/Brave/Edge profile). For local testing only, a developer may optionally set `YOUTUBE_COOKIES_FILE` (or `YOUTUBE_COOKIES_FROM_BROWSER`) in `backend/.env` when authorized to use that session. Note that YouTube may still deny unauthenticated access on certain URLs; when blocked, ShortCraft returns a controlled error without affecting ShortsRank uploads, AI Shots, or other downloader platforms.
3. **Start the server**:
   ```powershell
   .\start.ps1
   ```
4. Open:
   - **Shorts Studio**: `http://127.0.0.1:8000/`
   - **ShortsRank**: `http://127.0.0.1:8000/shortsrank`
   - **Downloader**: `http://127.0.0.1:8000/downloader`
