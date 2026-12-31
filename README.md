# Admin-Only AI News & Channel Scheduler Telegram Bot

Production-ready async Telegram bot built with **aiogram 3.34+**, **Google Gemini (`google-genai`)**, **Tavily Search**, **RSS (`feedparser`)**, and **Supabase**.

## Features
- **Admin-Only Security:** `AdminMiddleware` silently ignores all updates except those from `ADMIN_ID`.
- **Multi-Channel Management:** Add channels via forwarded post or `@username` with automatic verification that the bot has admin `Post Messages` permission.
- **RSS + Tavily News Pipeline:** Checks saved category RSS feeds first, falls back to Tavily (`topic="news"`) for low-volume or custom topics, and deduplicates against `posted_urls` and the current session.
- **AI Post Writer (`LLMRouter`):** Summarizes news in **Uzbek** (Latin script) or **English** via a resilient fallback chain (**Gemini** `google-genai` → **Groq** → **OpenRouter**) across strict word-count tiers (`10–30`, `30–60`, `100–200`), formatted in clean Telegram HTML with a source link and `#justgulomov`.
- **Tashkent Scheduler (`Asia/Tashkent`):** Interactive queue preview, immediate publishing, rescheduling, and a resilient 30-second background polling loop backed by Supabase.
- **Bot API 9.4+ Styled UI:** Colored inline buttons (`success`, `primary`, `danger`) and optional custom emoji icon mapping in [`bot/keyboards/emojis.py`](bot/keyboards/emojis.py).

---

## 1. Supabase Setup
1. Create a new project in [Supabase](https://supabase.com/).
2. Open **SQL Editor**, paste the contents of `schema.sql`, and run it.
3. From **Project Settings → API**, copy:
   - **Project URL** → `SUPABASE_URL`
   - **`service_role` secret key** → `SUPABASE_KEY` *(required because RLS is enabled with no `anon` access policies)*.

## 2. Credentials & `.env`
Copy `.env.example` to `.env` and fill in your values:
```bash
cp .env.example .env
```
- `BOT_TOKEN`: Token from `@BotFather`
- `ADMIN_ID`: Your numeric Telegram user ID (e.g. via `@userinfobot`)
- `GEMINI_API_KEY`: API key from Google AI Studio (`GEMINI_MODEL` defaults to `gemini-3.8-flash`, `GEMINI_TIMEOUT_SECONDS=45`)
- `GROQ_API_KEY`, `OPENROUTER_API_KEY` *(optional)*: Enable automatic fallback providers (`GROQ_MODEL=qwen/qwen3.8-27b`, `OPENROUTER_MODEL=openrouter/free`)
- `TAVILY_API_KEY`: API key from Tavily
- `SUPABASE_URL`, `SUPABASE_KEY`: From Step 1

*(Optional)* Add custom Telegram emoji IDs in `bot/keyboards/emojis.py` (`CUSTOM_EMOJI_IDS`) if your bot supports Bot API 9.4 custom emoji icons.

## 3. Local Development
```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v
python -m bot.main
```

## 4. Oracle Cloud VPS Deployment (Ubuntu 24.04)
1. SSH into your Ubuntu 24.04 VPS and install Docker & Compose plugin:
   ```bash
   sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
   sudo usermod -aG docker $USER
   newgrp docker
   ```
2. Copy the project and configure `.env`:
   ```bash
   cp .env.example .env
   nano .env
   ```
3. Build and start in detached mode:
   ```bash
   docker compose up -d --build
   docker compose logs -f newsbot
   ```

Because all channels, RSS sources, scheduled posts, posted URLs, and language settings persist in Supabase, container restarts will never drop pending posts.
