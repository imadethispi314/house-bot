import io
import os
import threading
from functools import lru_cache
from typing import Union

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

from house.config import (
    DEFAULT_UPLOAD_LIMIT,
    GIF_MAX_SIDE,
    GLITCH_IMAGE_MAX_SIDE,
    GRID_MAX_SIDE,
    OBAMA_IMAGE_PATH,
    SCRAMBLE_IMAGE_MAX_SIDE,
    SPATIAL_WEIGHT,
    STAGGER,
    SWAP_ITERS,
    UserError,
)

_LUMA_WEIGHTS = np.array([0.299, 0.587, 0.114], dtype=np.float32)
_ASCII_RAMP = " .'`^\",:;Il!i><~+_-?][}{1)(|/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$"

_cascade_lock = threading.Lock()
_cascade_loaded = False
_face_cascade = None


def load_rgb(data: bytes, max_side: int) -> Image.Image:
    """Decode image bytes into an RGB Pillow image scaled within max_side."""
    try:
        img = Image.open(io.BytesIO(data))
        img.draft("RGB", (max_side * 2, max_side * 2))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P", "PA"):
            rgba = img.convert("RGBA")
            white_bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            img = Image.alpha_composite(white_bg, rgba)
        img = img.convert("RGB")
    except Image.DecompressionBombError:
        raise UserError("That image has way too many pixels.") from None
    except (OSError, ValueError, SyntaxError):
        raise UserError("I couldn't read that image file.") from None

    img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img


@lru_cache(maxsize=1)
def default_target_image() -> Image.Image:
    return load_rgb(OBAMA_IMAGE_PATH.read_bytes(), 512)


def save_within_limit(
    img: Image.Image,
    size_limit: int,
    allow_png: bool = False,
) -> tuple[io.BytesIO, str]:
    """Encode an image under size_limit, stepping down quality and dimensions if needed."""
    qualities = (None, 92, 80, 65, 50) if allow_png else (92, 80, 65, 50)
    current = img
    while True:
        for quality in qualities:
            buf = io.BytesIO()
            if quality is None:
                current.save(buf, "PNG")
                ext = "png"
            else:
                current.save(buf, "JPEG", quality=quality)
                ext = "jpg"
            if buf.tell() <= size_limit:
                buf.seek(0)
                return buf, ext

        if min(current.size) < 64:
            raise UserError("The result is too big to upload.")
        next_size = (int(current.width * 0.75), int(current.height * 0.75))
        current = current.resize(next_size, Image.LANCZOS)


# ---------- pixel morph (/obamify, /custom_obamify) ----------

def _morph_grid_size(target: Image.Image, max_side: int = GRID_MAX_SIDE) -> tuple[int, int]:
    width, height = target.size
    scale = max_side / max(width, height)
    return max(8, round(width * scale)), max(8, round(height * scale))


