import io
from pathlib import Path

from house.config import DEFAULT_UPLOAD_LIMIT, MAX_AUDIO_SECONDS, MAX_CLIP_SECONDS, UserError
from house.core.ffmpeg import has_filter, media_info, run_ffmpeg, temp_workspace

EDIT_ASPECTS = {
    "4:1": 4.0,
    "1:3": 1 / 3,
    "16:9": 16 / 9,
    "9:16": 9 / 16,
    "1:1": 1.0,
    "4:3": 4 / 3,
    "3:4": 3 / 4,
    "4:5": 4 / 5,
    "21:9": 21 / 9,
}

EDIT_ASPECT_LABELS = [
    ("Keep as it is", "keep"),
    ("16:9  widescreen (YouTube, TV)", "16:9"),
    ("9:16  vertical (TikTok, Reels, Shorts)", "9:16"),
    ("1:1  square", "1:1"),
    ("4:3  old-school TV", "4:3"),
    ("3:4  portrait", "3:4"),
    ("4:5  Instagram portrait", "4:5"),
    ("21:9  ultrawide / cinema", "21:9"),
]

EDIT_FIT_LABELS = [
    ("Crop - zoom in to fill the frame (default)", "crop"),
    ("Blur - fill the empty space with a blurred copy", "blur"),
    ("Bars - black bars around the video", "bars"),
    ("Stretch - squash it to fit (looks weird)", "stretch"),
]

EDIT_RESOLUTIONS = {
    "1080p": 1080,
    "720p": 720,
    "480p": 480,
    "360p": 360,
    "240p": 240,
    "144p": 144,
}

EDIT_RESOLUTION_LABELS = [
    ("Keep as it is", "keep"),
    ("1080p  Full HD", "1080p"),
    ("720p  HD", "720p"),
    ("480p  standard", "480p"),
    ("360p  small", "360p"),
    ("240p  tiny", "240p"),
    ("144p  potato camera", "144p"),
]

EDIT_QUALITY = {
    "best": 18,
    "high": 23,
    "medium": 28,
    "low": 34,
    "potato": 42,
}

EDIT_QUALITY_LABELS = [
    ("Best - biggest file", "best"),
    ("High - looks great", "high"),
    ("Medium - fine for most things", "medium"),
    ("Low - small file, blurry", "low"),
    ("Potato - tiny file, very crunchy", "potato"),
]

EDIT_AUDIO = {
    "high": (192, 44100, 2),
    "medium": (128, 44100, 2),
    "low": (64, 22050, 2),
    "potato": (24, 8000, 1),
}

EDIT_AUDIO_LABELS = [
    ("High - crisp", "high"),
    ("Medium - normal", "medium"),
    ("Low - a bit muffled", "low"),
    ("Potato - old telephone", "potato"),
    ("Mute - remove the sound", "mute"),
]

EDIT_ROTATE = {
    "right": "transpose=1",
    "left": "transpose=2",
    "180": "hflip,vflip",
    "mirror": "hflip",
    "flip": "vflip",
}

EDIT_ROTATE_LABELS = [
    ("Don't rotate", "none"),
    ("Rotate right (90° clockwise)", "right"),
    ("Rotate left (90° counter-clockwise)", "left"),
    ("Turn upside down (180°)", "180"),
    ("Mirror left-right", "mirror"),
    ("Flip top-bottom", "flip"),
]

EDIT_LOOKS = {
    "bw": ("black & white", "hue=s=0"),
    "sepia": ("sepia", "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131"),
    "negative": ("negative", "negate"),
    "vivid": ("vivid colours", "eq=saturation=1.7:contrast=1.1"),
    "vintage": ("vintage", "curves=preset=vintage"),
    "blur": ("blurred", "boxblur=4:2"),
    "sharp": ("sharpened", "unsharp=5:5:1.5"),
}

EDIT_LOOK_LABELS = [
    ("No filter", "none"),
    ("Black & white", "bw"),
    ("Sepia (old photo)", "sepia"),
    ("Negative (inverted colours)", "negative"),
    ("Vivid (punchy colours)", "vivid"),
    ("Vintage", "vintage"),
    ("Blurry", "blur"),
    ("Sharper", "sharp"),
]

