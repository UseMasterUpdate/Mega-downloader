#!/usr/bin/env python3
"""
=====================================================================
  MEGA -> TELEGRAM BOT  |  Single-file, production-ready
=====================================================================

Features:
  - Mega.nz link download (MegaCMD primary, with retry fallback)
  - Multi-user, concurrent, non-blocking task queue
  - Auto file splitting for files > 1.90GB (streaming split, low memory)
  - Live progress (download + upload) via message editing: speed/ETA/%
  - Task dashboard: /tasks  |  Cancel: /cancel <task_id> or inline button
  - Video thumbnail via ffmpeg, default thumbnail fallback
  - Disk space check before download
  - Auto retry on failure, timeouts, anti-crash wrapper
  - Logging to file + console

-----------------------------------------------------------------------
SETUP
-----------------------------------------------------------------------
1. Install dependencies:
     pip install pyrogram tgcrypto aiohttp

2. Install MegaCMD (provides mega-get / mega-login / mega-whoami):
     https://mega.io/cmd
     Debian/Ubuntu:
       sudo apt-get install -y megacmd
     Or via snap:
       sudo snap install megacmd

3. Install ffmpeg (for video thumbnails):
     sudo apt-get install -y ffmpeg

4. Configure (either works, no .env file required):
     a) Edit the CONFIG block below and hardcode your values, OR
     b) Export environment variables before running (Docker/Railway/HF Spaces
        style) — every CONFIG value has a matching env var of the same name,
        e.g. API_ID, API_HASH, BOT_TOKEN, MEGA_EMAIL, MEGA_PASSWORD,
        AUTHORIZED_USERS (comma separated), MAX_CONCURRENT_TASKS, etc.
        Env vars override the hardcoded fallback automatically.

5. Run:
     python3 mega_telegram_bot.py
=====================================================================
"""

import asyncio
import logging
import os
import re
import shutil
import subprocess
import time
import traceback
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from typing import Dict, List, Optional

from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from pyrogram.errors import FloodWait, MessageNotModified, RPCError

# =====================================================================
# CONFIG
# =====================================================================
# Values are read from environment variables when present (so this works
# unmodified on Docker / Railway / HF Spaces / VPS with a .env or platform
# env panel), but every variable also has a hardcoded fallback below so the
# file runs standalone if you just edit the fallback values directly.
# No python-dotenv dependency is required either way.

def _env_int(name: str, default: int) -> int:
    val = os.environ.get(name)
    try:
        return int(val) if val else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    val = os.environ.get(name)
    try:
        return float(val) if val else default
    except ValueError:
        return default


def _env_str(name: str, default: str) -> str:
    val = os.environ.get(name)
    return val if val else default


def _env_int_list(name: str, default: List[int]) -> List[int]:
    val = os.environ.get(name)
    if not val:
        return default
    out = []
    for part in val.split(","):
        part = part.strip()
        if part:
            with suppress(ValueError):
                out.append(int(part))
    return out or default


API_ID = _env_int("API_ID", 12345678)                          # <-- your Telegram API ID (my.telegram.org)
API_HASH = _env_str("API_HASH", "your_api_hash_here")          # <-- your Telegram API hash
BOT_TOKEN = _env_str("BOT_TOKEN", "123456:ABC-your-bot-token")  # <-- your bot token from @BotFather

# Optional: restrict bot usage. Leave empty list to allow everyone.
AUTHORIZED_USERS: List[int] = _env_int_list("AUTHORIZED_USERS", [])  # e.g. "111111111,222222222"

# Optional: Mega account login (leave blank to use anonymous public-link downloads)
MEGA_EMAIL = _env_str("MEGA_EMAIL", "")
MEGA_PASSWORD = _env_str("MEGA_PASSWORD", "")

DOWNLOAD_DIR = _env_str("DOWNLOAD_DIR", "downloads")            # working directory for downloads/splits
LOG_FILE = _env_str("LOG_FILE", "mega_bot.log")

