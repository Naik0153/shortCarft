# ShortCraft Frontend (Studio UI & Auth Pages)

Zero-build, static HTML/CSS/ES6 frontend served directly by FastAPI with `Cache-Control: no-store` headers for instant updates.

## Pages

- **`index.html` (`/`)**: Main 3-column ShortCraft 4K Studio:
  - **Topbar**: Usage meter (`X / Y credits used this month` + progress bar), plan badge (`FREE` / `PRO` / `TEAM`), **Pricing**, **Billing & Clips**, **Preferences**, and **Sign In / Sign Up** links.
  - **Ingest Bar**: YouTube URL input (supports `watch`, `shorts`, `live`, `embed`, `youtu.be`, and bare 11-char IDs), **Target Length** (`60s Short` default), **How Many Clips** (`3`–`10`), **Divide & Order** (`Best Moments First`, `Story Order`, `Sequential Split`, `Most Replayed Peaks First`), and optional topic filter.
  - **Column 1 — Suggested Clips**: Ranked cards with Virality Score, Hook/Flow/Engage/Trend bars, instant **Sort** dropdown (`Score`, `Timeline`, `Replay`, `Length`), and **Export Top 3**.
  - **Column 2 — Live `9:16` Phone Preview**: Real-time word-by-word animated captions, bilingual subtitle line, retention progress bar, source attribution pill, permanent `"Made with ShortCraft"` badge (Free plan), visual color-look preview, and **Export Quality** (`4K UHD 2160×3840` or `1080p HD`).
  - **Column 3 — 4-Tab Studio Inspector**:
    1. **Captions**: 19-language translation + Bilingual Dual Captions toggle, `9:16` framing & speaker X-offset, 6 caption presets, size/color/position controls, and top headline card.
    2. **Safety & Remix**: License status advice, auto source attribution (`Source: @Channel`), creator `@handle`, **Remove "Made with ShortCraft" Watermark** (unlocked on Pro & Team), visual looks (`Vivid Creator`, `Warm Cinema`, `Crisp Studio`, `Original`), 4K detail sharpening, motion pulse, studio voice compression, pacing speed, and browser mic commentary recorder (`MediaRecorder`).
    3. **Script**: Start/End time trimmer and clickable inline transcript editor.
    4. **Post Copy**: 3 title ideas, description, hashtags, and first-comment prompt with 1-click Copy.
- **`login.html` (`/login`)**: Dedicated Sign In page redirecting to `/` on authentication.
- **`signup.html` (`/signup`)**: Dedicated Sign Up page highlighting 50 Free credits and live disposable-email domain blocking.

## Auth & Watermark UX Rules

- **Mandatory Sign-In Gate**: Unauthenticated visitors see the Auth popup on load and before any action (`Find Best Moments`, `Load Preview`, `Translate`, `Record Mic`, `Save 4K Short`, `Export Top 3`).
- **Out-of-Credits Prompt**: Any `402` response automatically opens the upgrade modal (`"You've used all your free credits. Upgrade to Pro for 1,000/mo."`).
- **Watermark Preview Sync**: Free accounts always see `"Made with ShortCraft"` in the preview and cannot toggle it off; Pro and Team accounts unlock the toggle automatically.
