# ShortCraft — 4K Vertical Shorts Studio

Turn any YouTube video URL into **60-second 4K UHD (`2160×3840`)** vertical Shorts with multi-language animated captions, audience replay detection, copyright-safety & attribution tools, Redis caching, Supabase auth/PostgreSQL, Cloudflare R2 storage, and Stripe credit billing.

## Architecture Overview

```
viral-shorts-app/
├── start.ps1                  # One-command Windows launcher (uvicorn on :8000)
├── README.md                  # Project overview & setup
├── backend/                   # FastAPI + FFmpeg 4K + Redis + Supabase + R2 + Stripe
│   ├── README.md              # Backend module & API documentation
│   ├── main.py                # API routes, auth middleware, no-cache static serving
│   ├── cache_service.py       # Redis TTL cache (with automatic in-memory fallback)
│   ├── db_service.py          # Supabase Auth + PostgREST (with SQLite local fallback)
│   ├── storage_service.py     # Cloudflare R2 S3-compatible uploader (originals, clips, thumbs)
│   ├── billing_service.py     # Stripe Checkout, Customer Portal & Webhook handler
│   ├── youtube_service.py     # yt-dlp metadata/heatmap/transcripts + 19-lang translation
│   ├── render_service.py      # FFmpeg 4K (2160×3840) & 1080p render + thumbnail extraction
│   ├── plans.py               # Plans (Free/Pro/Team), top-ups, disposable-email blocker
│   ├── rate_limiter.py        # Redis-backed sliding/fixed window rate limiter
│   ├── supabase_schema.sql    # PostgreSQL tables, RLS policies & 50-credit signup trigger
│   └── .env.example           # Production environment configuration template
└── frontend/                  # Zero-build studio UI + Login/Signup pages
    ├── README.md              # Frontend pages & studio controls guide
    ├── index.html             # Main 4K Shorts Studio
    ├── login.html             # Dedicated Sign In page (/login)
    ├── signup.html            # Dedicated Sign Up page (/signup)
    ├── auth_pages.js          # Auth page validation & disposable-email guard
    ├── styles.css             # Warm creator studio theme
    └── app.js                 # Live 9:16 preview, captions, billing, usage meter
```

## Plans & Credit Rules

**1 credit = 1 operation** (`1` video analysis, `1` caption translation, or `1` clip export). Credits reset monthly.

| Plan | Price | Monthly Allowance | Overage / Top-ups | Watermark |
| --- | --- | --- | --- | --- |
| **Free** | `$0` | `50` credits | Hard stop at `0` | Permanent `Made with ShortCraft` |
| **Pro** | `$19/mo` | `1,000` credits (+ up to `500` rollover) | Buy top-up packs (`+250` / `+1,000`) | Removable |
| **Team / Business** | `$99/mo` | `10,000` credits (+ up to `2,500` rollover) | Volume top-up discounts | Removable |

## Quick Start (Local Development)

1. **Prerequisites**: Python `3.11+`, Node.js `18+` (used by `yt-dlp` EJS solver), and optionally Redis (`redis://127.0.0.1:6379/0` — falls back cleanly to in-memory TTL caching if Redis is offline).
2. **Configure environment (optional for local mode)**:
   ```powershell
   Copy-Item backend\.env.example backend\.env
   ```
   Fill in `SUPABASE_*`, `R2_*`, `STRIPE_*`, and `REDIS_URL` for production integrations. Without `.env`, ShortCraft runs out of the box using local SQLite, local media cache, in-memory cache fallback, and Stripe sandbox upgrades.
3. **Start the server**:
   ```powershell
   .\start.ps1
   ```
4. Open **http://127.0.0.1:8000/** (or **/signup** to create a free 50-credit account).

## Production Setup Checklist

1. **Supabase**: Run [backend/supabase_schema.sql](backend/supabase_schema.sql) in the Supabase SQL Editor, then set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY`.
2. **Cloudflare R2**: Create a bucket (e.g. `shortcraft-media`) and set `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`, and optional `R2_PUBLIC_URL`.
3. **Redis**: Point `REDIS_URL` to your Redis or Upstash instance (`redis://...` or `rediss://...`).
4. **Stripe**: Create recurring products for Pro (`$19/mo`) and Team (`$99/mo`) plus one-time top-up products, point a webhook to `POST /api/webhooks/stripe` (`checkout.session.completed`, `invoice.paid`, `customer.subscription.deleted`), and set `STRIPE_*` variables in `.env`.
5. **Run E2E Verification**:
   ```powershell
   cd backend
   .\.venv\Scripts\python.exe -u test_saas_e2e.py
   ```