MAX_CONCURRENT_TASKS = _env_int("MAX_CONCURRENT_TASKS", 3)      # max tasks running in parallel
SPLIT_SIZE_BYTES = int(_env_float("SPLIT_SIZE_GB", 1.90) * 1024 * 1024 * 1024)   # split threshold
UPLOAD_CHUNK_SIZE_LIMIT = SPLIT_SIZE_BYTES

PROGRESS_UPDATE_INTERVAL = _env_float("PROGRESS_UPDATE_INTERVAL", 2.5)  # seconds between progress edits
MAX_RETRIES = _env_int("MAX_RETRIES", 3)                        # retry attempts for download/upload
RETRY_BACKOFF_SECONDS = _env_int("RETRY_BACKOFF_SECONDS", 5)

DEFAULT_THUMB_PATH = _env_str("DEFAULT_THUMB_PATH", "default_thumb.jpg")  # optional default thumbnail

# =====================================================================
# LOGGING
# =====================================================================

logger = logging.getLogger("mega_bot")
logger.setLevel(logging.INFO)

_console = logging.StreamHandler()
_console.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
logger.addHandler(_console)

_file_handler = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3)
_file_handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
logger.addHandler(_file_handler)

# =====================================================================
# GLOBAL STATE
# =====================================================================

os.makedirs(DOWNLOAD_DIR, exist_ok=True)

app = Client(
    "mega_telegram_bot_session",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
)

MEGA_LINK_RE = re.compile(r"(https?://(?:www\.)?mega\.nz/\S+|https?://mega\.co\.nz/\S+)", re.IGNORECASE)
MEGA_PROGRESS_RE = re.compile(
    r"(?:TRANSFERRING|Downloading|Download).*?(\d+(?:\.\d+)?)\s*%",
    re.IGNORECASE,
)
MEGA_BYTES_RE = re.compile(
    r"\(\s*([\d.]+)\s*/\s*([\d.]+)\s*([KMGT]?i?B)\s*(?::\s*([\d.]+)\s*%?)?\s*\)",
    re.IGNORECASE,
)


def humanbytes(size: float) -> str:
    if not size:
        return "0 B"
    power = 1024
    n = 0
    units = ["B", "KB", "MB", "GB", "TB"]
    while size >= power and n < len(units) - 1:
        size /= power
        n += 1
    return f"{size:.2f} {units[n]}"


def human_eta(seconds: float) -> str:
    if seconds <= 0 or seconds == float("inf"):
        return "--"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def progress_bar(pct: float, length: int = 14) -> str:
    pct = max(0.0, min(100.0, pct))
    filled = int(length * pct / 100)
    return "█" * filled + "░" * (length - filled)


def parse_bytes_unit(num: str, unit: str) -> int:
    try:
        n = float(num)
    except Exception:
        return 0
    u = (unit or "").strip().upper()
    mult = {
        "B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4,
        "KIB": 1024, "MIB": 1024 ** 2, "GIB": 1024 ** 3, "TIB": 1024 ** 4,
    }.get(u, 1)
    return int(n * mult)


# =====================================================================
# TASK MODEL
# =====================================================================

STATUS_QUEUED = "Queued"
STATUS_DOWNLOADING = "Downloading"
STATUS_SPLITTING = "Splitting"
STATUS_UPLOADING = "Uploading"
STATUS_DONE = "Done"
STATUS_FAILED = "Failed"
STATUS_CANCELLED = "Cancelled"


@dataclass
class Task:
    task_id: str
    user_id: int
    chat_id: int
    url: str
    status: str = STATUS_QUEUED
    file_name: str = ""
    progress_pct: float = 0.0
    speed: float = 0.0
    eta: float = 0.0
    status_msg: Optional[Message] = None
    cancelled: bool = False
    proc: Optional[asyncio.subprocess.Process] = None
    created_at: float = field(default_factory=time.time)
    error: str = ""
    sub_index: int = 0
    sub_total: int = 0


