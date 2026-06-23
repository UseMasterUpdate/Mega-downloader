# =====================================================================
# Dockerfile — Mega -> Telegram Bot
# =====================================================================
FROM python:3.11-slim

LABEL maintainer="mega-telegram-bot"
LABEL description="Mega.nz to Telegram downloader/uploader bot"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DEBIAN_FRONTEND=noninteractive

WORKDIR /app

# --- System dependencies: ffmpeg (thumbnails) + MegaCMD deps ---
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        wget \
        ca-certificates \
        gnupg \
        sudo \
    && rm -rf /var/lib/apt/lists/*

# --- Install MegaCMD (provides mega-get / mega-login / mega-whoami) ---
# Debian 12 (bookworm) package; adjust URL if base image changes.
RUN wget -q https://mega.nz/linux/repo/Debian_12/amd64/megacmd-Debian_12_amd64.deb -O /tmp/megacmd.deb \
    && apt-get update \
    && apt-get install -y --no-install-recommends /tmp/megacmd.deb \
    && rm -f /tmp/megacmd.deb \
    && rm -rf /var/lib/apt/lists/*

# --- Python dependencies ---
COPY requirements.txt .
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt

# --- App code ---
COPY mega_telegram_bot.py .

RUN mkdir -p /app/downloads

# Run as non-root where possible (MegaCMD daemon prefers a real home dir)
RUN useradd -m -d /home/botuser botuser \
    && chown -R botuser:botuser /app
USER botuser
ENV HOME=/home/botuser

VOLUME ["/app/downloads"]

CMD ["python3", "mega_telegram_bot.py"]
