import io
import math
import os
import random
import textwrap
import zipfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from house.config import MAX_CLIP_SECONDS, MAX_VIDEO_FRAMES, OUT_FPS_CAP, FFmpegError, UserError
from house.core.ffmpeg import cap_resolution_filter, media_info, run_ffmpeg, shrink_filter, temp_workspace

_MAX_FRAMES = 90
_MAX_SIDE = 640
_VIDEO_FRAME_PIXELS = 409_600
_VIDEO_SIZE_LADDER = ((26, 1.0), (31, 0.67), (35, 0.45))

_FONT_CANDIDATES_BOLD = [
    r"C:\Windows\Fonts\impact.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

_FONT_CANDIDATES_SERIF = [
    r"C:\Windows\Fonts\times.ttf",
    r"C:\Windows\Fonts\georgia.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
]


def _load_font(size: int, serif: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES_SERIF if serif else _FONT_CANDIDATES_BOLD
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def decode_media(data: bytes, max_side: int = _MAX_SIDE) -> tuple[list[Image.Image], list[int], bool]:
    try:
        img = Image.open(io.BytesIO(data))
    except (OSError, ValueError, SyntaxError):
        raise UserError("I couldn't read that image or GIF.") from None

    n_frames = getattr(img, "n_frames", 1)
    is_animated = n_frames > 1
    frames: list[Image.Image] = []
    durations: list[int] = []

    step = max(1, math.ceil(n_frames / _MAX_FRAMES)) if is_animated else 1
    for idx in range(0, n_frames, step):
        img.seek(idx)
        frame = ImageOps.exif_transpose(img).convert("RGBA")
        if max(frame.size) > max_side:
            frame.thumbnail((max_side, max_side), Image.LANCZOS)
        frames.append(frame)
        dur = int(img.info.get("duration", 80) or 80) * step
        durations.append(max(20, dur))
        if len(frames) >= _MAX_FRAMES:
            break

    return frames, durations, is_animated


def encode_media(
    frames: list[Image.Image],
    durations: list[int],
    size_limit: int,
    force_gif: bool = False,
) -> tuple[io.BytesIO, str]:
    is_gif = force_gif or len(frames) > 1
    if not is_gif:
        img = frames[0]
        while True:
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            if buf.tell() <= size_limit or min(img.size) < 64:
                buf.seek(0)
                return buf, "image.png"
            img = img.resize(
                (max(1, int(img.width * 0.75)), max(1, int(img.height * 0.75))),
                Image.LANCZOS,
            )

    working = list(frames)
    durs = list(durations) if len(durations) == len(working) else [60] * len(working)
    for scale in (1.0, 0.75, 0.5):
        scaled = [
            f.resize((max(2, int(f.width * scale)), max(2, int(f.height * scale))), Image.LANCZOS)
            if scale < 1.0
            else f
            for f in working
        ]
        rgb_frames = []
        for f in scaled:
            bg = Image.new("RGBA", f.size, (255, 255, 255, 255))
            comp = Image.alpha_composite(bg, f).convert("RGB")
            rgb_frames.append(comp.quantize(colors=256, method=Image.Quantize.MEDIANCUT))
        buf = io.BytesIO()
        rgb_frames[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=rgb_frames[1:],
            duration=durs,
            loop=0,
            optimize=True,
        )
        if buf.tell() <= size_limit or scale == 0.5:
            buf.seek(0)
            return buf, "image.gif"
    buf.seek(0)
    return buf, "image.gif"


def _decode_video_frames(src: Path, fps: float) -> list[Image.Image]:
    vf = f"fps={fps:.3f},{cap_resolution_filter(_VIDEO_FRAME_PIXELS)}"
    try:
        proc = run_ffmpeg(
            [
                "-i", src, "-map", "0:v:0", "-an", "-vf", vf,
                "-frames:v", MAX_VIDEO_FRAMES, "-c:v", "mjpeg", "-q:v", 4,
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
    frames = []
    for start, end in zip(starts, ends):
        frames.append(Image.open(io.BytesIO(blob[start:end])).convert("RGBA"))
    if not frames:
        raise UserError("That video has no frames.")
    return frames


def _build_audio_filter(ops: list[tuple[str, dict[str, Any]]]) -> str | None:
    filters: list[str] = []
    for name, opts in ops:
        if name == "reverse":
            filters.append("areverse")
        elif name == "ping_pong":
            filters.append("asplit[a1][a2];[a2]areverse[ar];[a1][ar]concat=n=2:v=0:a=1")
        elif name == "speed":
            mult = max(0.25, min(5.0, float(opts.get("multiplier", 2.0))))
            # Chain atempo filters since FFmpeg atempo supports 0.5..2.0 per stage
            m = mult
            while m > 2.0:
                filters.append("atempo=2.0")
                m /= 2.0
            while m < 0.5:
                filters.append("atempo=0.5")
                m /= 0.5
            filters.append(f"atempo={m:.4f}")
    return ",".join(filters) if filters else None


def _encode_video_frames(
    frames: list[Image.Image],
    fps: float,
    src_path: Path,
    has_audio: bool,
    audio_filter: str | None,
    tmp: Path,
    size_limit: int,
) -> bytes:
    # Ensure consistent dimensions across all frames
    tw, th = frames[0].size
    jpeg_chunks = []
    for f in frames:
        if f.size != (tw, th):
            f = f.resize((tw, th), Image.LANCZOS)
        bg = Image.new("RGBA", (tw, th), (0, 0, 0, 255))
        rgb = Image.alpha_composite(bg, f).convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=92)
        jpeg_chunks.append(buf.getvalue())
    stream = b"".join(jpeg_chunks)

    out_path = tmp / "out.mp4"
    for crf, factor in _VIDEO_SIZE_LADDER:
        vf_parts = []
        if factor < 1.0:
            vf_parts.append(shrink_filter(factor))
        vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
        vf = ",".join(vf_parts)

        args = [
            "-f", "image2pipe", "-framerate", f"{fps:.3f}", "-c:v", "mjpeg", "-i", "pipe:0",
        ]
        if has_audio:
            args.extend(["-i", src_path])
        args.extend(["-map", "0:v:0"])
        if has_audio:
            args.extend(["-map", "1:a:0"])
            if audio_filter:
                args.extend(["-af", audio_filter])
        args.extend([
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p",
        ])
        if has_audio:
            args.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
        else:
            args.append("-an")
        args.extend(["-movflags", "+faststart", out_path])

        run_ffmpeg(args, timeout=240, stdin=stream)
        if out_path.stat().st_size <= size_limit:
            return out_path.read_bytes()

    raise UserError("The processed video is too big to upload.")


def _op_flip(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    return [ImageOps.flip(f) for f in frames], durations


def _op_flop(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    return [ImageOps.mirror(f) for f in frames], durations


def _op_rotate(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    deg = float(opts.get("degrees", 90))
    return [f.rotate(-deg, expand=True, resample=Image.BICUBIC) for f in frames], durations


def _op_invert(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    out = []
    for f in frames:
        r, g, b, a = f.split()
        inv = ImageOps.invert(Image.merge("RGB", (r, g, b)))
        ir, ig, ib = inv.split()
        out.append(Image.merge("RGBA", (ir, ig, ib, a)))
    return out, durations


def _op_grayscale(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    out = []
    for f in frames:
        a = f.getchannel("A")
        gray = ImageOps.grayscale(f).convert("RGB")
        r, g, b = gray.split()
        out.append(Image.merge("RGBA", (r, g, b, a)))
    return out, durations


def _op_blur(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    strength = max(0.5, min(30.0, float(opts.get("strength", 4.0))))
    return [f.filter(ImageFilter.GaussianBlur(radius=strength)) for f in frames], durations


def _op_bloom(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    radius = max(1, min(40, int(opts.get("radius", 12))))
    brightness = max(10, min(300, int(opts.get("brightness", 100)))) / 100.0
    sharpness = max(0, min(100, int(opts.get("sharpness", 25)))) / 25.0
    out = []
    for f in frames:
        rgb = f.convert("RGB")
        bright = rgb.point(lambda p: max(0, p - 140) * 2)
        glow = bright.filter(ImageFilter.GaussianBlur(radius=radius))
        glow = ImageEnhance.Brightness(glow).enhance(brightness)
        arr = np.clip(np.array(rgb, dtype=np.int16) + np.array(glow, dtype=np.int16), 0, 255).astype(np.uint8)
        res = Image.fromarray(arr, "RGB")
        if sharpness > 0:
            res = ImageEnhance.Sharpness(res).enhance(1.0 + sharpness)
        res.putalpha(f.getchannel("A"))
        out.append(res)
    return out, durations


def _op_neon(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    out = []
    for f in frames:
        bgr = cv2.cvtColor(np.array(f.convert("RGB")), cv2.COLOR_RGB2BGR)
        edges = cv2.Laplacian(cv2.GaussianBlur(bgr, (3, 3), 0), cv2.CV_8U, ksize=3)
        edges = cv2.convertScaleAbs(edges, alpha=3.5)
        hsv = cv2.cvtColor(edges, cv2.COLOR_BGR2HSV)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1].astype(np.int16) * 2 + 80, 0, 255).astype(np.uint8)
        hsv[:, :, 2] = np.clip(hsv[:, :, 2].astype(np.int16) * 2, 0, 255).astype(np.uint8)
        rgb = cv2.cvtColor(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), cv2.COLOR_BGR2RGB)
        res = Image.fromarray(rgb, "RGB").convert("RGBA")
        res.putalpha(f.getchannel("A"))
        out.append(res)
    return out, durations


def _op_paint(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    out = []
    for f in frames:
        bgr = cv2.cvtColor(np.array(f.convert("RGB")), cv2.COLOR_RGB2BGR)
        styled = cv2.stylization(bgr, sigma_s=60, sigma_r=0.45)
        rgb = cv2.cvtColor(styled, cv2.COLOR_BGR2RGB)
        res = Image.fromarray(rgb, "RGB").convert("RGBA")
        res.putalpha(f.getchannel("A"))
        out.append(res)
    return out, durations


def _op_jpeg(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    quality = max(1, min(30, int(opts.get("quality", 4))))
    out = []
    for f in frames:
        buf = io.BytesIO()
        f.convert("RGB").save(buf, format="JPEG", quality=quality)
        buf.seek(0)
        res = Image.open(buf).convert("RGBA")
        res.putalpha(f.getchannel("A"))
        out.append(res)
    return out, durations


def _op_rainbow(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    n = len(frames) if len(frames) > 1 else 18
    src_frames = frames if len(frames) > 1 else [frames[0]] * n
    cycle = min(n, 24) if len(frames) > 1 else n
    out = []
    for idx, f in enumerate(src_frames):
        hsv = cv2.cvtColor(np.array(f.convert("RGB")), cv2.COLOR_RGB2HSV)
        shift = int(((idx % cycle) / cycle) * 180)
        hsv[:, :, 0] = (hsv[:, :, 0].astype(np.int16) + shift) % 180
        hsv[:, :, 1] = np.clip(hsv[:, :, 1].astype(np.int16) + 50, 0, 255).astype(np.uint8)
        rgb = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
        res = Image.fromarray(rgb, "RGB").convert("RGBA")
        res.putalpha(f.getchannel("A"))
        out.append(res)
    durs = durations if len(frames) > 1 else [60] * n
    return out, durs


def _op_fisheye(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    h, w = frames[0].height, frames[0].width
    y, x = np.indices((h, w), dtype=np.float32)
    nx = (x - w / 2.0) / (w / 2.0)
    ny = (y - h / 2.0) / (h / 2.0)
    r = np.sqrt(nx * nx + ny * ny)
    theta = np.arctan2(ny, nx)
    rn = np.power(r, 1.8)
    map_x = (rn * np.cos(theta) * (w / 2.0) + w / 2.0).astype(np.float32)
    map_y = (rn * np.sin(theta) * (h / 2.0) + h / 2.0).astype(np.float32)
    out = []
    for f in frames:
        arr = np.array(f if f.size == (w, h) else f.resize((w, h), Image.LANCZOS))
        warped = cv2.remap(arr, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        out.append(Image.fromarray(warped, "RGBA"))
    return out, durations


def _op_swirl(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    strength = max(-10.0, min(10.0, float(opts.get("strength", 3.0))))
    h, w = frames[0].height, frames[0].width
    radius = min(w, h) / 2.0
    y, x = np.indices((h, w), dtype=np.float32)
    dx = x - w / 2.0
    dy = y - h / 2.0
    dist = np.sqrt(dx * dx + dy * dy)
    angle = np.arctan2(dy, dx) + strength * np.maximum(0.0, 1.0 - dist / radius)
    map_x = (dist * np.cos(angle) + w / 2.0).astype(np.float32)
    map_y = (dist * np.sin(angle) + h / 2.0).astype(np.float32)
    out = []
    for f in frames:
        arr = np.array(f if f.size == (w, h) else f.resize((w, h), Image.LANCZOS))
        warped = cv2.remap(arr, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        out.append(Image.fromarray(warped, "RGBA"))
    return out, durations


def _magik_maps(w: int, h: int, amp: float):
    y, x = np.indices((h, w), dtype=np.float32)
    dx = (np.sin(y / max(8.0, h / 10.0) * math.pi) * (w * 0.045 * amp) +
          np.cos(x / max(8.0, w / 8.0) * math.pi) * (w * 0.025 * amp))
    dy = (np.cos(x / max(8.0, w / 10.0) * math.pi) * (h * 0.045 * amp) +
          np.sin(y / max(8.0, h / 8.0) * math.pi) * (h * 0.025 * amp))
    return np.clip(x + dx, 0, w - 1).astype(np.float32), np.clip(y + dy, 0, h - 1).astype(np.float32)


def _op_magik(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    animated = bool(opts.get("animated", False))
    h, w = frames[0].height, frames[0].width
    if animated:
        src = frames if len(frames) > 1 else [frames[0]] * 12
        out = []
        for i, f in enumerate(src):
            amp = 0.4 + 0.9 * abs(math.sin((i / max(1, len(src))) * math.pi * 2))
            mx, my = _magik_maps(w, h, amp)
            arr = np.array(f if f.size == (w, h) else f.resize((w, h), Image.LANCZOS))
            out.append(Image.fromarray(cv2.remap(arr, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT), "RGBA"))
        return out, (durations if len(frames) > 1 else [70] * len(out))
    mx, my = _magik_maps(w, h, 1.2)
    out = []
    for f in frames:
        arr = np.array(f if f.size == (w, h) else f.resize((w, h), Image.LANCZOS))
        out.append(Image.fromarray(cv2.remap(arr, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT), "RGBA"))
    return out, durations


def _op_zoom_blur(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    power = max(0.2, min(3.0, float(opts.get("power", 1.0))))
    steps = 10
    out = []
    for f in frames:
        arr = np.array(f, dtype=np.float32)
        h, w = arr.shape[:2]
        acc = np.zeros_like(arr)
        for i in range(steps):
            scale = 1.0 + (i / steps) * 0.18 * power
            M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), 0.0, scale)
            acc += cv2.warpAffine(arr, M, (w, h), borderMode=cv2.BORDER_REFLECT)
        res = np.clip(acc / steps, 0, 255).astype(np.uint8)
        out.append(Image.fromarray(res, "RGBA"))
    return out, durations


def _op_spread(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    strength = max(1, min(30, int(opts.get("strength", 8))))
    rng = np.random.default_rng()
    out = []
    for f in frames:
        arr = np.array(f)
        h, w = arr.shape[:2]
        y, x = np.indices((h, w))
        nx = np.clip(x + rng.integers(-strength, strength + 1, size=(h, w)), 0, w - 1)
        ny = np.clip(y + rng.integers(-strength, strength + 1, size=(h, w)), 0, h - 1)
        out.append(Image.fromarray(arr[ny, nx], "RGBA"))
    return out, durations


def _op_spin(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    n = len(frames) if len(frames) > 1 else 24
    src = frames if len(frames) > 1 else [frames[0]] * n
    cycle = min(n, 24) if len(frames) > 1 else n
    out = []
    for i, f in enumerate(src):
        angle = -((i % cycle) / cycle) * 360.0
        out.append(f.rotate(angle, resample=Image.BICUBIC))
    durs = durations if len(frames) > 1 else [50] * n
    return out, durs


def _op_globe(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    n = len(frames) if len(frames) > 1 else 24
    src = frames if len(frames) > 1 else [frames[0]] * n
    size = min(320, max(160, min(src[0].size)))
    yy, xx = np.indices((size, size), dtype=np.float32)
    nx = (xx - size / 2.0) / (size / 2.0)
    ny = (yy - size / 2.0) / (size / 2.0)
    r2 = nx * nx + ny * ny
    mask = r2 <= 1.0
    nz = np.sqrt(np.maximum(0.0, 1.0 - r2))
    lon = np.arctan2(nx, nz)
    lat = np.arcsin(np.clip(ny, -1.0, 1.0))

    cycle = min(n, 24)
    out = []
    for i, f in enumerate(src):
        f_sq = f.resize((size, size), Image.LANCZOS)
        arr = np.array(f_sq)
        u = ((lon / (2 * math.pi) + 0.5 + (i % cycle) / cycle) % 1.0) * (size - 1)
        v = (lat / math.pi + 0.5) * (size - 1)
        mapped = cv2.remap(arr, u.astype(np.float32), v.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
        mapped[~mask] = [0, 0, 0, 0]
        out.append(Image.fromarray(mapped, "RGBA"))
    durs = durations if len(frames) > 1 else [50] * len(out)
    return out, durs


def _op_zoom(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    n = len(frames) if len(frames) > 1 else 20
    src = frames if len(frames) > 1 else [frames[0]] * n
    w, h = src[0].size
    cycle = min(n, 24)
    out = []
    for i, f in enumerate(src):
        scale = 1.0 + ((i % cycle) / cycle) * 1.5
        cw, ch = max(2, int(w / scale)), max(2, int(h / scale))
        left, top = (w - cw) // 2, (h - ch) // 2
        cropped = f.crop((left, top, left + cw, top + ch)).resize((w, h), Image.BICUBIC)
        out.append(cropped)
    durs = durations if len(frames) > 1 else [50] * n
    return out, durs


def _op_wormhole(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    n = len(frames) if len(frames) > 1 else 20
    src = frames if len(frames) > 1 else [frames[0]] * n
    h, w = src[0].height, src[0].width
    y, x = np.indices((h, w), dtype=np.float32)
    dx = (x - w / 2.0) / (w / 2.0)
    dy = (y - h / 2.0) / (h / 2.0)
    r = np.sqrt(dx * dx + dy * dy) + 1e-4
    theta = np.arctan2(dy, dx)
    cycle = min(n, 20)
    out = []
    for i, f in enumerate(src):
        phase = (i % cycle) / cycle
        rn = (np.log(r) * 0.6 - phase) % 1.0
        ang = theta + phase * 2.0 * math.pi
        mx = ((rn * np.cos(ang) * 0.5 + 0.5) * (w - 1)).astype(np.float32)
        my = ((rn * np.sin(ang) * 0.5 + 0.5) * (h - 1)).astype(np.float32)
        arr = np.array(f if f.size == (w, h) else f.resize((w, h), Image.LANCZOS))
        warped = cv2.remap(arr, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
        out.append(Image.fromarray(warped, "RGBA"))
    durs = durations if len(frames) > 1 else [55] * n
    return out, durs


def _op_caption(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    text = str(opts.get("text", "")).strip()
    if not text:
        raise UserError("Give me some caption text.")
    bottom = bool(opts.get("bottom", False))
    black = bool(opts.get("black", False))

    w, h = frames[0].size
    font_size = max(18, min(64, int(w / 10)))
    font = _load_font(font_size)
    avg_char = max(8, int(font_size * 0.55))
    wrap_cols = max(10, int((w - 24) / avg_char))
    lines = textwrap.wrap(text, width=wrap_cols) or [text]
    line_h = int(font_size * 1.25)
    bar_h = len(lines) * line_h + 24

    bg_col = (0, 0, 0, 255) if black else (255, 255, 255, 255)
    fg_col = (255, 255, 255, 255) if black else (0, 0, 0, 255)

    bar = Image.new("RGBA", (w, bar_h), bg_col)
    draw = ImageDraw.Draw(bar)
    for i, ln in enumerate(lines):
        bbox = draw.textbbox((0, 0), ln, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((w - tw) // 2, 12 + i * line_h), ln, font=font, fill=fg_col)

    out = []
    for f in frames:
        canvas = Image.new("RGBA", (w, h + bar_h), bg_col)
        if bottom:
            canvas.paste(f, (0, 0))
            canvas.paste(bar, (0, h))
        else:
            canvas.paste(bar, (0, 0))
            canvas.paste(f, (0, bar_h))
        out.append(canvas)
    return out, durations


def _op_uncaption(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    amount = opts.get("amount", 0)
    w, h = frames[0].size
    if amount and int(amount) > 0:
        crop_y = min(h - 10, max(1, int(h * (int(amount) / 100.0))))
    else:
        arr = np.array(frames[0].convert("RGB"))
        crop_y = 0
        for y in range(min(h // 2, h - 10)):
            row = arr[y]
            is_white = np.mean(row > 235) > 0.92
            is_black = np.mean(row < 20) > 0.92
            if is_white or is_black:
                crop_y = y + 1
            else:
                break
        if crop_y < 10:
            crop_y = max(1, int(h * 0.18))
    return [f.crop((0, crop_y, w, h)) for f in frames], durations


def _draw_outlined_text(draw: ImageDraw.ImageDraw, pos: tuple[int, int], text: str, font, fill, outline):
    x, y = pos
    for dx in (-2, -1, 0, 1, 2):
        for dy in (-2, -1, 0, 1, 2):
            if dx or dy:
                draw.text((x + dx, y + dy), text, font=font, fill=outline)
    draw.text((x, y), text, font=font, fill=fill)


def _op_meme(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    top = str(opts.get("top", "")).strip().upper()
    bottom = str(opts.get("bottom", "")).strip().upper()
    if not top and not bottom:
        raise UserError("Provide `top` or `bottom` text for the meme.")

    w, h = frames[0].size
    font_size = max(20, min(64, int(w / 9)))
    font = _load_font(font_size)
    wrap_cols = max(10, int((w - 20) / max(8, int(font_size * 0.55))))
    line_h = int(font_size * 1.15)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    if top:
        lines = textwrap.wrap(top, width=wrap_cols)
        for i, ln in enumerate(lines):
            bbox = draw.textbbox((0, 0), ln, font=font)
            tw = bbox[2] - bbox[0]
            _draw_outlined_text(draw, ((w - tw) // 2, 10 + i * line_h), ln, font, (255, 255, 255, 255), (0, 0, 0, 255))
    if bottom:
        lines = textwrap.wrap(bottom, width=wrap_cols)
        start_y = max(10, h - len(lines) * line_h - 14)
        for i, ln in enumerate(lines):
            bbox = draw.textbbox((0, 0), ln, font=font)
            tw = bbox[2] - bbox[0]
            _draw_outlined_text(draw, ((w - tw) // 2, start_y + i * line_h), ln, font, (255, 255, 255, 255), (0, 0, 0, 255))

    return [Image.alpha_composite(f, overlay) for f in frames], durations


def _op_motivate(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    top = str(opts.get("top", "")).strip()
    bottom = str(opts.get("bottom", "")).strip()
    w, h = frames[0].size
    pad_x = max(28, int(w * 0.1))
    pad_top = max(28, int(h * 0.1))
    title_sz = max(22, int(w * 0.08))
    sub_sz = max(14, int(w * 0.04))
    title_font = _load_font(title_sz, serif=True)
    sub_font = _load_font(sub_sz, serif=False)

    extra_h = 28 + (title_sz + 14 if top else 0) + (sub_sz + 14 if bottom else 0)
    cw, ch = w + pad_x * 2, h + pad_top + extra_h

    out = []
    for f in frames:
        canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 255))
        draw = ImageDraw.Draw(canvas)
        draw.rectangle([pad_x - 4, pad_top - 4, pad_x + w + 3, pad_top + h + 3], outline=(255, 255, 255, 255), width=2)
        canvas.paste(f, (pad_x, pad_top))
        y = pad_top + h + 16
        if top:
            tb = draw.textbbox((0, 0), top, font=title_font)
            draw.text(((cw - (tb[2] - tb[0])) // 2, y), top, font=title_font, fill=(255, 255, 255, 255))
            y += title_sz + 12
        if bottom:
            sb = draw.textbbox((0, 0), bottom, font=sub_font)
            draw.text(((cw - (sb[2] - sb[0])) // 2, y), bottom, font=sub_font, fill=(210, 210, 210, 255))
        out.append(canvas)
    return out, durations


def _op_speechbubble(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    solid = bool(opts.get("solid", False))
    w, h = frames[0].size
    bubble_h = max(28, int(h * 0.22))

    mask = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(mask)
    draw.ellipse([-int(w * 0.1), -bubble_h, int(w * 1.1), bubble_h], fill=0)
    tail = [(int(w * 0.32), int(bubble_h * 0.65)), (int(w * 0.22), int(bubble_h * 1.45)), (int(w * 0.45), int(bubble_h * 0.72))]
    draw.polygon(tail, fill=0)

    out = []
    for f in frames:
        if solid:
            bg = Image.new("RGBA", (w, h), (255, 255, 255, 255))
            res = Image.composite(f, bg, mask)
        else:
            res = f.copy()
            alpha = Image.fromarray(np.minimum(np.array(f.getchannel("A")), np.array(mask)), mode="L")
            res.putalpha(alpha)
        out.append(res)
    return out, durations


def _op_ping_pong(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    if len(frames) < 2:
        raise UserError("`/ping_pong` needs an animated GIF or video.")
    rev_f = list(reversed(frames[1:-1]))
    rev_d = list(reversed(durations[1:-1])) if durations else []
    return frames + rev_f, durations + rev_d


def _op_reverse(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    if len(frames) < 2:
        raise UserError("`/reverse` needs an animated GIF or video.")
    return list(reversed(frames)), list(reversed(durations))


def _op_speed(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    if len(frames) < 2:
        raise UserError("`/speed` needs an animated GIF or video.")
    mult = max(0.25, min(5.0, float(opts.get("multiplier", 2.0))))
    return frames, [max(20, int(d / mult)) for d in durations]


def _op_ghost(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    if len(frames) < 2:
        raise UserError("`/ghost` needs an animated GIF or video.")
    depth = max(2, min(10, int(opts.get("depth", 4))))
    out = []
    for i in range(len(frames)):
        acc = np.zeros_like(np.array(frames[i], dtype=np.float32))
        wsum = 0.0
        for d in range(min(depth, i + 1)):
            weight = 1.0 / (d + 1)
            acc += np.array(frames[i - d], dtype=np.float32) * weight
            wsum += weight
        out.append(Image.fromarray(np.clip(acc / wsum, 0, 255).astype(np.uint8), "RGBA"))
    return out, durations


def _op_frameshift(frames: list[Image.Image], durations: list[int], opts: dict[str, Any]):
    if len(frames) < 3:
        raise UserError("`/frameshift` needs at least 3 frames.")
    out = []
    n = len(frames)
    for i in range(n):
        r = frames[i].getchannel("R")
        g = frames[(i + 1) % n].getchannel("G")
        b = frames[(i + 2) % n].getchannel("B")
        a = frames[i].getchannel("A")
        out.append(Image.merge("RGBA", (r, g, b, a)))
    return out, durations


_OPS = {
    "flip": _op_flip,
    "flop": _op_flop,
    "rotate": _op_rotate,
    "invert": _op_invert,
    "grayscale": _op_grayscale,
    "blur": _op_blur,
    "bloom": _op_bloom,
    "neon": _op_neon,
    "paint": _op_paint,
    "jpeg": _op_jpeg,
    "rainbow": _op_rainbow,
    "fisheye": _op_fisheye,
    "swirl": _op_swirl,
    "magik": _op_magik,
    "zoom_blur": _op_zoom_blur,
    "spread": _op_spread,
    "spin": _op_spin,
    "globe": _op_globe,
    "zoom": _op_zoom,
    "wormhole": _op_wormhole,
    "caption": _op_caption,
    "uncaption": _op_uncaption,
    "meme": _op_meme,
    "motivate": _op_motivate,
    "speechbubble": _op_speechbubble,
    "ping_pong": _op_ping_pong,
    "reverse": _op_reverse,
    "speed": _op_speed,
    "ghost": _op_ghost,
    "frameshift": _op_frameshift,
}

RANDOMIZE_POOL = [
    "bloom", "blur", "fisheye", "flip", "flop", "globe", "grayscale",
    "invert", "jpeg", "magik", "neon", "paint", "rainbow", "swirl", "zoom_blur",
]


def run_ops(
    data: bytes,
    ops: list[tuple[str, dict[str, Any]]],
    size_limit: int,
    force_gif: bool = False,
    is_video: bool = False,
) -> tuple[io.BytesIO, str]:
    if is_video:
        with temp_workspace(data, ".mp4") as (tmp, src):
            info = media_info(src)
            if not info["has_video"]:
                raise UserError("I can't find a video track in that file.")
            if info["duration"] and info["duration"] > MAX_CLIP_SECONDS + 2:
                raise UserError(f"That video is too long (keep it under {MAX_CLIP_SECONDS}s).")

            fps = min(float(OUT_FPS_CAP), info["fps"] or 24.0)
            frames = _decode_video_frames(src, fps)
            durations = [max(20, int(1000.0 / fps))] * len(frames)

            for op_name, opts in ops:
                fn = _OPS.get(op_name)
                if fn is None:
                    raise UserError(f"Unknown operation: {op_name}")
                frames, durations = fn(frames, durations, opts)

            out_fps = fps
            for op_name, opts in ops:
                if op_name == "speed":
                    out_fps = max(1.0, min(60.0, out_fps * float(opts.get("multiplier", 2.0))))

            audio_filter = _build_audio_filter(ops) if info["has_audio"] else None
            out_bytes = _encode_video_frames(
                frames,
                out_fps,
                src,
                info["has_audio"],
                audio_filter,
                tmp,
                size_limit,
            )
            return io.BytesIO(out_bytes), "video.mp4"

    frames, durations, _ = decode_media(data)
    for op_name, opts in ops:
        fn = _OPS.get(op_name)
        if fn is None:
            raise UserError(f"Unknown image operation: {op_name}")
        frames, durations = fn(frames, durations, opts)
    return encode_media(frames, durations, size_limit, force_gif=force_gif)


def run_randomize(
    data: bytes,
    count: int,
    size_limit: int,
    is_video: bool = False,
) -> tuple[io.BytesIO, str, list[str]]:
    chosen: list[str] = []
    for _ in range(max(1, min(5, count))):
        while True:
            pick = random.choice(RANDOMIZE_POOL)
            if not chosen or chosen[-1] != pick:
                chosen.append(pick)
                break
    buf, fname = run_ops(data, [(name, {}) for name in chosen], size_limit, is_video=is_video)
    return buf, fname, chosen


def extract_frames_zip(data: bytes, size_limit: int, is_video: bool = False) -> io.BytesIO:
    if is_video:
        with temp_workspace(data, ".mp4") as (_, src):
            info = media_info(src)
            if not info["has_video"]:
                raise UserError("I can't find a video track in that file.")
            fps = min(float(OUT_FPS_CAP), info["fps"] or 24.0)
            frames = _decode_video_frames(src, fps)
    else:
        frames, _, _ = decode_media(data)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i, frame in enumerate(frames):
            fbuf = io.BytesIO()
            frame.save(fbuf, format="PNG")
            zf.writestr(f"frame_{i:04d}.png", fbuf.getvalue())
            if buf.tell() > size_limit * 0.9:
                break
    if buf.tell() > size_limit:
        raise UserError("The extracted frames zip is too big to upload.")
    buf.seek(0)
    return buf
