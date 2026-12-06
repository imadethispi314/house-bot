import io
import logging
import random
import struct
import subprocess
from pathlib import Path

import numpy as np

import house.effects.imagefx as imagefx
from house.config import (
    DEFAULT_UPLOAD_LIMIT,
    MAX_AUDIO_SECONDS,
    MAX_CLIP_SECONDS,
    MAX_VIDEO_FRAMES,
    NO_WINDOW,
    OUT_FPS_CAP,
    SAMPLE_RATE,
    FFmpegError,
    UserError,
)
from house.core.corrupt import corrupt_video
from house.core.ffmpeg import (
    cap_resolution_filter,
    decode_pcm,
    encode_h264_ladder,
    media_info,
    require_ffmpeg,
    run_ffmpeg,
    shrink_filter,
    temp_workspace,
    write_wav,
)
from house.effects.video_edit import edit_video

log = logging.getLogger("bot")

FADE_SECONDS = 0.004  # short cross-ramp on each audio slice to avoid clicks
FRAME_PIXELS = 409_600
SIZE_LADDER = ((26, 1.0), (31, 0.67), (35, 0.45))

INFINITE_DURATIONS_MS = {
    "forever": float("inf"),
    "huge": 3.15e12,  # ~100 years
}


def _reorder_pcm(pcm: np.ndarray, spans: list[tuple[int, int]]) -> np.ndarray:
    fade_samples = int(SAMPLE_RATE * FADE_SECONDS)
    pieces = []

    for start, end in spans:
        segment = pcm[start:end].astype(np.float32)
        if len(segment) == 0:
            continue
        fade = min(fade_samples, len(segment) // 2)
        if fade > 1:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)[:, None]
            segment[:fade] *= ramp
            segment[-fade:] *= ramp[::-1]
        pieces.append(segment)

    if not pieces:
        return pcm[:0]
    joined = np.concatenate(pieces)
    return np.clip(joined, -32768, 32767).astype(np.int16)


# ---------- /scramble_video ----------

def _read_jpeg_frames(src: Path, fps: float) -> list[bytes]:
    vf = f"fps={fps:.3f},{cap_resolution_filter(FRAME_PIXELS)}"
    try:
        proc = run_ffmpeg(
            [
                "-i", src, "-map", "0:v:0", "-an", "-vf", vf,
                "-frames:v", MAX_VIDEO_FRAMES + 1, "-c:v", "mjpeg", "-q:v", 6,
                "-f", "image2pipe", "pipe:1",
            ],
            timeout=180,
        )
    except FFmpegError:
        raise UserError("I couldn't read that video.") from None

    blob = proc.stdout
    arr = np.frombuffer(blob, dtype=np.uint8)
    starts = np.flatnonzero((arr[:-1] == 0xFF) & (arr[1:] == 0xD8))
    ends = np.append(starts[1:], len(blob))
    return [blob[start:end] for start, end in zip(starts, ends)]


def _plan_frame_chunks(num_frames: int) -> list[tuple[int, int]]:
    chunks = []
    idx = 0
    while idx < num_frames:
        step = random.randint(4, 24)
        chunks.append((idx, min(idx + step, num_frames)))
        idx += step
    random.shuffle(chunks)
    return chunks


def _encode_jpeg_stream(
    stream: bytes,
    fps: float,
    wav_path: Path | None,
    out_path: Path,
    crf: int,
    factor: float,
):
    args = ["-f", "image2pipe", "-framerate", f"{fps:.3f}", "-c:v", "mjpeg", "-i", "pipe:0"]
    if wav_path:
        args.extend(["-i", wav_path])
    args.extend(["-map", "0:v:0"])
    if wav_path:
        args.extend(["-map", "1:a:0"])
    if factor < 1:
        args.extend(["-vf", shrink_filter(factor)])
    args.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p"])
    if wav_path:
        args.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
    args.extend(["-movflags", "+faststart", out_path])
    run_ffmpeg(args, timeout=180, stdin=stream)


