# ShortCraft Backend (FastAPI + FFmpeg 4K + Redis + Supabase + R2 + Stripe)

Python FastAPI backend powering YouTube ingestion, 4K vertical MP4 rendering, Redis caching, Supabase auth/PostgreSQL persistence, Cloudflare R2 media uploads, and Stripe credit billing.

## Modules

- **`main.py`**: FastAPI application, dependency-injected auth (`require_user`), rate-limit & credit-exhaustion (`402`) exception handlers, no-cache middleware for frontend assets, and REST endpoints.
- **`cache_service.py`**: Redis client (`REDIS_URL`) with automatic reconnection and thread-safe in-memory TTL fallback (`512`-entry cap) when no Redis server is reachable.
- **`db_service.py`**: Dual-mode persistence supporting **Supabase Auth + PostgREST** in production and **SQLite (`cache/shortcraft.db`)** locally. Handles signup/login, monthly credit resets + rollover, atomic credit deduction, 80%/100% usage alerts, transaction ledger, and video/clip metadata.
- **`plans.py`**: Plan definitions (`free`, `pro`, `team`), top-up packs (`topup_250`, `topup_1000`), credit cost table, and strict disposable-email domain & subdomain validation (`DISPOSABLE_EMAIL_DOMAINS`).
- **`rate_limiter.py`**: Redis `INCR` + `EXPIRE` atomic rate limiter (with in-memory deque fallback) protecting auth, analysis, translation, and render endpoints.
- **`youtube_service.py`**: Uses `yt-dlp` (with Node.js EJS solver) to fetch metadata, YouTube Most-Replayed heatmaps, license info (`Creative Commons` vs `Standard`), and `json3`/`vtt` word-level transcripts; supports `virality`, `chronological`, `sequential`, and `heatmap` divide orders plus 19-language translation.
- **`render_service.py`**: Uses `yt-dlp` + bundled `ffmpeg.exe` (`imageio-ffmpeg`) to render **4K UHD (`2160×3840`)** and `1080p` vertical MP4s with `.ass` word-highlighted captions, Unicode font mapping (`Nirmala UI`, `Microsoft YaHei`, `Yu Gothic`, `Malgun Gothic`, `Tahoma`), permanent Free-plan watermark, `hqdn3d` + `cas` sharpening, color looks, motion pulse, studio voice compression (`acompressor`), `-14 LUFS` loudness normalization, and `.jpg` thumbnail extraction.
- **`storage_service.py`**: Uploads `originals/`, `clips/`, and `thumbnails/` to **Cloudflare R2** via `boto3` S3v4 API, returning public or 7-day presigned URLs (with local `/api/media/...` fallback).
- **`billing_service.py`**: Stripe Checkout sessions, Customer Portal sessions, and webhook handler (`checkout.session.completed`, `invoice.paid`, `customer.subscription.deleted`).

## Redis Cache Keys & TTLs

| Key Pattern | Purpose | TTL |
| --- | --- | --- |
| `shortcraft:analyze:<hash>` | YouTube metadata, heatmap, transcript & clips | `6h` (`21600s`) |
| `shortcraft:tx:<hash>` | Translated caption lines per target language | `24h` (`86400s`) |
| `shortcraft:preview:<hash>` | Prepared MP4 preview URL | `6h` (`21600s`) |
| `shortcraft:profile:<user_id>` | Authenticated user profile & credit balance | `60s` (invalidated on credit change) |
| `shortcraft:sb_auth_token:<hash>` | Supabase bearer token -> `user_id` mapping | `45s` |
| `shortcraft:job:<job_id>` | Render job progress, status & output URLs | `1h` (`3600s`) |
| `shortcraft:plans:v1` | Plans, top-ups & pricing config | `5m` (`300s`) |
| `shortcraft:rl:<scope>` | Rate-limit request counters | Window (`60s`) |

## Key API Endpoints

- `GET /api/health` — Returns service health, `cache.backend` (`redis` or `memory-fallback`), and integration flags (`supabase_configured`, `r2_configured`, `stripe_configured`).
- `POST /api/auth/signup` / `POST /api/auth/login` / `GET /api/auth/me`
- `GET /api/plans` / `GET /api/billing/transactions` / `GET /api/library/clips`
- `POST /api/billing/checkout` / `POST /api/billing/portal` / `POST /api/webhooks/stripe`
- `POST /api/analyze` *(1 credit)*
- `POST /api/translate-captions` *(1 credit)*
- `POST /api/preview-clip` / `POST /api/upload-audio`
- `POST /api/render` *(1 credit)* / `POST /api/render/batch` *(1 credit per clip)* / `GET /api/jobs/{job_id}`

## Running Tests

```powershell
.\.venv\Scripts\python.exe -u test_pipeline.py
.\.venv\Scripts\python.exe -u test_saas_e2e.py
```