class TaskManager:
    def __init__(self):
        self.tasks: Dict[str, Task] = {}
        self.queue: "asyncio.Queue[str]" = asyncio.Queue()
        self.semaphore = asyncio.Semaphore(MAX_CONCURRENT_TASKS)
        self.lock = asyncio.Lock()

    async def add(self, task: Task):
        async with self.lock:
            self.tasks[task.task_id] = task
        await self.queue.put(task.task_id)

    def get(self, task_id: str) -> Optional[Task]:
        return self.tasks.get(task_id)

    async def remove(self, task_id: str):
        async with self.lock:
            self.tasks.pop(task_id, None)

    def all_tasks(self) -> List[Task]:
        return list(self.tasks.values())

    def cancel(self, task_id: str) -> bool:
        t = self.tasks.get(task_id)
        if not t:
            return False
        t.cancelled = True
        if t.proc is not None:
            with suppress(Exception):
                t.proc.terminate()
        return True


task_manager = TaskManager()


def cancel_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("❌ Cancel", callback_data=f"cancel_{task_id}")]]
    )


async def safe_edit(msg: Optional[Message], text: str, reply_markup=None):
    if msg is None:
        return
    with suppress(MessageNotModified):
        try:
            await msg.edit_text(text, reply_markup=reply_markup)
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
            with suppress(Exception):
                await msg.edit_text(text, reply_markup=reply_markup)
        except RPCError:
            pass
        except Exception:
            pass


def is_authorized(user_id: int) -> bool:
    if not AUTHORIZED_USERS:
        return True
    return user_id in AUTHORIZED_USERS


def check_disk_space(path: str, required_bytes: int) -> bool:
    try:
        total, used, free = shutil.disk_usage(path)
        return free > required_bytes + (500 * 1024 * 1024)  # 500MB safety margin
    except Exception:
        return True  # don't block if check fails


# =====================================================================
# MEGA DOWNLOAD (MegaCMD primary, with retry)
# =====================================================================

MEGA_ENV = os.environ.copy()
MEGA_ENV.update({
    "MEGA_IGNORE_UPLOAD_QUOTA": "1",
    "MEGA_FORCE_FULL_ACCOUNT_CACHE": "1",
})


def megacmd_login_sync(email: str, password: str):
    if not email or not password:
        return True, None
    subprocess.run(["mega-logout"], capture_output=True, text=True, timeout=15, env=MEGA_ENV)
    r = subprocess.run(
        ["mega-login", email, password],
        capture_output=True, text=True, timeout=60, env=MEGA_ENV,
    )
    combined = (r.stdout or "") + (r.stderr or "")
    if r.returncode == 0 or "Already logged in" in combined:
        return True, None
    r2 = subprocess.run(
        ["mega-login", "--no-ask-for-confirmation", email, password],
        capture_output=True, text=True, timeout=60, env=MEGA_ENV,
    )
    combined2 = (r2.stdout or "") + (r2.stderr or "")
    if r2.returncode == 0 or "Already logged in" in combined2:
        return True, None
    err = (r.stderr or r.stdout or r2.stderr or r2.stdout or "").strip()
    return False, err or "mega-login failed"


async def fetch_mega_file_info(url: str):
    """Returns (size_bytes, name) using mega-ls / mega-du, or (None, None) on failure."""
    try:
        r = await asyncio.create_subprocess_exec(
            "mega-du", url,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env=MEGA_ENV,
        )
        out, _ = await asyncio.wait_for(r.communicate(), timeout=30)
        text = out.decode(errors="ignore")
        m = re.search(r"Total storage used:\s*([\d.]+)\s*([KMGT]?i?B)", text, re.IGNORECASE)
        size = parse_bytes_unit(m.group(1), m.group(2)) if m else None
        return size, None
    except Exception:
        return None, None