def scramble_video(
    data: bytes,
    ext: str = ".mp4",
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str | None]:
    """Slice a video into random chunks and shuffle picture and sound together."""
    with temp_workspace(data, ext) as (tmp, src):
        out_path = tmp / "out.mp4"
        info = media_info(src)
        if not info["has_video"]:
            raise UserError("I can't find a video track in that file.")

        fps = min(info["fps"], OUT_FPS_CAP)
        frames = _read_jpeg_frames(src, fps)
        note = None
        if len(frames) > MAX_VIDEO_FRAMES:
            frames = frames[:MAX_VIDEO_FRAMES]
            note = f"Only the first {int(MAX_VIDEO_FRAMES / fps)} seconds were used."
        if len(frames) < 8:
            raise UserError("That video is too short to scramble.")

        chunks = _plan_frame_chunks(len(frames))
        frame_order = [idx for start, end in chunks for idx in range(start, end)]
        stream = b"".join(frames[idx] for idx in frame_order)
        del frames

        wav_path = None
        if info["has_audio"]:
            try:
                seconds = len(frame_order) / fps
                pcm = decode_pcm(src, seconds)
                needed = int(round(seconds * SAMPLE_RATE))
                if len(pcm) < needed:
                    pad = np.zeros((needed - len(pcm), 2), dtype=np.int16)
                    pcm = np.vstack([pcm, pad])

                spans = [
                    (int(round(a / fps * SAMPLE_RATE)), int(round(b / fps * SAMPLE_RATE)))
                    for a, b in chunks
                ]
                wav_path = tmp / "audio.wav"
                write_wav(wav_path, _reorder_pcm(pcm, spans))
            except FFmpegError:
                log.warning("couldn't decode audio, sending the video without it")
                wav_path = None
                audio_note = "(I couldn't read the audio track, so it's silent.)"
                note = f"{note} {audio_note}" if note else audio_note

        for crf, factor in SIZE_LADDER:
            try:
                _encode_jpeg_stream(stream, fps, wav_path, out_path, crf, factor)
            except FFmpegError as exc:
                log.error("scramble encode failed: %s", exc)
                raise UserError("I couldn't encode the scrambled video.") from None
            if out_path.stat().st_size <= size_limit:
                return io.BytesIO(out_path.read_bytes()), note

        raise UserError("The scrambled video is too big to upload. Try a shorter clip.")


# ---------- /scramble_audio ----------

