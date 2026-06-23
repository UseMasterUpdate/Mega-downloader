#!/usr/bin/env bash
# =====================================================================
# install.sh — quick VPS bootstrap (Ubuntu/Debian)
# Installs system deps, Python deps, and MegaCMD. Does NOT start the bot
# automatically — review .env / config first.
# =====================================================================
set -euo pipefail

echo "==> Updating apt and installing system dependencies..."
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-venv ffmpeg wget ca-certificates

echo "==> Installing MegaCMD..."
if ! command -v mega-get >/dev/null 2>&1; then
  DISTRO_CODENAME=$(lsb_release -cs 2>/dev/null || echo "bookworm")
  ARCH=$(dpkg --print-architecture)
  DEB_URL="https://mega.nz/linux/repo/Debian_12/${ARCH}/megacmd-Debian_12_${ARCH}.deb"
  echo "    Downloading: ${DEB_URL}"
  wget -q "${DEB_URL}" -O /tmp/megacmd.deb
  sudo apt-get install -y /tmp/megacmd.deb || sudo dpkg -i /tmp/megacmd.deb
  sudo apt-get install -y -f
  rm -f /tmp/megacmd.deb
else
  echo "    MegaCMD already installed, skipping."
fi

echo "==> Creating virtual environment..."
python3 -m venv venv
source venv/bin/activate

echo "==> Installing Python dependencies..."
pip install --upgrade pip
pip install -r requirements.txt

echo "==> Done."
echo ""
echo "Next steps:"
echo "  1. cp .env.example .env   (then edit .env with your real values)"
echo "  2. export \$(grep -v '^#' .env | xargs)   # load env vars into this shell"
echo "  3. source venv/bin/activate"
echo "  4. python3 mega_telegram_bot.py"
echo ""
echo "Or set up the systemd service in deploy/mega-telegram-bot.service"
echo "for a persistent background process with auto-restart."