async def mega_download(task: Task, url: str, out_dir: str):
    """
    Downloads via mega-get with live progress, handles expired/invalid links,
    retries on transient failure. Returns (filepaths, error_str_or_None).
    """
    os.makedirs(out_dir, exist_ok=True)
    last_err = None

    for attempt in range(1, MAX_RETRIES + 1):
        if task.cancelled:
            return [], "CANCELLED"

        task.status = STATUS_DOWNLOADING
        start = time.time()
        last_ui = 0.0

        try:
            proc = await asyncio.create_subprocess_exec(
                "mega-get", "--ignore-quota-warn", url, out_dir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=MEGA_ENV,
            )
        except FileNotFoundError:
            return [], "MegaCMD not installed (mega-get not found). Install MegaCMD: https://mega.io/cmd"
        except Exception as e:
            last_err = f"Failed to start mega-get: {e}"
            await asyncio.sleep(RETRY_BACKOFF_SECONDS)
            continue

        task.proc = proc
        err_lines: List[str] = []
        buf = bytearray()

        assert proc.stdout is not None
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(proc.stdout.read(512), timeout=600)
                except asyncio.TimeoutError:
                    with suppress(Exception):
                        proc.terminate()
                    last_err = "Download timed out (no activity for 10 minutes)."
                    break

                if not chunk:
                    break
                buf.extend(chunk)

                while True:
                    nl = -1
                    for i, b in enumerate(buf):
                        if b in (0x0A, 0x0D):
                            nl = i
                            break
                    if nl < 0:
                        break
                    line = bytes(buf[:nl]).decode(errors="ignore").strip()
                    del buf[:nl + 1]
                    if not line:
                        continue
                    err_lines.append(line)

                    if task.cancelled:
                        with suppress(Exception):
                            proc.terminate()
                        return [], "CANCELLED"

                    m = MEGA_BYTES_RE.search(line)
                    if m:
                        cur_b = parse_bytes_unit(m.group(1), m.group(3))
                        tot_b = parse_bytes_unit(m.group(2), m.group(3))
                        now = time.time()
                        if tot_b > 0 and now - last_ui >= PROGRESS_UPDATE_INTERVAL:
                            last_ui = now
                            elapsed = max(now - start, 0.001)
                            speed = cur_b / elapsed
                            eta = (tot_b - cur_b) / speed if speed > 0 else 0
                            task.progress_pct = (cur_b / tot_b) * 100
                            task.speed = speed
                            task.eta = eta
                            await render_task_message(task)
        except Exception as e:
            last_err = f"Download stream error: {e}"

        task.proc = None
        with suppress(Exception):
            await proc.wait()

        if task.cancelled:
            return [], "CANCELLED"

        if proc.returncode == 0 and not last_err:
            files = []
            for root, _, fnames in os.walk(out_dir):
                for fname in fnames:
                    files.append(os.path.join(root, fname))
            if files:
                return files, None
            last_err = "Download completed but no files found (possibly an invalid/expired link)."

        tail = " | ".join(err_lines[-8:]) if err_lines else (last_err or "unknown mega-get error")
        if any(x in tail.lower() for x in ["invalid", "expired", "not found", "enoent", "decryption"]):
            return [], f"Invalid or expired Mega link: {tail[-300:]}"

        last_err = tail
        logger.warning("mega-get attempt %d/%d failed for %s: %s", attempt, MAX_RETRIES, url, tail[-300:])
        if attempt < MAX_RETRIES:
            await asyncio.sleep(RETRY_BACKOFF_SECONDS * attempt)

    return [], f"Mega download failed after {MAX_RETRIES} attempts: {last_err}"


# =====================================================================
# FILE SPLITTING  (streaming, low memory)
# =====================================================================

def split_file_sync(filepath: str, chunk_size: int) -> List[str]:
    """Splits a file into chunk_size parts using streaming reads. Returns list of part paths."""
    parts = []
    base_name = os.path.basename(filepath)
    out_dir = os.path.dirname(filepath)
    part_num = 1
    with open(filepath, "rb") as fsrc:
        while True:
            part_path = os.path.join(out_dir, f"{base_name}.part{part_num:03d}")
            written = 0
            with open(part_path, "wb") as fdst:
                while written < chunk_size:
                    to_read = min(1024 * 1024 * 8, chunk_size - written)  # 8MB buffer
                    data = fsrc.read(to_read)
                    if not data:
                        break
                    fdst.write(data)
                    written += len(data)
            if written == 0:
                os.remove(part_path)
                break
            parts.append(part_path)
            if written < chunk_size:
                break
            part_num += 1
    return parts


async def split_file(task: Task, filepath: str, chunk_size: int) -> List[str]:
    task.status = STATUS_SPLITTING
    await render_task_message(task)
    return await asyncio.to_thread(split_file_sync, filepath, chunk_size)


