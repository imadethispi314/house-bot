import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from house.config import (
    BASE_DIR,
    NO_WINDOW,
    SAMPLE_RATE,
    FFmpegError,
    UserError,
)

_ffmpeg_exe = None
_filter_names = None
_encoder_names = None


def _ffmpeg_candidates():
    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    env_path = os.getenv("FFMPEG_PATH")
    if env_path:
        yield env_path

    for folder in (BASE_DIR, BASE_DIR / "bin", BASE_DIR / "ffmpeg", BASE_DIR / "ffmpeg" / "bin"):
        candidate = folder / exe_name
        if candidate.is_file():
            yield str(candidate)

    on_path = shutil.which("ffmpeg")
    if on_path:
        yield on_path


def ffmpeg_path() -> str | None:
    """Return a working ffmpeg binary path, caching successful lookups."""
    global _ffmpeg_exe
    if _ffmpeg_exe and Path(_ffmpeg_exe).exists():
        return _ffmpeg_exe

    for candidate in _ffmpeg_candidates():
        try:
            proc = subprocess.run(
                [candidate, "-version"],
                capture_output=True,
                timeout=15,
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            _ffmpeg_exe = candidate
            return candidate
    return None


def require_ffmpeg() -> str:
    exe = ffmpeg_path()
    if not exe:
        raise UserError("My host doesn't have ffmpeg installed, so I can't do video or audio right now.")
    return exe


def ffmpeg_version() -> str | None:
    exe = ffmpeg_path()
    if not exe:
        return None
    proc = subprocess.run(
        [exe, "-version"],
        capture_output=True,
        timeout=15,
        creationflags=NO_WINDOW,
    )
    lines = proc.stdout.decode("utf-8", "replace").splitlines()
    return lines[0] if lines else "unknown version"


def _query_ffmpeg_capabilities(flag: str, pattern: str) -> set[str] | None:
    exe = ffmpeg_path()
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, "-hide_banner", flag],
            capture_output=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = proc.stdout.decode("utf-8", "replace")
    return set(re.findall(pattern, text, re.M))


def has_filter(name: str) -> bool:
    global _filter_names
    if _filter_names is None:
        _filter_names = _query_ffmpeg_capabilities("-filters", r"^\s*[TSC.]{3}\s+(\S+)")
        if _filter_names is None:
            return False
    return name in _filter_names


def has_encoder(name: str) -> bool:
    global _encoder_names
    if _encoder_names is None:
        _encoder_names = _query_ffmpeg_capabilities("-encoders", r"^\s*[VAS][.FSXBD]{5}\s+(\S+)")
        if _encoder_names is None:
            return False
    return name in _encoder_names


def run_ffmpeg(args, timeout: int = 120, stdin: bytes | None = None):
    exe = require_ffmpeg()
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error"]
    if stdin is None:
        cmd.append("-nostdin")
    cmd.extend(str(arg) for arg in args)

    try:
        proc = subprocess.run(
            cmd,
            input=stdin,
            capture_output=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise UserError("That took way too long to process. Try a shorter clip.") from None

    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace")[-600:]
        raise FFmpegError(tail)
    return proc


def media_info(path) -> dict:
    """Probe a media file with ffmpeg and return stream metadata."""
    exe = require_ffmpeg()
    try:
        proc = subprocess.run(
            [exe, "-hide_banner", "-i", str(path)],
            capture_output=True,
            timeout=30,
            creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise UserError("I couldn't read that file.") from None

    info = proc.stderr.decode("utf-8", "replace")
    video_match = re.search(r"Stream #\S+.*: Video:.*", info)
    has_video = video_match is not None
    has_audio = re.search(r"Stream #\S+.*: Audio:", info) is not None

    fps = 30.0
    if video_match:
        fps_match = re.search(r"([\d.]+) fps", video_match.group(0))
        if fps_match:
            try:
                parsed_fps = float(fps_match.group(1))
                if 1.0 <= parsed_fps <= 240.0:
                    fps = parsed_fps
            except ValueError:
                pass

    width = None
    height = None
    if video_match:
        size_match = re.search(r"\b(\d{2,5})x(\d{2,5})\b", video_match.group(0))
        if size_match:
            width = int(size_match.group(1))
            height = int(size_match.group(2))
            rot_match = (
                re.search(r"rotation of (-?[\d.]+) degrees", info)
                or re.search(r"rotate\s*:\s*(-?\d+)", info)
            )
            if rot_match and round(abs(float(rot_match.group(1)))) % 180 == 90:
                width, height = height, width

    duration = None
    dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if dur_match:
        hours, mins, secs = dur_match.groups()
        duration = int(hours) * 3600 + int(mins) * 60 + float(secs)

    return {
        "has_video": has_video,
        "has_audio": has_audio,
        "fps": fps,
        "width": width,
        "height": height,
        "duration": duration,
    }


@contextmanager
def temp_workspace(data: bytes, ext: str):
    """Create a temp directory containing the input bytes as `in<ext>`."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        src = tmp / f"in{ext}"
        src.write_bytes(data)
        yield tmp, src


def cap_resolution_filter(max_pixels: int) -> str:
    """Scale filter that shrinks oversized frames to fit max_pixels with even dimensions."""
    return f"scale=w=trunc(iw*min(1\\,sqrt({max_pixels}/(iw*ih)))/2)*2:h=-2"


def shrink_filter(factor: float) -> str:
    return f"scale=w=trunc(iw*{factor}/2)*2:h=-2"


def decode_pcm(path, seconds: float, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Decode the first audio stream to stereo 16-bit PCM."""
    proc = run_ffmpeg(
        [
            "-i", path, "-map", "0:a:0", "-vn", "-t", f"{seconds:.3f}",
            "-ac", 2, "-ar", sample_rate, "-f", "s16le", "pipe:1",
        ],
        timeout=120,
    )
    pcm = np.frombuffer(proc.stdout, dtype=np.int16)
    usable = len(pcm) // 2 * 2
    return pcm[:usable].reshape(-1, 2)


def write_wav(path, pcm: np.ndarray, sample_rate: int = SAMPLE_RATE):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())


def encode_h264_ladder(
    src,
    out_path: Path,
    build_vf,
    size_limit: int,
    has_audio: bool,
    in_args=(),
    af: str | None = None,
    ladder=((26, 1.0), (32, 0.7), (38, 0.5)),
) -> bool:
    """Try encoding to H.264 with progressively lower quality/scale until under size_limit."""
    for crf, factor in ladder:
        args = [*in_args, "-i", src, "-vf", build_vf(factor)]
        if has_audio:
            if af:
                args.extend(["-af", af])
            args.extend(["-c:a", "aac", "-b:a", "96k"])
        else:
            args.append("-an")
        args.extend([
            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf,
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path,
        ])
        run_ffmpeg(args, timeout=240)
        if out_path.stat().st_size <= size_limit:
            return True
    return False


def read_bytes_io(path: Path) -> io.BytesIO:
    return io.BytesIO(path.read_bytes())
