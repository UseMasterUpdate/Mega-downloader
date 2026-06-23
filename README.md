# Mega → Telegram Bot

A single-file, production-ready Telegram bot that downloads files from Mega.nz
links and uploads them straight to Telegram — with multi-user task queueing,
live progress, automatic splitting for files over 1.90GB, and inline cancel
buttons.

---

## ✨ Features

- **Mega.nz downloader** via MegaCMD (`mega-get`), with retry on transient
  failures and clear errors for invalid/expired links
- **Multi-user, concurrent task queue** — multiple people can queue downloads
  at once, capped by `MAX_CONCURRENT_TASKS`, non-blocking
- **Auto file splitting** for files larger than 1.90GB, using low-memory
  streaming reads (no full file loaded into RAM)
- **Live progress** for both download and upload: percentage, speed, ETA —
  shown via message editing (no spam)
- **Task dashboard** — `/tasks` lists every running task across all users
  with status and progress
- **Inline cancel buttons** on every task message, plus `/cancel <task_id>`
- **Video thumbnails** auto-extracted with ffmpeg; falls back to a default
  thumbnail for non-video files
- **All file types supported** — video, zip, rar, pdf, docs, anything
- **Disk space check** before starting a download
- **Auto retry + backoff** on download and upload failures
- **Logging** to both console and a rotating log file
- **Single file** — no multi-module project, no `.env` requirement (though
  environment variables are supported and override the in-file defaults)

---

## 📋 Requirements