# =====================================================================
# THUMBNAIL GENERATION
# =====================================================================

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".ts"}


async def generate_thumbnail(filepath: str) -> Optional[str]:
    ext = os.path.splitext(filepath)[1].lower()
    if ext not in VIDEO_EXTS:
        return DEFAULT_THUMB_PATH if os.path.isfile(DEFAULT_THUMB_PATH) else None

    thumb_path = filepath + "_thumb.jpg"
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-i", filepath,
            "-ss", "00:00:05", "-vframes", "1",
            "-vf", "scale=320:-1",
            thumb_path,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=60)
        if proc.returncode == 0 and os.path.isfile(thumb_path) and os.path.getsize(thumb_path) > 0:
            return thumb_path
    except Exception as e:
        logger.warning("ffmpeg thumbnail generation failed for %s: %s", filepath, e)

    return DEFAULT_THUMB_PATH if os.path.isfile(DEFAULT_THUMB_PATH) else None


async def get_video_duration(filepath: str) -> int:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrapped_values=1:nokey=1", filepath,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
        return int(float(out.decode().strip()))
    except Exception:
        return 0


# =====================================================================
# UPLOAD TO TELEGRAM (with progress)
# =====================================================================

async def render_task_message(task: Task):
    icon = {
        STATUS_QUEUED: "⏳",
        STATUS_DOWNLOADING: "📥",
        STATUS_SPLITTING: "✂️",
        STATUS_UPLOADING: "📤",
        STATUS_DONE: "✅",
        STATUS_FAILED: "❌",
        STATUS_CANCELLED: "🚫",
    }.get(task.status, "•")

    lines = [
        f"{icon} <b>{task.status}</b>",
        f"🆔 <code>{task.task_id}</code>",
        f"📄 <code>{task.file_name or 'fetching...'}</code>",
    ]
    if task.sub_total > 1:
        lines.append(f"📦 Part {task.sub_index}/{task.sub_total}")
    if task.status in (STATUS_DOWNLOADING, STATUS_UPLOADING):
        bar = progress_bar(task.progress_pct)
        lines.append(f"{bar} {task.progress_pct:.1f}%")
        lines.append(f"⚡ {humanbytes(task.speed)}/s   ⏱ ETA {human_eta(task.eta)}")
    if task.status == STATUS_FAILED and task.error:
        lines.append(f"⚠️ <code>{task.error[:300]}</code>")

    text = "\n".join(lines)
    markup = cancel_keyboard(task.task_id) if task.status in (
        STATUS_QUEUED, STATUS_DOWNLOADING, STATUS_SPLITTING, STATUS_UPLOADING
    ) else None
    await safe_edit(task.status_msg, text, markup)


async def upload_file(task: Task, filepath: str, part_index: int = 1, part_total: int = 1):
    """Uploads a single file (or part) to Telegram with progress callback. Retries on failure."""
    task.status = STATUS_UPLOADING
    task.sub_index = part_index
    task.sub_total = part_total
    task.file_name = os.path.basename(filepath)
    task.progress_pct = 0.0
    start = time.time()
    last_ui = [0.0]

    def progress_cb(current, total):
        now = time.time()
        if now - last_ui[0] < PROGRESS_UPDATE_INTERVAL and current != total:
            return
        last_ui[0] = now
        elapsed = max(now - start, 0.001)
        speed = current / elapsed
        eta = (total - current) / speed if speed > 0 else 0
        task.progress_pct = (current / total) * 100 if total else 0
        task.speed = speed
        task.eta = eta
        asyncio.create_task(render_task_message(task))

    ext = os.path.splitext(filepath)[1].lower()
    is_video = ext in VIDEO_EXTS and part_total == 1  # don't treat split parts as playable video

    last_err = None
    for attempt in range(1, MAX_RETRIES + 1):
        if task.cancelled:
            return False, "CANCELLED"
        try:
            caption = f"📦 <code>{os.path.basename(filepath)}</code>\n💾 {humanbytes(os.path.getsize(filepath))}"
            if is_video:
                thumb = await generate_thumbnail(filepath)
                duration = await get_video_duration(filepath)
                await app.send_video(
                    chat_id=task.chat_id,
                    video=filepath,
                    caption=caption,
                    thumb=thumb,
                    duration=duration,
                    progress=progress_cb,
                )
                if thumb and thumb != DEFAULT_THUMB_PATH:
                    with suppress(Exception):
                        os.remove(thumb)
            else:
                await app.send_document(
                    chat_id=task.chat_id,
                    document=filepath,
                    caption=caption,
                    thumb=DEFAULT_THUMB_PATH if os.path.isfile(DEFAULT_THUMB_PATH) else None,
                    progress=progress_cb,
                )
            return True, None
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            last_err = str(e)
            logger.warning("Upload attempt %d/%d failed for %s: %s", attempt, MAX_RETRIES, filepath, e)
            if attempt < MAX_RETRIES:
                await asyncio.sleep(RETRY_BACKOFF_SECONDS * attempt)

    return False, last_err or "Upload failed after retries"


