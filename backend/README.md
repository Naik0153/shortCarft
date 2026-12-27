# ShortCraft Backend (FastAPI + FFmpeg + yt-dlp + Redis)

Python FastAPI backend powering **Shorts Studio** (`/`), **ShortsRank** (`/shortsrank`), and **ShortCraft Video Downloader** (`/downloader`).

## Modules

- **`main.py`**: FastAPI application, `SelectiveGZipMiddleware` (compresses JSON/HTML/CSS/JS while leaving media Range streams uncompressed), no-cache middleware for frontend assets, rate-limit handler, and REST endpoints.
- **`youtube_service.py`**: Uses `yt-dlp` (with Node.js EJS solver and optional `resolve_cookies_file()` support) to fetch metadata, Most-Replayed heatmaps, license info, and `json3`/`vtt` word-level transcripts; keeps YouTube Shorts at full original duration (`full-short`) and auto-flags vertical/Shorts scale (`is_short`), plus 19-language translation.
- **`render_service.py`**: Uses `yt-dlp` + bundled `ffmpeg.exe` (`imageio-ffmpeg`) to render **4K UHD (`2160×3840`)** and `1080p` vertical MP4s with `.ass` word-highlighted captions, Unicode font mapping, `Original Scale` / `Full Screen (9:16)` / `Fit + Soft Blur` framing, sub-pixel `zoompan`, creator watermark & handle overlays, studio audio compression, `-14 LUFS` loudness normalization, and `.jpg` thumbnail extraction.
- **`shortsrank_service.py`**: Powers ShortsRank AI narration (`edge_tts` + Windows `System.Speech` offline fallback), procedural 9:16 `AI Shots`, media upload & public link import, starter sample seeding, per-clip speed (`setpts` / `atempo`), explicit countdown line spacing (`\pos`), emoji color preservation (`_ass_esc_keep_emoji`), and CSS-matched libass `Fontsize` rendering.
- **`downloader_service.py`**: Inspects and downloads public media (`MP4`, `MP3`, `GIF`, images) across YouTube, Reddit, Instagram, Pinterest, RedGifs, Imgur, Giphy, Streamable, and Suno AI.
- **`cache_service.py`**: Redis client (`REDIS_URL`) with automatic reconnection and thread-safe in-memory TTL fallback (`512`-entry cap).
- **`rate_limiter.py`**: Redis `INCR` + `EXPIRE` rate limiter with in-memory deque fallback.
- **`storage_service.py`** / **`db_service.py`**: Optional Cloudflare R2 storage and Supabase/SQLite video metadata persistence.

## Key API Endpoints

- `GET /api/health` — Service health, `cache.backend`, and optional integration flags.
- **Shorts Studio**: `POST /api/analyze`, `POST /api/translate-captions`, `POST /api/preview-clip`, `POST /api/upload-audio`, `POST /api/render`, `POST /api/render/batch`, `GET /api/jobs/{job_id}`, `GET /api/media/...`
- **ShortsRank**: `POST /api/shortsrank/tts`, `POST /api/shortsrank/generate-ai`, `POST /api/shortsrank/upload-media`, `POST /api/shortsrank/import-link`, `GET /api/shortsrank/samples`, `POST /api/shortsrank/render`, `GET /api/shortsrank/media/{filename}`, `GET /api/shortsrank/renders/{filename}`
- **Downloader**: `POST /api/downloader/inspect`, `POST /api/downloader/prepare`, `GET /api/downloader/files/{filename}`

## Optional Local YouTube Cookies Configuration

YouTube cookies are **strictly optional** and intended only for controlled local development. The server starts and operates normally with no `cookies.txt` and an empty `YOUTUBE_COOKIES_FILE` value. Public visitors are never asked to supply cookies, and cookies/secrets are never exposed to frontend routes, logs, or API responses. For local development only, you may set `YOUTUBE_COOKIES_FILE` (or `YOUTUBE_COOKIES_FROM_BROWSER`, e.g. `brave` or `chrome`) in `backend/.env`. When YouTube denies unauthenticated access (e.g., bot/sign-in verification), endpoints return a controlled `400` error without crashing the server or affecting unrelated workspaces.
