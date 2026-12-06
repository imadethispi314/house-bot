import io
from PIL import Image

from house.config import MAX_AUDIO_SECONDS, MAX_CLIP_SECONDS, SAMPLE_RATE, UserError
from house.convert.graph import ConvertContext, TraversionGraph
from house.convert.handlers.image_pillow import _flatten_alpha
from house.core.ffmpeg import cap_resolution_filter, media_info, run_ffmpeg, shrink_filter, temp_workspace

VIDEO_FORMATS = {
    "mp4", "mov", "webm", "mkv", "avi", "m4v", "flv", "ts", "wmv", "3gp", "ogv", "mpeg", "mpg",
}

AUDIO_FORMATS = {
    "mp3", "wav", "ogg", "oga", "opus", "m4a", "aac", "flac", "wma", "aiff",
}

RAW_PCM_FORMATS: dict[str, str] = {
    "u8": "u8",
    "s8": "s8",
    "u16le": "u16le",
    "s16le": "s16le",
    "s16be": "s16be",
    "s24le": "s24le",
    "s32le": "s32le",
    "f32le": "f32le",
    "f64le": "f64le",
}

_VIDEO_CODECS = {
    "mp4": ("libx264", "aac", ["-movflags", "+faststart"]),
    "m4v": ("libx264", "aac", ["-movflags", "+faststart"]),
    "mov": ("libx264", "aac", ["-movflags", "+faststart"]),
    "mkv": ("libx264", "aac", []),
    "ts": ("libx264", "aac", []),
    "flv": ("flv", "libmp3lame", []),
    "avi": ("mpeg4", "libmp3lame", []),
    "wmv": ("wmv2", "wmav2", []),
    "webm": ("libvpx-vp9", "libopus", ["-b:v", "0", "-deadline", "realtime", "-cpu-used", "8", "-row-mt", "1"]),
    "ogv": ("libtheora", "libvorbis", []),
    "3gp": ("mpeg4", "aac", []),
    "mpeg": ("mpeg2video", "mp2", []),
    "mpg": ("mpeg2video", "mp2", []),
}

_AUDIO_CODECS = {
    "mp3": ("libmp3lame", "mp3", ["192k", "128k", "64k"]),
    "wav": ("pcm_s16le", "wav", [None]),
    "ogg": ("libvorbis", "ogg", ["160k", "96k"]),
    "oga": ("libvorbis", "ogg", ["160k", "96k"]),
    "opus": ("libopus", "opus", ["128k", "64k"]),
    "m4a": ("aac", "ipod", ["160k", "96k"]),
    "aac": ("aac", "adts", ["160k", "96k"]),
    "flac": ("flac", "flac", [None]),
    "wma": ("wmav2", "asf", ["160k", "96k"]),
    "aiff": ("pcm_s16be", "aiff", [None]),
}


def _encode_video_from_input(
    src_path,
    out_path,
    dst_fmt: str,
    size_limit: int,
    extra_in_args: list,
    vf_base: str,
    has_audio: bool,
) -> bytes:
    if dst_fmt == "gif":
        palette = (
            ",split[s0][s1];[s0]palettegen=max_colors=128[p];"
            "[s1][p]paletteuse=dither=bayer:bayer_scale=5"
        )
        for max_w, fps in ((480, 12), (360, 10), (260, 8)):
            vf = f"{vf_base},fps={fps},scale=w=min(iw\\,{max_w}):h=-2{palette}"
            run_ffmpeg([*extra_in_args, "-i", src_path, "-an", "-vf", vf, "-loop", "0", out_path], timeout=240)
            if out_path.stat().st_size <= size_limit:
                return out_path.read_bytes()
        raise UserError("The converted GIF is too big to upload.")

    if dst_fmt == "apng":
        for max_w, fps in ((480, 12), (320, 8)):
            vf = f"{vf_base},fps={fps},scale=w=min(iw\\,{max_w}):h=-2"
            run_ffmpeg(
                [*extra_in_args, "-i", src_path, "-an", "-vf", vf, "-plays", "0", "-f", "apng", out_path],
                timeout=240,
            )
            if out_path.stat().st_size <= size_limit:
                return out_path.read_bytes()
        raise UserError("The converted APNG is too big to upload.")

    if dst_fmt == "webp":
        for max_w, fps, q in ((480, 12, 75), (360, 10, 60)):
            vf = f"{vf_base},fps={fps},scale=w=min(iw\\,{max_w}):h=-2"
            run_ffmpeg(
                [*extra_in_args, "-i", src_path, "-an", "-vf", vf, "-c:v", "libwebp", "-quality", q, "-loop", "0", out_path],
                timeout=240,
            )
            if out_path.stat().st_size <= size_limit:
                return out_path.read_bytes()
        raise UserError("The converted WebP is too big to upload.")

    vcodec, acodec, extra_out = _VIDEO_CODECS[dst_fmt]
    crf_ladder = (24, 30, 36) if vcodec in ("libx264", "libvpx-vp9") else (None,)
    scale_ladder = (1.0, 0.7, 0.5)

    for scale in scale_ladder:
        for crf in crf_ladder:
            vf = vf_base
            if scale < 1:
                vf = f"{vf},{shrink_filter(scale)}"
            vf = f"{vf},scale=trunc(iw/2)*2:trunc(ih/2)*2"

            args = [*extra_in_args, "-i", src_path, "-vf", vf, "-c:v", vcodec, "-pix_fmt", "yuv420p"]
            if crf is not None:
                args.extend(["-crf", crf])
            else:
                args.extend(["-q:v", 6 if scale == 1.0 else 10])
            if vcodec == "libx264":
                args.extend(["-preset", "veryfast"])

            if has_audio:
                args.extend(["-c:a", acodec])
                if acodec in ("aac", "libmp3lame", "libopus", "libvorbis", "wmav2", "mp2"):
                    args.extend(["-b:a", "128k" if scale == 1.0 else "96k"])
                if dst_fmt == "3gp":
                    args.extend(["-ar", 44100, "-ac", 1])
            else:
                args.append("-an")

            args.extend([*extra_out, out_path])
            run_ffmpeg(args, timeout=240)
            if out_path.stat().st_size <= size_limit:
                return out_path.read_bytes()

    raise UserError("The converted video is too big to upload.")


