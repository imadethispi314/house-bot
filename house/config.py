import os
import subprocess
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env first; _env is supported as a fallback for Windows users who rename it.
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR / "_env")

OBAMA_IMAGE_PATH = Path(os.getenv("OBAMIFY_TARGET") or (BASE_DIR / "assets" / "obama.jpg"))

QUESTION_NAME = os.getenv("QUESTION_COMMAND_NAME", "ʔʔʔ")  # looks like ???, which Discord rejects
QUESTION_ALIAS = "qqq"

# Upload / input size caps
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 25 * 1024 * 1024
MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_CONVERT_BYTES = 25 * 1024 * 1024
MAX_TXT_BYTES = 512 * 1024
DISCORD_MESSAGE_LIMIT = 2000
DEFAULT_UPLOAD_LIMIT = 8 * 1024 * 1024

MAX_CONCURRENT_JOBS = 2

# Obamify pixel morph tuning
GRID_MAX_SIDE = 128
GIF_MAX_SIDE = 384
SWAP_ITERS = 300
SPATIAL_WEIGHT = 0.15
STAGGER = 0.35

# Image effect caps
SCRAMBLE_IMAGE_MAX_SIDE = 1280
GLITCH_IMAGE_MAX_SIDE = 1600

# Video / audio limits
MAX_VIDEO_FRAMES = 1800  # ~60s at 30 fps
MAX_CLIP_SECONDS = 60
MAX_AUDIO_SECONDS = 300
OUT_FPS_CAP = 30
SAMPLE_RATE = 44100

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".flac"}

EMOJIS = [
    "🔥", "💀", "🤡", "👀", "✨", "🧀", "🚀", "🎉", "💯", "🤖",
    "🍌", "💩", "💎", "🗿", "🌀", "🌟", "🍕", "🐱", "⚡", "🌵",
    "🍄", "🎯", "🍀", "👻", "👾", "🥑", "🍔", "🎨", "🦄", "🐉",
]

# Avoid popping up console windows for subprocesses on Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class UserError(Exception):
    """Error caused by invalid input or missing setup; safe to show directly to users."""


class FFmpegError(Exception):
    """Internal ffmpeg failure."""