EDIT_FPS_LABELS = [
    ("60 fps - extra smooth", "60"),
    ("30 fps - normal", "30"),
    ("24 fps - cinema", "24"),
    ("15 fps - choppy", "15"),
    ("10 fps - very choppy", "10"),
]

EDIT_FORMAT_LABELS = [
    ("Video (mp4)", "mp4"),
    ("GIF (max 15 seconds)", "gif"),
    ("Just the sound (mp3)", "mp3"),
]

_FIT_SUMMARY = {
    "crop": "cropped",
    "blur": "blurred bars",
    "bars": "black bars",
    "stretch": "stretched",
}

_ROTATE_SUMMARY = {
    "right": "rotated right",
    "left": "rotated left",
    "180": "upside down",
    "mirror": "mirrored",
    "flip": "flipped",
}


def _atempo_chain(factor: float) -> str:
    """Chain ffmpeg atempo filters since each instance only accepts 0.5-2.0."""
    steps = []
    while factor > 2.0:
        steps.append(2.0)
        factor /= 2.0
    while factor < 0.5:
        steps.append(0.5)
        factor *= 2.0
    steps.append(factor)
    return ",".join(f"atempo={step:.4f}" for step in steps)


def _plan_canvas(
    in_w: int,
    in_h: int,
    aspect: str,
    fit: str,
    res_h: int | None,
    default_cap: int,
):
    """Calculate output dimensions (never upscaling) and optional crop."""
    crop = None
    if aspect == "keep":
        canvas_w, canvas_h = in_w, in_h
    else:
        target_ar = EDIT_ASPECTS[aspect]
        src_ar = in_w / in_h
        if fit == "crop":
            raw_w, raw_h = (in_h * target_ar, in_h) if target_ar < src_ar else (in_w, in_w / target_ar)
            crop = (
                min(in_w, max(2, int(raw_w) // 2 * 2)),
                min(in_h, max(2, int(raw_h) // 2 * 2)),
            )
            canvas_w, canvas_h = crop
        elif fit in ("bars", "blur"):
            canvas_w, canvas_h = (in_w, in_w / target_ar) if target_ar < src_ar else (in_h * target_ar, in_h)
        else:
            canvas_w, canvas_h = in_h * target_ar, in_h

    note = None
    if res_h and res_h > canvas_h + 1:
        note = f"I kept it at {int(canvas_h)}p because I can't make a video sharper than it already is."

    target_h = min(canvas_h, res_h or default_cap)
    scale = target_h / canvas_h
    out_w = max(2, int(round(canvas_w * scale / 2)) * 2)
    out_h = max(2, int(round(target_h / 2)) * 2)
    return out_w, out_h, crop, note


def _build_vf(opts: dict, width: int, height: int, crop, fps, factor: float, tail: str = "") -> str:
    pre = []
    if opts["rotate"] in EDIT_ROTATE:
        pre.append(EDIT_ROTATE[opts["rotate"]])
    if opts["speed"] != 1:
        pre.append(f"setpts=PTS/{opts['speed']:.4f}")
    if fps:
        pre.append(f"fps={fps}")
    if opts["look"] in EDIT_LOOKS:
        pre.append(EDIT_LOOKS[opts["look"]][1])

    fit = opts["fit"] if opts["aspect"] != "keep" else "crop"
    if opts["aspect"] != "keep" and fit == "blur":
        blur_r = max(1, min(width, height) // 25)
        graph = (
            f"split=2[a][b];"
            f"[a]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur={blur_r}:2[bg];"
            f"[b]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"
        )
        vf = ",".join([*pre, graph])
    else:
        parts = list(pre)
        if opts["aspect"] != "keep" and fit == "bars":
            parts.extend([
                f"scale={width}:{height}:force_original_aspect_ratio=decrease",
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black",
            ])
        else:
            if crop:
                parts.append(f"crop=w={crop[0]}:h={crop[1]}")
            parts.append(f"scale={width}:{height}")
        parts.append("setsar=1")
        vf = ",".join(parts)

    if factor < 1:
        vf += f",scale=w=trunc(iw*{factor}/2)*2:h=-2"
    if opts["reverse"]:
        vf += ",reverse"
    return vf + tail


def _build_audio_filters(opts: dict, summary: list[str]) -> list[str]:
    af = []
    if opts["reverse"]:
        af.append("areverse")
    if opts["speed"] != 1:
        af.append(_atempo_chain(opts["speed"]))
        summary.append(f"{opts['speed']:g}x speed")

    vol = opts["volume"] / 100
    if vol != 1:
        af.append(f"volume={vol:.2f}")
        if vol > 1:
            af.append("alimiter=limit=0.95")
        summary.append(f"volume {opts['volume']}%")

    if opts["reverse"]:
        summary.append("reversed")
    return af


def _export_mp3(
    tmp: Path,
    src: Path,
    in_args: list,
    af: list[str],
    audio_spec: tuple,
    size_limit: int,
    summary: list[str],
    notes: list[str],
):
    out_path = tmp / "out.mp3"
    akbps, asr, ach = audio_spec
    top_kbps = akbps or 128

    for kbps in [b for b in (top_kbps, 96, 64, 32) if b <= top_kbps]:
        args = [*in_args, "-i", src, "-vn"]
        if af:
            args.extend(["-af", ",".join(af)])
        args.extend(["-c:a", "libmp3lame", "-b:a", f"{kbps}k"])
        if asr:
            args.extend(["-ar", asr, "-ac", ach])
        run_ffmpeg([*args, out_path], timeout=180)

        if out_path.stat().st_size <= size_limit:
            if kbps < top_kbps:
                notes.append("I lowered the audio quality to fit Discord's upload limit.")
            return io.BytesIO(out_path.read_bytes()), "edited.mp3", ["just the sound", *summary], notes

    raise UserError("The audio is too big to upload. Try a shorter piece.")


def _export_gif(
    tmp: Path,
    src: Path,
    in_args: list,
    opts: dict,
    width: int,
    height: int,
    crop,
    fps,
    size_limit: int,
    summary: list[str],
    notes: list[str],
):
    out_path = tmp / "out.gif"
    palette_tail = (
        ",split[s0][s1];[s0]palettegen=max_colors=128[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=5"
    )
    wanted_fps = int(fps) if fps else 12

    for factor, rung_fps in ((1.0, None), (0.8, 10), (0.6, 8), (0.45, 6)):
        use_fps = wanted_fps if rung_fps is None else min(wanted_fps, rung_fps)
        vf = _build_vf(opts, width, height, crop, use_fps, factor, palette_tail)
        run_ffmpeg([*in_args, "-i", src, "-an", "-vf", vf, "-loop", "0", out_path], timeout=180)

        if out_path.stat().st_size <= size_limit:
            if factor < 1:
                notes.append("I shrank the GIF to fit Discord's upload limit.")
            return io.BytesIO(out_path.read_bytes()), "edited.gif", ["GIF", *summary], notes

    raise UserError("Even the smallest GIF is too big. Try a shorter `length`.")


def _export_mp4(
    tmp: Path,
    src: Path,
    in_args: list,
    opts: dict,
    width: int,
    height: int,
    crop,
    fps,
    af: list[str],
    audio_spec: tuple,
    has_audio: bool,
    size_limit: int,
    summary: list[str],
    notes: list[str],
):
    out_path = tmp / "out.mp4"
    quality = opts["quality"] or "high"
    if opts["quality"]:
        summary.append(f"{quality} quality")
    base_crf = EDIT_QUALITY[quality]
    akbps, asr, ach = audio_spec
    keep_audio = has_audio and opts["audio_quality"] != "mute"
    preset = "fast" if quality == "best" else "veryfast"

    for dcrf, factor in ((0, 1.0), (5, 0.8), (9, 0.62), (13, 0.45)):
        vf = _build_vf(opts, width, height, crop, fps, factor)
        args = [*in_args, "-i", src, "-vf", vf, "-map", "0:v:0"]
        if keep_audio:
            args.append("-map")
            args.append("0:a:0")
            if af:
                args.extend(["-af", ",".join(af)])
            args.extend(["-c:a", "aac", "-b:a", f"{akbps or 128}k"])
            if asr:
                args.extend(["-ar", asr, "-ac", ach])
        else:
            args.append("-an")

        args.extend([
            "-c:v", "libx264", "-preset", preset, "-crf", min(51, base_crf + dcrf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path,
        ])
        run_ffmpeg(args, timeout=240)

        if out_path.stat().st_size <= size_limit:
            if factor < 1:
                notes.append("I had to shrink it a little to fit Discord's upload limit.")
            return io.BytesIO(out_path.read_bytes()), "edited.mp4", summary, notes

    raise UserError("The result is too big to upload. Try a shorter clip or lower quality.")


def edit_video(
    data: bytes,
    ext: str,
    options: dict,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
):
    """Apply user-selected edits and export as mp4, gif, or mp3."""
    fmt = options["save_as"]
    summary = []
    notes = []

    with temp_workspace(data, ext) as (tmp, src):
        info = media_info(src)
        if fmt == "mp3":
            if not info["has_audio"]:
                raise UserError("That video has no sound to save as audio.")
            if options["audio_quality"] == "mute":
                raise UserError("You picked 'mute' and also 'just the sound', pick one of them.")
        elif not info["has_video"] or not info["width"]:
            raise UserError("I can't find a video track in that file.")

        if options["look"] in EDIT_LOOKS:
            filter_name = EDIT_LOOKS[options["look"]][1].split("=")[0]
            if not has_filter(filter_name):
                raise UserError("My ffmpeg doesn't have that filter, try another look.")

        start = options["start"]
        length = options["length"]
        cap = {"gif": 15, "mp3": MAX_AUDIO_SECONDS}.get(fmt, MAX_CLIP_SECONDS)
        reversing_video = options["reverse"] and fmt != "mp3"
        if reversing_video:
            cap = min(cap, 10)  # ffmpeg's reverse filter buffers all frames in RAM
            if length == 0 and (info["duration"] or 0) - start > 10:
                notes.append("Reverse only works on up to 10 seconds, so I used the first 10.")

        avail = None
        if info["duration"]:
            avail = info["duration"] - start
            if avail <= 0.2:
                raise UserError(
                    f"That video is only {info['duration']:.0f}s long, so it can't start at {start}s."
                )

        want = length if length > 0 else (6 if fmt == "gif" else cap)
        take = min(want, cap, avail or want)
        if length == 0 and fmt != "gif" and avail and avail > cap and not reversing_video:
            notes.append(f"Only the first {cap} seconds were used.")
        if fmt == "gif" and length == 0:
            notes.append("GIFs are 6 seconds unless you set `length` (max 15).")

        in_args = (["-ss", start] if start else []) + ["-t", f"{take:.3f}"]
        if start or length:
            summary.append(f"from {start}s" + (f" for {length}s" if length else ""))

        af = _build_audio_filters(options, summary)
        audio_spec = EDIT_AUDIO.get(options["audio_quality"] or "", (None, None, None))
        if options["audio_quality"]:
            label = "no sound" if options["audio_quality"] == "mute" else f"{options['audio_quality']} audio"
            summary.append(label)

        if fmt == "mp3":
            return _export_mp3(tmp, src, in_args, af, audio_spec, size_limit, summary, notes)

        in_w, in_h = info["width"], info["height"]
        if options["rotate"] in ("right", "left"):
            in_w, in_h = in_h, in_w

        res_h = EDIT_RESOLUTIONS.get(options["resolution"])
        default_cap = 480 if fmt == "gif" else 1080
        if fmt == "gif":
            res_h = min(res_h, 720) if res_h else None
        if options["reverse"]:
            default_cap = min(default_cap, 480)
            if res_h:
                res_h = min(res_h, 480)

        out_w, out_h, crop, size_note = _plan_canvas(
            in_w, in_h, options["aspect"], options["fit"], res_h, default_cap
        )
        if size_note:
            notes.append(size_note)

        if fmt == "gif" and out_w > 480:
            out_h = max(2, int(round(out_h * 480 / out_w / 2)) * 2)
            out_w = 480

        if options["aspect"] != "keep":
            summary.insert(0, f"{options['aspect']} ({_FIT_SUMMARY[options['fit']]})")
        if options["resolution"] != "keep":
            summary.append(options["resolution"])
        if options["rotate"] != "none":
            summary.append(_ROTATE_SUMMARY[options["rotate"]])
        if options["look"] in EDIT_LOOKS:
            summary.append(EDIT_LOOKS[options["look"]][0])

        fps = options["fps"]
        if fps:
            summary.append(f"{fps} fps")

        if fmt == "gif":
            return _export_gif(tmp, src, in_args, options, out_w, out_h, crop, fps, size_limit, summary, notes)

        return _export_mp4(
            tmp, src, in_args, options, out_w, out_h, crop, fps, af,
            audio_spec, info["has_audio"], size_limit, summary, notes,
        )