# =====================================================================
# TASK WORKER
# =====================================================================

async def cleanup_paths(*paths):
    for p in paths:
        with suppress(Exception):
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.isfile(p):
                os.remove(p)


async def process_task(task: Task):
    out_dir = os.path.join(DOWNLOAD_DIR, task.task_id)
    try:
        if MEGA_EMAIL and MEGA_PASSWORD:
            await asyncio.to_thread(megacmd_login_sync, MEGA_EMAIL, MEGA_PASSWORD)

        if not check_disk_space(DOWNLOAD_DIR, 2 * 1024 * 1024 * 1024):
            task.status = STATUS_FAILED
            task.error = "Insufficient disk space to start download."
            await render_task_message(task)
            return

        await render_task_message(task)
        files, err = await mega_download(task, task.url, out_dir)

        if task.cancelled or err == "CANCELLED":
            task.status = STATUS_CANCELLED
            await render_task_message(task)
            return

        if err:
            task.status = STATUS_FAILED
            task.error = err
            await render_task_message(task)
            return

        if not files:
            task.status = STATUS_FAILED
            task.error = "No files were downloaded."
            await render_task_message(task)
            return

        total_files = len(files)
        for f_idx, filepath in enumerate(files, 1):
            if task.cancelled:
                task.status = STATUS_CANCELLED
                await render_task_message(task)
                return

            task.file_name = os.path.basename(filepath)
            file_size = os.path.getsize(filepath)

            if file_size > SPLIT_SIZE_BYTES:
                parts = await split_file(task, filepath, SPLIT_SIZE_BYTES)
                with suppress(Exception):
                    os.remove(filepath)  # remove original after split to save space

                for p_idx, part_path in enumerate(parts, 1):
                    if task.cancelled:
                        task.status = STATUS_CANCELLED
                        await render_task_message(task)
                        await cleanup_paths(out_dir)
                        return
                    ok, uerr = await upload_file(task, part_path, p_idx, len(parts))
                    with suppress(Exception):
                        os.remove(part_path)
                    if not ok:
                        task.status = STATUS_FAILED
                        task.error = uerr or "Upload failed"
                        await render_task_message(task)
                        await cleanup_paths(out_dir)
                        return
            else:
                ok, uerr = await upload_file(task, filepath, f_idx, total_files if total_files > 1 else 1)
                with suppress(Exception):
                    os.remove(filepath)
                if not ok:
                    task.status = STATUS_FAILED
                    task.error = uerr or "Upload failed"
                    await render_task_message(task)
                    await cleanup_paths(out_dir)
                    return

        task.status = STATUS_DONE
        task.progress_pct = 100.0
        await render_task_message(task)

    except Exception as e:
        logger.error("Task %s crashed: %s\n%s", task.task_id, e, traceback.format_exc())
        task.status = STATUS_FAILED
        task.error = f"Internal error: {e}"
        with suppress(Exception):
            await render_task_message(task)
    finally:
        await cleanup_paths(out_dir)