def scramble_audio(
    data: bytes,
    ext: str = ".mp3",
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> io.BytesIO:
    """Chop an audio file into random 0.1-0.6s slices and shuffle them."""
    with temp_workspace(data, ext) as (tmp, src):
        out_path = tmp / "out.mp3"
        info = media_info(src)
        if not info["has_audio"]:
            raise UserError("I can't find any audio in that file.")

        try:
            pcm = decode_pcm(src, MAX_AUDIO_SECONDS)
        except FFmpegError:
            raise UserError("I couldn't read that audio file.") from None

        if len(pcm) < SAMPLE_RATE:
            raise UserError("That clip is too short to scramble.")

        spans = []
        pos = 0
        while pos < len(pcm):
            step = int(random.uniform(0.1, 0.6) * SAMPLE_RATE)
            spans.append((pos, min(pos + step, len(pcm))))
            pos += step
        random.shuffle(spans)
        raw_pcm = _reorder_pcm(pcm, spans).tobytes()

        for bitrate in ("160k", "96k"):
            run_ffmpeg(
                [
                    "-f", "s16le", "-ar", SAMPLE_RATE, "-ac", 2, "-i", "pipe:0",
                    "-c:a", "libmp3lame", "-b:a", bitrate, "-f", "mp3", out_path,
                ],
                timeout=120,
                stdin=raw_pcm,
            )
            if out_path.stat().st_size <= size_limit:
                return io.BytesIO(out_path.read_bytes())

        raise UserError("The result is too big to upload. Try a shorter clip.")


# ---------- /pixelate, /slowed_reverb, /infinite, /caseoh, /ruin ----------

def pixelate_video(
    data: bytes,
    ext: str = ".mp4",
    block: int = 12,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> io.BytesIO:
    with temp_workspace(data, ext) as (tmp, src):
        out_path = tmp / "out.mp4"
        info = media_info(src)
        if not info["has_video"] or not info["width"]:
            raise UserError("I can't find a video track in that file.")

        scale = min(1.0, (921_600 / (info["width"] * info["height"])) ** 0.5)
        small_w = max(2, int(info["width"] * scale / block) // 2 * 2)
        small_h = max(2, int(info["height"] * scale / block) // 2 * 2)

        def build_vf(factor: float) -> str:
            base = f"scale={small_w}:{small_h}:flags=area,scale={small_w * block}:{small_h * block}:flags=neighbor"
            if factor < 1:
                return f"{base},scale=trunc(iw*{factor}/2)*2:-2:flags=neighbor"
            return base

        if not encode_h264_ladder(src, out_path, build_vf, size_limit, info["has_audio"], ("-t", MAX_CLIP_SECONDS)):
            raise UserError("The result is too big to upload. Try a shorter clip.")
        return io.BytesIO(out_path.read_bytes())


def slowed_reverb(
    data: bytes,
    ext: str = ".mp3",
    slow: int = 80,
    reverb: int = 50,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str]:
    speed_ratio = slow / 100
    reverb_ratio = reverb / 100

    af = f"aresample=44100,asetrate={44100 * speed_ratio:.0f},aresample=44100"
    if reverb_ratio > 0:
        decays = "|".join(f"{decay * reverb_ratio:.2f}" for decay in (0.6, 0.5, 0.4, 0.3))
        af += f",aecho=0.8:0.88:60|120|200|320:{decays}"
    af += ",lowpass=f=7000"

    with temp_workspace(data, ext) as (tmp, src):
        info = media_info(src)
        if not info["has_audio"]:
            raise UserError("There's no sound in that file to slow down.")

        if info["has_video"]:
            out_path = tmp / "out.mp4"

            def build_vf(factor: float) -> str:
                vf = f"setpts=PTS/{speed_ratio:.3f},{cap_resolution_filter(FRAME_PIXELS * 2)}"
                if factor < 1:
                    vf += f",{shrink_filter(factor)}"
                return vf

            if not encode_h264_ladder(src, out_path, build_vf, size_limit, True, ("-t", MAX_CLIP_SECONDS), af):
                raise UserError("The result is too big to upload. Try a shorter clip.")
            return io.BytesIO(out_path.read_bytes()), "slowed_reverb.mp4"

        out_path = tmp / "out.mp3"
        for kbps in (160, 96, 64):
            run_ffmpeg(
                [
                    "-i", src, "-vn", "-t", MAX_AUDIO_SECONDS, "-af", af,
                    "-c:a", "libmp3lame", "-b:a", f"{kbps}k", out_path,
                ],
                timeout=180,
            )
            if out_path.stat().st_size <= size_limit:
                return io.BytesIO(out_path.read_bytes()), "slowed_reverb.mp3"

        raise UserError("The result is too big to upload. Try a shorter piece.")


def infinite_video(
    data: bytes,
    ext: str = ".mp4",
    how: str = "forever",
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> io.BytesIO:
    """Transcode to WebM and patch the container Duration header."""
    with temp_workspace(data, ext) as (tmp, src):
        out_path = tmp / "out.webm"
        info = media_info(src)
        if not info["has_video"]:
            raise UserError("I can't find a video track in that file.")

        args = [
            "-i", src, "-t", MAX_CLIP_SECONDS, "-vf", cap_resolution_filter(FRAME_PIXELS * 2),
            "-c:v", "libvpx-vp9", "-b:v", 0, "-crf", 38, "-deadline", "realtime",
            "-cpu-used", 8, "-row-mt", 1, "-pix_fmt", "yuv420p",
        ]
        args.extend(["-c:a", "libopus", "-b:a", "64k"] if info["has_audio"] else ["-an"])
        if how == "unknown":
            args.extend(["-live", 1])

        try:
            run_ffmpeg([*args, "-f", "webm", out_path], timeout=240)
        except FFmpegError:
            raise UserError("My ffmpeg can't make webm files (it needs libvpx-vp9).") from None

        raw = bytearray(out_path.read_bytes())
        if how != "unknown":
            # EBML element 0x4489 (Duration) with 8-byte size marker 0x88
            dur_offset = raw.find(b"\x44\x89\x88", 0, 4096)
            if dur_offset < 0:
                raise UserError("I couldn't find the duration inside the webm, sorry.")
            raw[dur_offset + 3 : dur_offset + 11] = struct.pack(">d", INFINITE_DURATIONS_MS[how])

        if len(raw) > size_limit:
            raise UserError("The result is too big to upload. Try a shorter clip.")
        return io.BytesIO(bytes(raw))


def caseoh_video(
    data: bytes,
    ext: str = ".mp4",
    strength: int = 6,
    pitch: int = 160,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> io.BytesIO:
    """Apply cheek bulge frame-by-frame and pitch-shift the audio without changing speed."""
    with temp_workspace(data, ext) as (tmp, src):
        mid_path = tmp / "mid.mp4"
        out_path = tmp / "out.mp4"

        info = media_info(src)
        if not info["has_video"] or not info["width"]:
            raise UserError("I can't find a video track in that file.")

        fps = min(info["fps"], OUT_FPS_CAP)
        duration = min(float(MAX_CLIP_SECONDS), info["duration"] or float(MAX_CLIP_SECONDS))
        scale = min(1.0, (FRAME_PIXELS * 1.5 / (info["width"] * info["height"])) ** 0.5)
        width = max(2, int(info["width"] * scale) // 2 * 2)
        height = max(2, int(info["height"] * scale) // 2 * 2)

        exe = require_ffmpeg()
        pitch_ratio = pitch / 100

        dec = subprocess.Popen(
            [
                exe, "-v", "error", "-t", str(duration), "-i", str(src),
                "-vf", f"fps={fps:.3f},scale={width}:{height}",
                "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )

        enc_cmd = [
            exe, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{width}x{height}", "-r", f"{fps:.3f}", "-i", "-", "-i", str(src), "-map", "0:v",
        ]
        if info["has_audio"]:
            enc_cmd.extend(["-map", "1:a:0"])
            if pitch != 100:
                af = f"aresample=44100,asetrate={44100 * pitch_ratio:.0f},aresample=44100,atempo={1 / pitch_ratio:.4f}"
                enc_cmd.extend(["-af", af])
            enc_cmd.extend(["-c:a", "aac", "-b:a", "96k"])
        enc_cmd.extend([
            "-t", f"{duration:.3f}", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "24", "-pix_fmt", "yuv420p", "-shortest", "-movflags", "+faststart", str(mid_path),
        ])
        enc = subprocess.Popen(
            enc_cmd,
            stdin=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )

        try:
            tracker = imagefx.FaceTracker()
            frame_bytes = width * height * 3
            while True:
                raw_frame = dec.stdout.read(frame_bytes)
                if len(raw_frame) < frame_bytes:
                    break
                frame = np.frombuffer(raw_frame, dtype=np.uint8).reshape(height, width, 3)
                warped = imagefx.face_bulge(frame, strength, tracker)
                enc.stdin.write(warped.tobytes())

            enc.stdin.close()
            if enc.wait(timeout=180) != 0 or not mid_path.exists():
                raise UserError("I couldn't encode the result.")
        except (OSError, subprocess.SubprocessError):
            raise UserError("I couldn't encode the result.") from None
        finally:
            for proc in (dec, enc):
                if proc.poll() is None:
                    proc.kill()
            if dec.stdout:
                dec.stdout.close()
            if enc.stdin and not enc.stdin.closed:
                enc.stdin.close()

        if mid_path.stat().st_size <= size_limit:
            return io.BytesIO(mid_path.read_bytes())

        def build_shrink_vf(factor: float) -> str:
            return "null" if factor >= 1 else shrink_filter(factor)

        if not encode_h264_ladder(mid_path, out_path, build_shrink_vf, size_limit, info["has_audio"]):
            raise UserError("The result is too big to upload. Try a shorter clip.")
        return io.BytesIO(out_path.read_bytes())


def ruin_video(
    data: bytes,
    ext: str = ".mp4",
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
    forever: bool = False,
) -> tuple[io.BytesIO, str]:
    """Chain caseoh, extreme compression/resizing, pixelation, and corruption."""
    edit_opts = dict(
        aspect=random.choice(["4:1", "1:3"]),
        fit="stretch",
        resolution="144p",
        quality="potato",
        audio_quality="potato",
        volume=300,
        speed=1.0,
        rotate="none",
        look="vivid",
        fps="10",
        reverse=False,
        start=0,
        length=0,
        save_as="mp4",
    )

    step_data = caseoh_video(data, ext, 8, 170, size_limit).getvalue()
    buf = edit_video(step_data, ".mp4", edit_opts, size_limit)[0]
    buf = pixelate_video(buf.getvalue(), ".mp4", 4, size_limit)
    buf, _ = corrupt_video(buf.getvalue(), ".mp4", 10, "both", size_limit, "mix")

    if forever:
        return infinite_video(buf.getvalue(), ".mp4", "forever", size_limit), "ruined_forever.webm"
    return buf, "ruined.mp4"


EQ_PRESETS = {
    "bass_boost": (12.0, 0.0, 0.0),
    "vocal": (-4.0, 6.0, 4.0),
    "warm": (5.0, 1.0, -3.0),
    "treble_boost": (0.0, 0.0, 10.0),
    "tinny": (-14.0, 4.0, 8.0),
    "underwater": (8.0, -10.0, -18.0),
    "earrape": (20.0, 12.0, 12.0),
}


def _apply_audio_filter(
    data: bytes,
    ext: str,
    af: str,
    out_stem: str,
    size_limit: int,
) -> tuple[io.BytesIO, str]:
    with temp_workspace(data, ext) as (tmp, src):
        info = media_info(src)
        if not info["has_audio"]:
            raise UserError("There's no audio track in that file.")

        if info["has_video"]:
            out_path = tmp / "out.mp4"
            # Try stream-copying video first so EQ on videos is instant
            try:
                run_ffmpeg(
                    [
                        "-i", src, "-t", MAX_CLIP_SECONDS,
                        "-c:v", "copy", "-af", af,
                        "-c:a", "aac", "-b:a", "160k",
                        "-movflags", "+faststart", out_path,
                    ],
                    timeout=180,
                )
                if out_path.stat().st_size <= size_limit:
                    return io.BytesIO(out_path.read_bytes()), f"{out_stem}.mp4"
            except FFmpegError:
                pass

            def build_vf(factor: float) -> str:
                vf = cap_resolution_filter(FRAME_PIXELS * 2)
                return f"{vf},{shrink_filter(factor)}" if factor < 1 else vf

            if not encode_h264_ladder(src, out_path, build_vf, size_limit, True, ("-t", MAX_CLIP_SECONDS), af):
                raise UserError("The result is too big to upload. Try a shorter clip.")
            return io.BytesIO(out_path.read_bytes()), f"{out_stem}.mp4"

        out_path = tmp / "out.mp3"
        for kbps in (192, 128, 64):
            run_ffmpeg(
                [
                    "-i", src, "-vn", "-t", MAX_AUDIO_SECONDS, "-af", af,
                    "-c:a", "libmp3lame", "-b:a", f"{kbps}k", out_path,
                ],
                timeout=180,
            )
            if out_path.stat().st_size <= size_limit:
                return io.BytesIO(out_path.read_bytes()), f"{out_stem}.mp3"

        raise UserError("The result is too big to upload. Try a shorter piece.")


def equalize_basic(
    data: bytes,
    ext: str = ".mp3",
    preset: str | None = None,
    bass: float = 0.0,
    mids: float = 0.0,
    treble: float = 0.0,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str]:
    if preset and preset in EQ_PRESETS:
        bass, mids, treble = EQ_PRESETS[preset]

    filters = []
    if bass:
        filters.append(f"bass=g={bass:.1f}:f=100:w=0.6")
    if mids:
        filters.append(f"equalizer=f=1000:width_type=q:w=1.0:g={mids:.1f}")
    if treble:
        filters.append(f"treble=g={treble:.1f}:f=4000:w=0.6")
    if not filters:
        raise UserError("Pick a preset or change at least one slider.")
    if preset != "earrape":
        filters.append("alimiter=limit=0.95")

    return _apply_audio_filter(data, ext, ",".join(filters), "eq", size_limit)


def equalize_pro(
    data: bytes,
    ext: str = ".mp3",
    bands: dict[int, float] | None = None,
    q_factor: float = 1.4,
    preamp: float = 0.0,
    limiter: bool = True,
    custom_bands: str | None = None,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str]:
    filters: list[str] = []
    if preamp:
        filters.append(f"volume={preamp:.1f}dB")

    for freq, gain in (bands or {}).items():
        if gain:
            filters.append(f"equalizer=f={freq}:width_type=q:w={q_factor:.2f}:g={gain:.1f}")

    if custom_bands:
        for chunk in custom_bands.split(","):
            parts = [p.strip() for p in chunk.split(":") if p.strip()]
            if len(parts) < 2:
                raise UserError("Use `freq:gain` or `freq:gain:q` for custom_bands (e.g. `120:6:1.2, 3500:-4`).")
            try:
                f = max(20.0, min(20000.0, float(parts[0])))
                g = max(-30.0, min(30.0, float(parts[1])))
                q = max(0.1, min(10.0, float(parts[2]))) if len(parts) >= 3 else q_factor
            except ValueError:
                raise UserError("Custom bands must be numbers like `120:6:1.2`.") from None
            filters.append(f"equalizer=f={f:.1f}:width_type=q:w={q:.2f}:g={g:.1f}")

    if not filters:
        raise UserError("Adjust at least one band, preamp, or custom_bands.")
    if limiter:
        filters.append("alimiter=limit=0.95")

    return _apply_audio_filter(data, ext, ",".join(filters), "eq_pro", size_limit)