| Dependency | Purpose |
|---|---|
| Python 3.10+ | runtime |
| [Pyrogram](https://docs.pyrogram.org/) + TgCrypto | Telegram client |
| [MegaCMD](https://mega.io/cmd) | provides `mega-get`, `mega-login`, `mega-whoami` |
| [ffmpeg](https://ffmpeg.org/) | video thumbnail generation |

Install Python deps:

```bash
pip install -r requirements.txt
```

Install MegaCMD (Debian/Ubuntu):

```bash
wget https://mega.nz/linux/repo/Debian_12/amd64/megacmd-Debian_12_amd64.deb
sudo apt install ./megacmd-Debian_12_amd64.deb
```

Install ffmpeg:

```bash
sudo apt-get install -y ffmpeg
```

> Other distros/snap install instructions: see [mega.io/cmd](https://mega.io/cmd).

---

## ⚙️ Configuration

No `.env` file is required. Every setting lives at the top of
`mega_telegram_bot.py` in the `CONFIG` block, **and** can be overridden by an
environment variable of the same name — useful for Docker/Railway/HF Spaces
where you don't want secrets committed to the file.

| Variable | Default | Description |
|---|---|---|
| `API_ID` | _(placeholder)_ | Telegram API ID from [my.telegram.org](https://my.telegram.org) |
| `API_HASH` | _(placeholder)_ | Telegram API hash |
| `BOT_TOKEN` | _(placeholder)_ | Bot token from [@BotFather](https://t.me/BotFather) |
| `AUTHORIZED_USERS` | _(empty = everyone)_ | Comma-separated Telegram user IDs allowed to use the bot |
| `MEGA_EMAIL` / `MEGA_PASSWORD` | _(empty = anonymous)_ | Optional Mega account login for private/higher-quota links |
| `DOWNLOAD_DIR` | `downloads` | Working directory for downloads/splits |
| `LOG_FILE` | `mega_bot.log` | Log file path |
| `MAX_CONCURRENT_TASKS` | `3` | Max parallel download/upload tasks |
| `SPLIT_SIZE_GB` | `1.90` | File size threshold for auto-splitting |
| `PROGRESS_UPDATE_INTERVAL` | `2.5` | Seconds between progress message edits |
| `MAX_RETRIES` | `3` | Retry attempts for download/upload |
| `RETRY_BACKOFF_SECONDS` | `5` | Base backoff delay between retries |
| `DEFAULT_THUMB_PATH` | `default_thumb.jpg` | Fallback thumbnail for non-video uploads |

See [`.env.example`](.env.example) for a copy-paste reference.

---

## 🚀 Running it

### Option A — directly

```bash
pip install -r requirements.txt
python3 mega_telegram_bot.py
```

(Edit the `CONFIG` block in `mega_telegram_bot.py` first, or export env vars.)

### Option B — VPS install script

```bash
chmod +x install.sh
./install.sh
cp .env.example .env   # fill in your values
export $(grep -v '^#' .env | xargs)
source venv/bin/activate
python3 mega_telegram_bot.py
```

### Option C — systemd (persistent VPS service)

```bash
sudo cp deploy/mega-telegram-bot.service /etc/systemd/system/mega-telegram-bot@$(whoami).service
sudo systemctl daemon-reload
sudo systemctl enable --now mega-telegram-bot@$(whoami)
journalctl -u mega-telegram-bot@$(whoami) -f
```

### Option D — Docker

```bash
docker build -t mega-telegram-bot .
docker run -d --name mega-bot \
  -e API_ID=12345678 \
  -e API_HASH=your_api_hash \
  -e BOT_TOKEN=your_bot_token \
  -v $(pwd)/downloads:/app/downloads \
  mega-telegram-bot
```

### Option E — docker-compose

```bash
cp .env.example .env   # fill in values
docker compose up -d --build
```

### Option F — Railway

1. Push this repo to GitHub.
2. Create a new Railway project → **Deploy from GitHub repo**.
3. Railway auto-detects `railway.json` and builds from the `Dockerfile`.
4. Add `API_ID`, `API_HASH`, `BOT_TOKEN` (and any optional vars) under
   **Variables**.
5. Deploy. Logs appear in the Railway dashboard.

### Option G — Hugging Face Spaces (Docker SDK)

1. Create a new Space → SDK: **Docker**.
2. Copy `hf-space/README.md`'s YAML header into your Space's root `README.md`
   (or just use the repo root `Dockerfile` directly as the Space's Dockerfile).
3. Add `API_ID`, `API_HASH`, `BOT_TOKEN` under **Settings → Variables and
   secrets**.
4. The Space builds and runs the bot as a background worker.

> Free HF Spaces sleep when idle — fine for testing, not ideal for a 24/7 bot.
> Use a VPS, Railway, or a paid always-on Space for production uptime.

---

## 💬 Bot commands

| Command | Description |
|---|---|
| `/start` | Welcome message and command list |
| `/tasks` | Dashboard of all active tasks (all users), with inline cancel buttons |
| `/cancel <task_id>` | Cancel a specific task by ID |

Just send any message containing a `mega.nz` link to queue a download.

---

## 🧠 How it works

1. A Mega link is detected → a `Task` is created with a unique ID and added
   to an `asyncio.Queue`.
2. A pool of background workers (sized by `MAX_CONCURRENT_TASKS`) pull tasks
   off the queue and process them concurrently.
3. `mega-get` runs as a subprocess; its stdout is parsed line-by-line for
   progress percentages without buffering the entire output.
4. If the downloaded file exceeds `SPLIT_SIZE_GB`, it's split into
   sequential parts using small (8MB) streaming reads — never loading the
   whole file into memory.
5. Each file/part is uploaded via Pyrogram with a progress callback that
   throttles UI updates to `PROGRESS_UPDATE_INTERVAL` seconds.
6. Video files get a thumbnail grabbed via `ffmpeg` at the 5-second mark;
   everything else uses `DEFAULT_THUMB_PATH` if present.
7. One Telegram message per task is edited in place throughout — no
   message spam.
8. Cancellation sets a flag checked by both the download subprocess loop and
   the upload loop, and terminates the subprocess if one is running.

---

## 📁 Project structure

```
.
├── mega_telegram_bot.py          # the entire bot — single file
├── requirements.txt
├── .env.example                  # reference for all supported env vars
├── .gitignore
├── Dockerfile
├── .dockerignore
├── docker-compose.yml
├── railway.json
├── Procfile
├── install.sh                    # VPS bootstrap script
├── deploy/
│   └── mega-telegram-bot.service # systemd unit for VPS
├── hf-space/
│   └── README.md                 # Hugging Face Spaces config header
├── .github/
│   ├── workflows/ci.yml          # lint/build CI on push
│   └── ISSUE_TEMPLATE/
├── LICENSE
├── CONTRIBUTING.md
└── README.md
```

---

## ⚠️ Disclaimer

This tool is provided for downloading and forwarding content you have the
legal right to access and redistribute. You are responsible for complying
with Mega.nz's and Telegram's Terms of Service, and with copyright law in
your jurisdiction.

---

## 📜 License

[MIT](LICENSE)