async def worker_loop():
    while True:
        task_id = await task_manager.queue.get()
        task = task_manager.get(task_id)
        if task is None:
            continue

        async with task_manager.semaphore:
            if task.cancelled:
                task.status = STATUS_CANCELLED
                with suppress(Exception):
                    await render_task_message(task)
            else:
                await process_task(task)

        await asyncio.sleep(60)  # keep finished task visible for 60s before pruning
        await task_manager.remove(task_id)


# =====================================================================
# BOT HANDLERS
# =====================================================================

@app.on_message(filters.command("start"))
async def start_cmd(c: Client, m: Message):
    await m.reply_text(
        "👋 <b>Mega → Telegram Bot</b>\n\n"
        "Send me a Mega.nz link and I'll download it and upload it here.\n\n"
        "<b>Commands:</b>\n"
        "/tasks — show all running tasks\n"
        "/cancel <code>&lt;task_id&gt;</code> — cancel a task\n"
    )


@app.on_message(filters.command("tasks"))
async def tasks_cmd(c: Client, m: Message):
    tasks = task_manager.all_tasks()
    if not tasks:
        return await m.reply_text("📭 No active tasks.")

    lines = ["📊 <b>Active Tasks Dashboard</b>\n"]
    buttons = []
    for t in tasks:
        lines.append(
            f"🆔 <code>{t.task_id}</code> | 👤 <code>{t.user_id}</code>\n"
            f"📄 <code>{t.file_name or '...'}</code>\n"
            f"📌 {t.status} — {t.progress_pct:.1f}%\n"
        )
        if t.status in (STATUS_QUEUED, STATUS_DOWNLOADING, STATUS_SPLITTING, STATUS_UPLOADING):
            buttons.append([InlineKeyboardButton(f"❌ Cancel {t.task_id}", callback_data=f"cancel_{t.task_id}")])

    await m.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
    )


@app.on_message(filters.command("cancel"))
async def cancel_cmd(c: Client, m: Message):
    args = m.text.split(maxsplit=1)
    if len(args) < 2:
        return await m.reply_text("❌ Usage: /cancel <task_id>")
    task_id = args[1].strip()
    if task_manager.cancel(task_id):
        await m.reply_text(f"🚫 Cancel requested for <code>{task_id}</code>.")
    else:
        await m.reply_text(f"❌ Task <code>{task_id}</code> not found.")


@app.on_callback_query(filters.regex(r"^cancel_"))
async def cancel_callback(c: Client, cq: CallbackQuery):
    task_id = cq.data.split("cancel_", 1)[1]
    ok = task_manager.cancel(task_id)
    await cq.answer("Cancel requested." if ok else "Task not found.", show_alert=False)


@app.on_message(filters.text & filters.private & ~filters.command(["start", "tasks", "cancel"]))
async def mega_link_handler(c: Client, m: Message):
    if not is_authorized(m.from_user.id):
        return await m.reply_text("⛔ You are not authorized to use this bot.")

    match = MEGA_LINK_RE.search(m.text or "")
    if not match:
        return await m.reply_text("❌ Send a valid Mega.nz link.")

    url = match.group(1)
    task_id = uuid.uuid4().hex[:8]

    status_msg = await m.reply_text(
        f"⏳ <b>Queued</b>\n🆔 <code>{task_id}</code>\n🔗 <code>{url[:80]}</code>",
        reply_markup=cancel_keyboard(task_id),
    )

    task = Task(
        task_id=task_id,
        user_id=m.from_user.id,
        chat_id=m.chat.id,
        url=url,
        status_msg=status_msg,
    )
    await task_manager.add(task)
    logger.info("Queued task %s for user %s: %s", task_id, m.from_user.id, url)


# =====================================================================
# ENTRYPOINT
# =====================================================================

async def main():
    worker_count = MAX_CONCURRENT_TASKS
    workers = [asyncio.create_task(worker_loop()) for _ in range(worker_count)]

    await app.start()
    logger.info("Bot started.")
    try:
        await asyncio.Event().wait()
    finally:
        for w in workers:
            w.cancel()
        await app.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
    except Exception as e:
        logger.error("Fatal error: %s\n%s", e, traceback.format_exc())