def assign_pixels(
    src: np.ndarray,
    dst: np.ndarray,
    width: int,
    height: int,
    iters: int = SWAP_ITERS,
    spatial_weight: float = SPATIAL_WEIGHT,
    seed=None,
) -> np.ndarray:
    """Match each source pixel to a target slot using luminance sorting plus random swaps."""
    num_pixels = width * height
    rng = np.random.default_rng(seed)
    src_f = src.astype(np.float32)
    dst_f = dst.astype(np.float32)

    perm = np.empty(num_pixels, dtype=np.intp)
    dst_order = np.argsort(dst_f @ _LUMA_WEIGHTS, kind="stable")
    src_order = np.argsort(src_f @ _LUMA_WEIGHTS, kind="stable")
    perm[dst_order] = src_order

    indices = np.arange(num_pixels)
    coords = np.stack([indices % width, indices // width], axis=1).astype(np.float32)
    coords /= max(width, height)
    spatial_penalty = spatial_weight * 3 * 255 * 255

    def pair_cost(slot_idx, source_idx):
        color_diff = src_f[source_idx] - dst_f[slot_idx]
        dist_diff = coords[source_idx] - coords[slot_idx]
        return (color_diff * color_diff).sum(axis=1) + spatial_penalty * (dist_diff * dist_diff).sum(axis=1)

    max_span = max(width, height)
    for step in range(iters):
        radius = max(1, int(max_span * (1 - step / iters) ** 2))
        first = rng.permutation(num_pixels)
        cand_x = np.clip(first % width + rng.integers(-radius, radius + 1, num_pixels), 0, width - 1)
        cand_y = np.clip(first // width + rng.integers(-radius, radius + 1, num_pixels), 0, height - 1)
        second = cand_y * width + cand_x

        # Filter to disjoint pairs so all accepted swaps can be applied simultaneously.
        owner = np.full(num_pixels, -1, dtype=np.intp)
        owner[first] = indices
        owner[second] = indices
        valid = (owner[first] == indices) & (owner[second] == indices) & (first != second)
        first = first[valid]
        second = second[valid]

        src_first = perm[first]
        src_second = perm[second]
        before = pair_cost(first, src_first) + pair_cost(second, src_second)
        after = pair_cost(first, src_second) + pair_cost(second, src_first)
        improves = (after - before) < 0

        perm[first[improves]] = src_second[improves]
        perm[second[improves]] = src_first[improves]

    return perm


def _fill_morph_holes(canvas: np.ndarray, mask: np.ndarray, scale: int) -> np.ndarray:
    """Inpaint empty gaps mid-flight using progressively wider box blurs."""
    work = canvas.astype(np.float32)
    filled = mask.astype(np.float32)
    for radius in (2, 6, 16, 48):
        kernel = (2 * radius * scale + 1, 2 * radius * scale + 1)
        weighted = cv2.blur(work * filled[..., None], kernel)
        coverage = cv2.blur(filled, kernel)
        todo = (filled == 0) & (coverage > 1e-3)
        if todo.any():
            work[todo] = weighted[todo] / coverage[todo][:, None]
            filled[todo] = 1.0
        if filled.all():
            break
    return np.where((mask == 0)[..., None], work, canvas).astype(np.uint8)


def render_morph_frames(
    colors: np.ndarray,
    start: np.ndarray,
    end: np.ndarray,
    width: int,
    height: int,
    scale: int,
    num_frames: int,
) -> list[np.ndarray]:
    out_w = width * scale
    out_h = height * scale
    travel = np.hypot(*(end - start).T) / np.hypot(width, height)
    delays = np.clip(travel, 0, 1) * STAGGER

    frames = []
    for frame_idx in range(num_frames + 1):
        t = frame_idx / num_frames
        local_t = np.clip((t - delays) / (1 - STAGGER), 0, 1)
        eased = (local_t * local_t * (3.0 - 2.0 * local_t))[:, None]
        points = start + (end - start) * eased
        px = np.rint(points[:, 0] * scale).astype(np.intp)
        py = np.rint(points[:, 1] * scale).astype(np.intp)

        canvas = np.zeros((out_h, out_w, 3), dtype=np.uint8)
        mask = np.zeros((out_h, out_w), dtype=np.uint8)
        for dy in range(scale):
            yy = np.clip(py + dy, 0, out_h - 1)
            for dx in range(scale):
                xx = np.clip(px + dx, 0, out_w - 1)
                canvas[yy, xx] = colors
                mask[yy, xx] = 1

        if not mask.all():
            canvas = _fill_morph_holes(canvas, mask, scale)
        frames.append(canvas)

    return frames


def encode_gif(frames: list[np.ndarray], frame_ms: int = 40, hold_ms: int = 1500) -> bytes:
    # Quantize all frames against a single shared palette to keep size down and avoid flicker.
    palette = Image.fromarray(frames[0]).quantize(
        colors=256,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
    quantized = [
        Image.fromarray(frame).quantize(palette=palette, dither=Image.Dither.NONE)
        for frame in frames
    ]
    durations = [frame_ms] * (len(quantized) - 1) + [hold_ms]
    buf = io.BytesIO()
    quantized[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=quantized[1:],
        duration=durations,
        loop=0,
    )
    return buf.getvalue()


def pixel_morph(
    src_bytes: bytes,
    dst: Union[bytes, Image.Image],
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> io.BytesIO:
    """Rearrange source pixels into the target image and return an animated GIF."""
    target = dst if isinstance(dst, Image.Image) else load_rgb(dst, 512)
    source = load_rgb(src_bytes, 512)

    grid_w, grid_h = _morph_grid_size(target)
    src_colors = np.asarray(ImageOps.fit(source, (grid_w, grid_h), Image.LANCZOS)).reshape(-1, 3)
    dst_colors = np.asarray(target.resize((grid_w, grid_h), Image.LANCZOS)).reshape(-1, 3)

    perm = assign_pixels(src_colors, dst_colors, grid_w, grid_h)
    indices = np.arange(grid_w * grid_h)
    grid_coords = np.stack([indices % grid_w, indices // grid_w], axis=1).astype(np.float32)

    colors = src_colors[perm]
    start = grid_coords[perm]
    end = grid_coords

    base_scale = max(1, GIF_MAX_SIDE // max(grid_w, grid_h))
    attempts = (
        (base_scale, 30),
        (base_scale, 20),
        (max(1, base_scale - 1), 16),
        (1, 12),
    )
    for scale, num_frames in attempts:
        frames = render_morph_frames(colors, start, end, grid_w, grid_h, scale, num_frames)
        gif_bytes = encode_gif(frames)
        if len(gif_bytes) <= size_limit:
            return io.BytesIO(gif_bytes)

    raise UserError("The GIF came out too big to upload. Try a different image.")


# ---------- image effects ----------

def scramble_image(data: bytes, size_limit: int = DEFAULT_UPLOAD_LIMIT) -> io.BytesIO:
    img = load_rgb(data, SCRAMBLE_IMAGE_MAX_SIDE)
    rng = np.random.default_rng()

    while True:
        arr = np.asarray(img)
        height, width, channels = arr.shape
        flat = arr.reshape(-1, channels)
        shuffled = flat[rng.permutation(flat.shape[0])].reshape(height, width, channels)

        buf = io.BytesIO()
        # Random noise is incompressible, so use fast compression.
        Image.fromarray(shuffled).save(buf, format="PNG", compress_level=1)
        if buf.tell() <= size_limit or min(img.size) < 64:
            buf.seek(0)
            return buf
        img = img.resize((int(width * 0.75), int(height * 0.75)), Image.LANCZOS)


def glitch_image(
    data: bytes,
    intensity: int = 5,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> io.BytesIO:
    """Shift scanline bands, offset color channels, copy random blocks, and crush with JPEG."""
    img = load_rgb(data, GLITCH_IMAGE_MAX_SIDE)
    if min(img.size) < 16:
        raise UserError("That image is too tiny to glitch.")

    arr = np.asarray(img).copy()
    height, width, _ = arr.shape
    rng = np.random.default_rng()
    strength = intensity / 10.0

    for _ in range(int(4 + 30 * strength)):
        row = int(rng.integers(0, height))
        band = int(rng.integers(2, max(3, height // 12)))
        reach = max(1, int(width / 6 * (0.3 + strength)))
        shift = int(rng.integers(-reach, reach + 1))
        arr[row : row + band] = np.roll(arr[row : row + band], shift, axis=1)

    channel_shift = max(1, int(width * (0.004 + 0.03 * strength)))
    arr[..., 0] = np.roll(arr[..., 0], channel_shift, axis=1)
    arr[..., 2] = np.roll(arr[..., 2], -channel_shift, axis=1)
    arr[..., 1] = np.roll(arr[..., 1], channel_shift // 2, axis=0)

    for _ in range(int(2 + 10 * strength)):
        block_w = int(rng.integers(max(1, width // 20), max(2, width // 5)))
        block_h = int(rng.integers(max(1, height // 30), max(2, height // 8)))
        src_x = int(rng.integers(0, width - block_w))
        src_y = int(rng.integers(0, height - block_h))
        dst_x = int(rng.integers(0, width - block_w))
        dst_y = int(rng.integers(0, height - block_h))
        arr[dst_y : dst_y + block_h, dst_x : dst_x + block_w] = (
            arr[src_y : src_y + block_h, src_x : src_x + block_w].copy()
        )

    out = Image.fromarray(arr)
    quality = max(4, int(60 - 5.5 * intensity))
    while True:
        buf = io.BytesIO()
        out.save(buf, format="JPEG", quality=quality)
        if buf.tell() <= size_limit or min(out.size) < 64:
            buf.seek(0)
            return buf
        out = out.resize((int(out.width * 0.75), int(out.height * 0.75)), Image.LANCZOS)


def pixelsort(
    data: bytes,
    threshold: int = 90,
    vertical: bool = False,
    limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str]:
    """Sort contiguous spans of pixels brighter than threshold along rows or columns."""
    arr = np.asarray(load_rgb(data, 1024))
    if vertical:
        arr = arr.transpose(1, 0, 2)

    luma = arr.astype(np.float32) @ _LUMA_WEIGHTS
    out = arr.copy()

    for row_idx in range(arr.shape[0]):
        bright = luma[row_idx] > threshold
        if not bright.any():
            continue
        edges = np.diff(np.concatenate(([0], bright.astype(np.int8), [0])))
        starts = np.flatnonzero(edges == 1)
        ends = np.flatnonzero(edges == -1)
        for start, end in zip(starts, ends):
            if end - start > 1:
                order = np.argsort(luma[row_idx, start:end], kind="stable")
                out[row_idx, start:end] = arr[row_idx, start:end][order]

    if vertical:
        out = out.transpose(1, 0, 2)

    buf, ext = save_within_limit(Image.fromarray(np.ascontiguousarray(out)), limit, allow_png=True)
    return buf, f"pixelsorted.{ext}"


def deepfry(data: bytes, limit: int = DEFAULT_UPLOAD_LIMIT) -> tuple[io.BytesIO, str]:
    """Boost contrast/saturation/sharpness, add noise, posterize, and recompress repeatedly."""
    img = load_rgb(data, 1024)
    img = ImageEnhance.Contrast(img).enhance(2.2)
    img = ImageEnhance.Color(img).enhance(3.0)
    img = ImageEnhance.Sharpness(img).enhance(4.0)

    rng = np.random.default_rng()
    arr = np.asarray(img).astype(np.float32)
    arr += rng.normal(0, 16, (img.height, img.width, 3))
    arr[..., 0] *= 1.12
    arr[..., 1] *= 1.04

    img = ImageOps.posterize(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)), 4)

    for _ in range(4):
        buf = io.BytesIO()
        shrunk = img.resize(
            (max(8, int(img.width * 0.6)), max(8, int(img.height * 0.6))),
            Image.BILINEAR,
        )
        shrunk.save(buf, "JPEG", quality=6)
        buf.seek(0)
        img = Image.open(buf).convert("RGB").resize(img.size, Image.BILINEAR)

    buf, ext = save_within_limit(img, limit)
    return buf, f"deepfried.{ext}"


def pixelate(
    data: bytes,
    block: int = 12,
    limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str]:
    img = load_rgb(data, 1600)
    small_w = max(1, img.width // block)
    small_h = max(1, img.height // block)
    small = img.resize((small_w, small_h), Image.BOX)
    chunky = small.resize((small_w * block, small_h * block), Image.NEAREST)
    buf, ext = save_within_limit(chunky, limit, allow_png=True)
    return buf, f"pixelated.{ext}"


def ascii_art(
    data: bytes,
    width: int = 100,
    color: bool = False,
    as_text: bool = False,
    limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str]:
    """Convert an image to ASCII art as either a .txt file or a rendered image."""
    img = load_rgb(data, 1200)
    # Terminal characters are roughly twice as tall as they are wide.
    rows = max(1, int(img.height / img.width * width * 0.5))
    small = img.resize((width, rows), Image.LANCZOS)

    gray = ImageOps.autocontrast(small.convert("L"), cutoff=1)
    ramp_idx = (np.asarray(gray) / 255.0 * (len(_ASCII_RAMP) - 1)).astype(int)
    lines = ["".join(_ASCII_RAMP[idx] for idx in row) for row in ramp_idx]

    if as_text:
        return io.BytesIO("\n".join(lines).encode("utf-8")), "ascii.txt"

    try:
        font = ImageFont.load_default(size=14)
    except TypeError:
        font = ImageFont.load_default()

    char_w = max(1, round(font.getlength("M")))
    char_h = font.getbbox("M")[3] + 3
    canvas = Image.new("RGB", (width * char_w, rows * char_h), "black")
    draw = ImageDraw.Draw(canvas)
    pixels = np.asarray(small)

    for row_idx, line in enumerate(lines):
        y = row_idx * char_h
        if color:
            for col_idx, ch in enumerate(line):
                if ch != " ":
                    rgb = tuple(int(v) for v in pixels[row_idx, col_idx])
                    draw.text((col_idx * char_w, y), ch, font=font, fill=rgb)
        else:
            draw.text((0, y), line, font=font, fill="white")

    buf, ext = save_within_limit(canvas, limit, allow_png=True)
    return buf, f"ascii.{ext}"


# ---------- caseoh face bulge ----------

def _get_face_cascade():
    global _cascade_loaded, _face_cascade
    if not _cascade_loaded:
        path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        if os.path.exists(path):
            classifier = cv2.CascadeClassifier(path)
            if not classifier.empty():
                _face_cascade = classifier
        _cascade_loaded = True
    return _face_cascade


def _find_skin_face(bgr: np.ndarray) -> np.ndarray | None:
    """Fallback detector using the largest skin-toned region when Haar cascades are missing."""
    height, width = bgr.shape[:2]
    scale = min(1.0, 160.0 / max(height, width))
    small = cv2.resize(bgr, None, fx=scale, fy=scale) if scale < 1 else bgr

    ycrcb = cv2.cvtColor(small, cv2.COLOR_BGR2YCrCb)
    mask = cv2.inRange(ycrcb, (40, 135, 85), (255, 175, 128))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None

    largest = max(contours, key=cv2.contourArea)
    x, y, box_w, box_h = cv2.boundingRect(largest)
    if box_w * box_h < 0.01 * small.shape[0] * small.shape[1]:
        return None

    # Ignore elongated neck/chest regions below the face.
    box_h = min(box_h, box_w * 1.15)
    cx = (x + box_w / 2) / scale
    cy = (y + box_h / 2) / scale
    size = max(box_w, box_h) / scale
    return np.array([cx, cy, size], dtype=np.float32)


class FaceTracker:
    """Detect and exponentially smooth the main face position across frames."""

    def __init__(self):
        self.smoothed_face: np.ndarray | None = None
        self.frame_index = 0

    def update(self, bgr: np.ndarray) -> np.ndarray:
        if self.frame_index % 3 == 0:
            detected = self._detect_face(bgr)
            if detected is not None:
                if self.smoothed_face is None:
                    self.smoothed_face = detected
                else:
                    self.smoothed_face = self.smoothed_face * 0.6 + detected * 0.4

        self.frame_index += 1
        if self.smoothed_face is None:
            height, width = bgr.shape[:2]
            return np.array([width / 2, height * 0.5, min(width, height) * 0.5], dtype=np.float32)
        return self.smoothed_face

    @staticmethod
    def _detect_face(bgr: np.ndarray) -> np.ndarray | None:
        with _cascade_lock:
            cascade = _get_face_cascade()
            if cascade is not None:
                gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                min_face = max(24, gray.shape[1] // 12)
                faces = cascade.detectMultiScale(gray, 1.2, 5, minSize=(min_face, min_face))
                if len(faces):
                    x, y, w, h = max(faces, key=lambda rect: rect[2] * rect[3])
                    return np.array([x + w / 2, y + h / 2, max(w, h)], dtype=np.float32)
                return None

        return _find_skin_face(bgr)


def _bulge_ellipse(
    bgr: np.ndarray,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    strength: float,
) -> np.ndarray:
    height, width = bgr.shape[:2]
    x0 = int(max(0, cx - rx))
    x1 = int(min(width, cx + rx))
    y0 = int(max(0, cy - ry))
    y1 = int(min(height, cy + ry))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return bgr

    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    dx = (xx - cx) / rx
    dy = (yy - cy) / ry
    dist_sq = dx * dx + dy * dy
    dist = np.maximum(np.sqrt(dist_sq), 1e-6)
    warp = np.where(dist_sq < 1.0, np.power(dist, strength), 1.0)

    map_x = (cx + dx * warp * rx).astype(np.float32)
    map_y = (cy + dy * warp * ry).astype(np.float32)

    out = bgr.copy()
    out[y0:y1, x0:x1] = cv2.remap(
        bgr,
        map_x,
        map_y,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return out


def face_bulge(bgr: np.ndarray, strength: int, tracker: FaceTracker) -> np.ndarray:
    """Puff both cheeks outward while leaving the center of the face relatively small."""
    cx, cy, size = tracker.update(bgr)
    bulge_power = 0.15 + strength * 0.07
    radius = size * 0.55
    for side in (-1, 1):
        bgr = _bulge_ellipse(
            bgr,
            cx + side * size * 0.2,
            cy + size * 0.1,
            radius,
            radius * 0.85,
            bulge_power,
        )
    return bgr


def caseoh_image(
    data: bytes,
    strength: int = 6,
    limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str]:
    rgb = np.asarray(load_rgb(data, 1280))
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    warped_rgb = face_bulge(bgr, strength, FaceTracker())[:, :, ::-1]
    buf, ext = save_within_limit(Image.fromarray(np.ascontiguousarray(warped_rgb)), limit)
    return buf, f"caseoh.{ext}"


def ruin_image(data: bytes, limit: int = DEFAULT_UPLOAD_LIMIT) -> tuple[io.BytesIO, str]:
    """Apply every image destruction effect in sequence."""
    data = caseoh_image(data, 8, limit)[0].getvalue()
    data = pixelate(data, 6, limit)[0].getvalue()
    data = deepfry(data, limit)[0].getvalue()
    data = pixelsort(data, 60, False, limit)[0].getvalue()
    result = glitch_image(data, 10, limit)
    return result, "ruined.jpg"