def convert_image_to_video(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    try:
        img = Image.open(io.BytesIO(data))
        n_frames = getattr(img, "n_frames", 1)
    except (OSError, ValueError, SyntaxError):
        raise UserError("I couldn't read that image file.") from None

    with temp_workspace(data, f".{src_fmt}") as (tmp, _):
        out_path = tmp / f"out.{dst_fmt}"
        if n_frames > 1:
            frames = []
            durations = []
            for idx in range(min(n_frames, 600)):
                img.seek(idx)
                frame = _flatten_alpha(img)
                if max(frame.size) > 1080:
                    frame.thumbnail((1080, 1080), Image.LANCZOS)
                frames.append(frame)
                durations.append(img.info.get("duration", 80) or 80)

            avg_ms = sum(durations) / len(durations)
            fps = max(1.0, min(30.0, 1000.0 / avg_ms))
            target_w = max(2, frames[0].width // 2 * 2)
            target_h = max(2, frames[0].height // 2 * 2)
            raw_frames = b"".join(f.resize((target_w, target_h), Image.LANCZOS).tobytes() for f in frames)
            raw_path = tmp / "frames.rgb"
            raw_path.write_bytes(raw_frames)
            return _encode_video_from_input(
                raw_path,
                out_path,
                dst_fmt,
                ctx.size_limit,
                ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{target_w}x{target_h}", "-r", f"{fps:.2f}"],
                cap_resolution_filter(921_600),
                False,
            )

        png_path = tmp / "frame.png"
        _flatten_alpha(img).save(png_path, format="PNG")
        return _encode_video_from_input(
            png_path,
            out_path,
            dst_fmt,
            ctx.size_limit,
            ["-loop", "1", "-t", "3"],
            cap_resolution_filter(921_600),
            False,
        )


def convert_video_to_video(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    with temp_workspace(data, f".{src_fmt}") as (tmp, src):
        info = media_info(src)
        if not info["has_video"]:
            raise UserError("I can't find a video track in that file.")
        out_path = tmp / f"out.{dst_fmt}"
        dur = min(float(MAX_CLIP_SECONDS), info["duration"] or float(MAX_CLIP_SECONDS))
        return _encode_video_from_input(
            src,
            out_path,
            dst_fmt,
            ctx.size_limit,
            ["-t", f"{dur:.3f}"],
            cap_resolution_filter(921_600),
            info["has_audio"],
        )


def convert_video_to_png(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    with temp_workspace(data, f".{src_fmt}") as (tmp, src):
        out_path = tmp / "frame.png"
        run_ffmpeg(["-i", src, "-frames:v", "1", "-vf", cap_resolution_filter(1_440_000), out_path], timeout=120)
        return out_path.read_bytes()


def convert_to_audio(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    with temp_workspace(data, f".{src_fmt}") as (tmp, src):
        in_args: list = []
        if src_fmt in RAW_PCM_FORMATS:
            pcm_fmt = RAW_PCM_FORMATS[src_fmt]
            in_args = ["-f", pcm_fmt, "-ar", SAMPLE_RATE, "-ac", 1]
            has_audio = True
            dur = float(MAX_AUDIO_SECONDS)
        else:
            info = media_info(src)
            has_audio = info["has_audio"]
            dur = min(float(MAX_AUDIO_SECONDS), info["duration"] or float(MAX_AUDIO_SECONDS))

        out_path = tmp / f"out.{dst_fmt}"

        if dst_fmt in RAW_PCM_FORMATS:
            pcm_fmt = RAW_PCM_FORMATS[dst_fmt]
            codec = f"pcm_{pcm_fmt}"
            args = [*in_args, "-i", src, "-vn", "-t", f"{dur:.3f}", "-c:a", codec, "-ar", SAMPLE_RATE, "-ac", 1, "-f", pcm_fmt, out_path]
            run_ffmpeg(args, timeout=180)
            if out_path.stat().st_size <= ctx.size_limit:
                return out_path.read_bytes()
            raise UserError("The converted raw PCM audio is too big to upload.")

        codec, muxer, bitrates = _AUDIO_CODECS[dst_fmt]
        for bitrate in bitrates:
            if has_audio:
                args = [*in_args, "-i", src, "-vn", "-t", f"{dur:.3f}"]
            else:
                silence_dur = min(30.0, info["duration"] or 3.0)
                args = ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo", "-t", f"{silence_dur:.3f}"]

            sample_rate = 48000 if codec == "libopus" else SAMPLE_RATE
            args.extend(["-c:a", codec, "-ar", sample_rate, "-ac", 2])
            if bitrate:
                args.extend(["-b:a", bitrate])
            args.extend(["-f", muxer, out_path])
            run_ffmpeg(args, timeout=180)

            if out_path.stat().st_size <= ctx.size_limit:
                return out_path.read_bytes()

        raise UserError("The converted audio is too big to upload.")


def convert_audio_to_png(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    with temp_workspace(data, f".{src_fmt}") as (tmp, src):
        out_path = tmp / "wave.png"
        run_ffmpeg(
            [
                "-i", src, "-filter_complex",
                "aformat=channel_layouts=mono,showwavespic=s=1000x320:colors=#5865F2",
                "-frames:v", "1", out_path,
            ],
            timeout=120,
        )
        return out_path.read_bytes()


def convert_audio_to_video(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    with temp_workspace(data, f".{src_fmt}") as (tmp, src):
        info = media_info(src)
        if not info["has_audio"]:
            raise UserError("I can't find any audio in that file.")
        dur = min(float(MAX_CLIP_SECONDS), info["duration"] or float(MAX_CLIP_SECONDS))
        mp4_path = tmp / "wave.mp4"
        run_ffmpeg(
            [
                "-i", src, "-t", f"{dur:.3f}",
                "-filter_complex",
                "[0:a]showwaves=s=640x360:mode=cline:rate=24:colors=#5865F2,format=yuv420p[v]",
                "-map", "[v]", "-map", "0:a:0",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-c:a", "aac", "-b:a", "128k", "-shortest", mp4_path,
            ],
            timeout=180,
        )
        mp4_bytes = mp4_path.read_bytes()
        if dst_fmt == "mp4" and len(mp4_bytes) <= ctx.size_limit:
            return mp4_bytes
        return convert_video_to_video(mp4_bytes, "mp4", dst_fmt, ctx)


def register(graph: TraversionGraph) -> None:
    from house.convert.handlers.image_pillow import IMAGE_READ_FORMATS

    for src in IMAGE_READ_FORMATS:
        for dst in VIDEO_FORMATS:
            graph.add_pair(src, dst, "FFmpeg", convert_image_to_video, lossless=False)

    for src in VIDEO_FORMATS:
        for dst in VIDEO_FORMATS:
            if src != dst:
                graph.add_pair(src, dst, "FFmpeg", convert_video_to_video, lossless=False)
        for dst in ("gif", "apng", "webp"):
            graph.add_pair(src, dst, "FFmpeg", convert_video_to_video, lossless=False)
        graph.add_pair(src, "png", "FFmpeg", convert_video_to_png, lossless=False)
        for dst in AUDIO_FORMATS:
            graph.add_pair(src, dst, "FFmpeg", convert_to_audio, lossless=False)

    all_audio = AUDIO_FORMATS | set(RAW_PCM_FORMATS.keys())
    lossless_audio = {"wav", "flac", "aiff", *RAW_PCM_FORMATS.keys()}
    for src in all_audio:
        for dst in all_audio:
            if src != dst:
                lossless = src in lossless_audio and dst in lossless_audio
                graph.add_pair(src, dst, "FFmpeg", convert_to_audio, lossless=lossless)
    for src in AUDIO_FORMATS:
        graph.add_pair(src, "png", "FFmpeg", convert_audio_to_png, lossless=False)
        for dst in VIDEO_FORMATS:
            graph.add_pair(src, dst, "FFmpeg", convert_audio_to_video, lossless=False)
