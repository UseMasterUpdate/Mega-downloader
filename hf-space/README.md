---
title: Mega Telegram Bot
emoji: 📦
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# Mega → Telegram Bot (Hugging Face Spaces)

This Space runs the bot as a background worker using the same `Dockerfile`
from the repo root. It has no web UI — the `app_port` is required by the HF
Docker SDK but unused by this bot.

## Setup
1. Duplicate/create this Space with the **Docker** SDK.
2. Go to **Settings → Variables and secrets** and add:
   - `API_ID`
   - `API_HASH`
   - `BOT_TOKEN`
   - (optional) `AUTHORIZED_USERS`, `MEGA_EMAIL`, `MEGA_PASSWORD`, etc. — see `.env.example` in the repo root.
3. Push/restart the Space. Logs appear in the Space's **Logs** tab.

Note: Hugging Face Spaces free tier sleeps idle Spaces. For a 24/7 bot, use a
persistent VPS, Railway, or an HF Space on an always-on hardware tier.
