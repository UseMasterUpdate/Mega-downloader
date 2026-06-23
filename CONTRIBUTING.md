# Contributing

This is a single-file bot by design — please keep all bot logic inside
`mega_telegram_bot.py` rather than splitting into modules, unless a future
maintainer explicitly decides to restructure the project.

## Setup for development

```bash
git clone https://github.com/yourname/mega-telegram-bot.git
cd mega-telegram-bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in your own test bot credentials
```

## Before opening a PR

- Run a syntax/lint check:
  ```bash
  python3 -m py_compile mega_telegram_bot.py
  pip install pyflakes && python3 -m pyflakes mega_telegram_bot.py
  ```
- Test against a real Telegram bot token (a throwaway test bot via
  [@BotFather](https://t.me/BotFather) is fine) and a real Mega.nz link
  before submitting, since most failure modes here only show up at runtime
  (subprocess output parsing, Telegram API limits, etc).
- Keep changes backward compatible with the existing environment variable
  names listed in `.env.example`.

## Reporting issues

Include:
- Python version, OS, and whether you're running via Docker/VPS/Railway/HF Spaces
- Full traceback from `mega_bot.log`
- The Mega link type (file vs folder) if download-related — do not share
  private/working links publicly, redact them first
