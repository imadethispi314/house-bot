import io
import logging
from pathlib import Path

import numpy as np

from house.config import (
    DEFAULT_UPLOAD_LIMIT,
    MAX_CLIP_SECONDS,
    OUT_FPS_CAP,
    SAMPLE_RATE,
    FFmpegError,
    UserError,
)
from house.core.ffmpeg import (
    cap_resolution_filter,
    has_filter,
    media_info,
    run_ffmpeg,
    shrink_filter,
    temp_workspace,
)

log = logging.getLogger("bot")

FRAME_PIXELS = 409_600
ADPCM_BLOCK = 1024  # bytes per block; 1017 samples per channel (~23 ms)
SIZE_LADDER = ((26, 1.0), (31, 0.67), (35, 0.45))

CORRUPT_STYLES = ("mix", "melt", "static", "stutter")


def _video_plan(level: int, style: str) -> dict:
    plan = {
        "q": 5 if level <= 3 else 8 if level <= 6 else 12 if level <= 8 else 16,
        "gop": 90 if level <= 3 else 300 if level <= 5 else 9999,
        "bursts": 1.2 * level ** 1.9,
        "burst_len": 16 + 10 * level,
        "chops": 0.25 * level ** 1.6,
        "melts": 0.04 * level ** 2,
        "stutters": 0.03 * level ** 2,
        "drop_i": level >= 3,
    }
    if style == "melt":
        plan.update(
            bursts=plan["bursts"] * 0.25,
            chops=plan["chops"] * 0.3,
            melts=plan["melts"] * 2.2,
            stutters=0,
            drop_i=True,
            gop=9999 if level >= 2 else 300,
        )
    elif style == "static":
        plan.update(
            bursts=plan["bursts"] * 1.6,
            chops=plan["chops"] * 0.5,
            melts=0,
            stutters=0,
            drop_i=False,
        )
    elif style == "stutter":
        plan.update(
            bursts=0,
            chops=0,
            melts=0,
            stutters=plan["stutters"] * 4 + 0.3,
            drop_i=False,
            gop=1,
            q=8,
        )
    return plan


def _audio_plan(level: int, style: str) -> dict:
    plan = {
        "bursts": 1.0 * level ** 1.6,
        "burst_len": 8 + 5 * level,
        "headers": 1.4 * level,
        "dropouts": 0.3 * level,
        "stutters": 0.2 * level ** 1.4,
    }
    if style == "melt":
        plan = {k: v * 0.4 for k, v in plan.items()}
        plan["burst_len"] = 8 + 4 * level
    elif style == "static":
        plan.update(bursts=plan["bursts"] * 1.5, stutters=0)
    elif style == "stutter":
        plan.update(bursts=0, headers=0, stutters=plan["stutters"] * 3 + 0.3)
    return plan


def burst_corrupt(
    buf: np.ndarray,
    count: int,
    max_len: int,
    protect: int,
    rng: np.random.Generator,
    echo_reach: int = 65536,
) -> np.ndarray:
    """Apply short random byte-level glitches after the first `protect` bytes."""
    total_len = len(buf)
    max_len = min(max_len, (total_len - protect) // 2)
    if max_len < 1 or count < 1:
        return buf

    lengths = rng.integers(1, max_len + 1, count)
    starts = rng.integers(protect, total_len - lengths, count)
    modes = rng.integers(0, 10, count)
    total_bytes = int(lengths.sum())

    base_offsets = np.repeat(starts, lengths)
    within_burst = np.arange(total_bytes) - np.repeat(np.cumsum(lengths) - lengths, lengths)
    indices = base_offsets + within_burst
    mode_per_byte = np.repeat(modes, lengths)
    lookback = np.repeat(rng.integers(64, echo_reach, count), lengths)

    original = buf[indices]
    noise = rng.integers(0, 256, total_bytes, dtype=np.uint8)
    bit_pos = rng.integers(0, 8, total_bytes).astype(np.uint8)
    delta = rng.integers(1, 256, total_bytes, dtype=np.uint8)
    echo = buf[np.maximum(indices - lookback, 0)]
    swapped_nibbles = ((original << 4) | (original >> 4)).astype(np.uint8)

    buf[indices] = np.select(
        [
            mode_per_byte < 3,
            mode_per_byte == 3,
            mode_per_byte == 4,
            mode_per_byte < 7,
            mode_per_byte == 7,
            mode_per_byte == 8,
        ],
        [
            noise,
            np.uint8(0),
            np.uint8(255),
            echo,
            original ^ (np.uint8(1) << bit_pos),
            original + delta,
        ],
        default=swapped_nibbles,
    ).astype(np.uint8)
    return buf


def _split_mpeg4_frames(arr: np.ndarray):
    """Split an MPEG-4 Part 2 stream into (header, frames, frame_types)."""
    hits = np.flatnonzero(
        (arr[:-3] == 0) & (arr[1:-2] == 0) & (arr[2:-1] == 1) & (arr[3:] == 0xB6)
    )
    if len(hits) < 8:
        return None
    ends = np.append(hits[1:], len(arr))
    frames = [arr[start:end].tobytes() for start, end in zip(hits, ends)]
    frame_types = [int(arr[start + 4]) >> 6 for start in hits]  # 0=I, 1=P, 2=B
    return arr[: hits[0]].tobytes(), frames, frame_types


def _apply_melt(frames: list[bytes], frame_types: list[int], count: int, max_len: int, rng, min_idx: int):
    """Repeat P-frames across subsequent slots to create datamosh motion smearing."""
    num_frames = len(frames)
    p_indices = [idx for idx in range(max(1, min_idx), num_frames - 2) if frame_types[idx] == 1]
    if not p_indices:
        return
    for _ in range(count):
        src_idx = p_indices[int(rng.integers(0, len(p_indices)))]
        span = int(rng.integers(4, max_len + 1))
        for dst_idx in range(src_idx + 1, min(num_frames, src_idx + 1 + span)):
            frames[dst_idx] = frames[src_idx]


def _apply_stutter(frames: list[bytes], count: int, rng, min_idx: int):
    num_frames = len(frames)
    if num_frames < 6:
        return
    for _ in range(count):
        action = int(rng.integers(0, 3))
        pos = int(rng.integers(min(max(1, min_idx), num_frames - 2), num_frames - 1))
        if action == 0:
            hold = int(rng.integers(3, 14))
            for idx in range(pos + 1, min(num_frames, pos + 1 + hold)):
                frames[idx] = frames[pos]
        elif action == 1:
            clip_len = int(rng.integers(2, 6))
            loop_slice = frames[pos : pos + clip_len]
            if len(loop_slice) < 2:
                continue
            repeats = int(rng.integers(2, 7))
            end = min(num_frames, pos + clip_len + clip_len * repeats)
            for idx in range(pos + clip_len, end):
                frames[idx] = loop_slice[(idx - pos - clip_len) % len(loop_slice)]
        else:
            other = int(rng.integers(max(1, min_idx), num_frames))
            frames[pos], frames[other] = frames[other], frames[pos]


def _apply_packet_loss(frames: list[bytes], count: int, rng, min_idx: int):
    num_frames = len(frames)
    for _ in range(count):
        idx = int(rng.integers(min(max(1, min_idx), num_frames - 1), num_frames))
        frame = frames[idx]
        if len(frame) < 64:
            continue
        if rng.random() < 0.6:
            cut = max(8, int(len(frame) * rng.uniform(0.08, 0.9)))
            frames[idx] = frame[:cut]
        else:
            cut_start = int(rng.integers(8, len(frame) - 8))
            cut_len = int(rng.integers(8, max(9, len(frame) // 2)))
            cut_end = min(len(frame), cut_start + cut_len)
            frames[idx] = frame[:cut_start] + frame[cut_end:]


def damage_video_stream(
    arr: np.ndarray,
    fps: float,
    level: int,
    style: str,
    rng: np.random.Generator,
    start: float = 0.0,
    total: float | None = None,
) -> np.ndarray:
    plan = _video_plan(level, style)
    parsed = _split_mpeg4_frames(arr)

    if parsed:
        header, frames, frame_types = parsed
        num_frames = len(frames)
        start_frame = max(0, min(int(start * fps), num_frames - 3)) if start > 0 else 0
        min_idx = max(1, start_frame)
        active_secs = (num_frames - start_frame) / fps

        if plan["drop_i"]:
            for idx in range(min_idx, num_frames):
                if frame_types[idx] == 0:
                    frames[idx] = frames[idx - 1]
                    frame_types[idx] = frame_types[idx - 1]

        melt_count = int(active_secs * plan["melts"] + (1 if plan["melts"] >= 0.1 else 0))
        stutter_count = int(active_secs * plan["stutters"] + (1 if plan["stutters"] >= 0.1 else 0))
        chop_count = int(active_secs * plan["chops"])

        _apply_melt(frames, frame_types, melt_count, 6 + 3 * level, rng, min_idx)
        _apply_stutter(frames, stutter_count, rng, min_idx)
        _apply_packet_loss(frames, chop_count, rng, min_idx)

        buf = np.frombuffer(header + b"".join(frames), dtype=np.uint8).copy()
        keep_clean = min_idx if (start_frame > 0 or level <= 6) else 0
        protect = len(header) + sum(len(frame) for frame in frames[:keep_clean])
    else:
        frac = min(0.95, start / total) if (start and total) else 0.0
        active_secs = len(arr) / 90_000 * (1 - frac)
        buf = arr.copy()
        protect = max(2048, int(len(arr) * frac))

    burst_count = int(active_secs * plan["bursts"])
    max_bursts = max(1, int(0.3 * len(buf) / plan["burst_len"]))
    burst_count = min(burst_count, max_bursts)
    if plan["bursts"]:
        burst_count = max(burst_count, 1)

    return burst_corrupt(buf, burst_count, plan["burst_len"], protect, rng)


def _wav_data_offset(arr: np.ndarray) -> int:
    pos = bytes(arr[:1024]).find(b"data")
    return pos + 8 if pos != -1 else 1024


def damage_audio_stream(
    arr: np.ndarray,
    level: int,
    style: str,
    rng: np.random.Generator,
    start: float = 0.0,
) -> np.ndarray:
    plan = _audio_plan(level, style)
    offset = _wav_data_offset(arr)
    buf = arr.copy()
    num_blocks = (len(buf) - offset) // ADPCM_BLOCK
    start_block = min(int(start * SAMPLE_RATE / 1017), max(0, num_blocks - 8)) if start > 0 else 0
    active_secs = (num_blocks - start_block) * 1017 / SAMPLE_RATE

    if num_blocks >= 8:
        blocks = buf[offset : offset + num_blocks * ADPCM_BLOCK].reshape(num_blocks, ADPCM_BLOCK)
        for _ in range(int(active_secs * plan["stutters"])):
            pos = int(rng.integers(start_block, num_blocks - 1))
            if rng.random() < 0.5:
                repeat_len = int(rng.integers(2, 14))
                blocks[pos + 1 : pos + 1 + repeat_len] = blocks[pos]
            else:
                clip_len = int(rng.integers(2, 5))
                loop_slice = blocks[pos : pos + clip_len].copy()
                repeats = int(rng.integers(2, 6))
                end = min(num_blocks, pos + clip_len + clip_len * repeats)
                for idx in range(pos + clip_len, end):
                    blocks[idx] = loop_slice[(idx - pos - clip_len) % len(loop_slice)]

        for _ in range(int(active_secs * plan["dropouts"])):
            pos = int(rng.integers(start_block, num_blocks))
            blocks[pos : pos + int(rng.integers(1, 6))] = 0

        for _ in range(int(active_secs * plan["headers"])):
            pos = int(rng.integers(start_block, num_blocks))
            blocks[pos, :8] = rng.integers(0, 256, 8, dtype=np.uint8)

    protect = offset + start_block * ADPCM_BLOCK
    return burst_corrupt(buf, int(active_secs * plan["bursts"]), plan["burst_len"], protect, rng)


def _post_fx(level: int, rng: np.random.Generator, start: float = 0.0) -> tuple[list[str], list[str]]:
    enable = f":enable='gte(t,{start:.2f})'" if start > 0 else ""
    vf, af = [], []

    if level >= 4 and has_filter("eq"):
        contrast = rng.uniform(1.1, 1.5)
        saturation = rng.uniform(1.2, 2.2)
        vf.append(f"eq=contrast={contrast:.2f}:saturation={saturation:.2f}{enable}")
    if level >= 6 and has_filter("hue"):
        hue_expr = "hue=h='t*120'" if rng.random() < 0.5 else f"hue=h={int(rng.integers(0, 360))}"
        vf.append(hue_expr + enable)
    if level >= 7 and has_filter("chromashift"):
        def rand_shift():
            return int(rng.integers(-16, 17))

        vf.append(
            f"chromashift=cbh={rand_shift()}:cbv={rand_shift()}:"
            f"crh={rand_shift()}:crv={rand_shift()}{enable}"
        )
    if level >= 8 and has_filter("noise"):
        vf.append(f"noise=alls={int(rng.integers(10, 26))}:allf=t+u{enable}")

    if level >= 6 and has_filter("acrusher"):
        bits = int(rng.integers(4, 9))
        mix = rng.uniform(0.5, 0.9)
        af.append(f"acrusher=bits={bits}:mix={mix:.2f}{enable}")
    if level >= 9 and not start and rng.random() < 0.5 and has_filter("aresample"):
        af.append("aresample=8000,aresample=44100")

    return vf, af


def _mux_corrupted(
    src: Path,
    v_bad: Path | None,
    a_bad: Path | None,
    has_audio: bool,
    fps: float,
    seconds: float,
    out_path: Path,
    crf: int,
    factor: float,
    vf_extra=(),
    af_extra=(),
):
    args = []
    stream_idx = 0

    if v_bad:
        args.extend(["-err_detect", "ignore_err", "-framerate", f"{fps:.3f}", "-f", "m4v", "-i", v_bad])
    else:
        args.extend(["-i", src])
    video_map = f"{stream_idx}:v:0"
    stream_idx += 1

    audio_map = None
    if has_audio:
        if a_bad:
            args.extend(["-err_detect", "ignore_err", "-f", "wav", "-i", a_bad])
        else:
            args.extend(["-i", src])
        audio_map = f"{stream_idx}:a:0"

    vf = []
    if not v_bad:
        vf.extend([f"fps={fps:.3f}", cap_resolution_filter(FRAME_PIXELS)])
    vf.extend(vf_extra)
    if factor < 1:
        vf.append(shrink_filter(factor))

    args.extend(["-map", video_map])
    if audio_map:
        args.extend(["-map", audio_map])
    if vf:
        args.extend(["-vf", ",".join(vf)])
    args.extend(["-c:v", "libx264", "-preset", "superfast", "-crf", crf, "-pix_fmt", "yuv420p"])

    if audio_map:
        if a_bad:
            # Damaged ADPCM streams can spike to full scale, so limit them safely.
            args.extend(["-af", ",".join([*af_extra, "alimiter=limit=0.5:level=0", "apad"])])
        elif af_extra:
            args.extend(["-af", ",".join(af_extra)])
        args.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])

    args.extend(["-t", f"{seconds + 0.05:.3f}", "-movflags", "+faststart", out_path])
    run_ffmpeg(args, timeout=180)


def probe_corrupt_duration(data: bytes, ext: str = ".mp4", target: str = "both") -> float:
    """Validate that a file can be corrupted and return its effective clip duration in seconds."""
    want_video = target in ("both", "video")
    want_audio = target in ("both", "audio")

    with temp_workspace(data, ext) as (_, src):
        info = media_info(src)
        if not info["has_video"]:
            raise UserError("I can't find a video track in that file.")
        if want_audio and not want_video and not info["has_audio"]:
            raise UserError("That video has no audio to corrupt.")
        seconds = min(float(MAX_CLIP_SECONDS), info["duration"] or float(MAX_CLIP_SECONDS))
        if seconds <= 0.6:
            raise UserError("That video is too short to corrupt.")
        return seconds


def corrupt_video(
    data: bytes,
    ext: str = ".mp4",
    intensity: int = 3,
    target: str = "both",
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
    style: str = "mix",
    start_at: float = 0.0,
    halfway: bool = False,
):
    """Corrupt video and/or audio streams and re-mux to playable MP4."""
    want_video = target in ("both", "video")
    want_audio = target in ("both", "audio")
    rng = np.random.default_rng()

    with temp_workspace(data, ext) as (tmp, src):
        out_path = tmp / "out.mp4"
        info = media_info(src)
        has_video = info["has_video"]
        has_audio = info["has_audio"]

        if not has_video:
            raise UserError("I can't find a video track in that file.")
        if want_audio and not want_video and not has_audio:
            raise UserError("That video has no audio to corrupt.")

        fps = min(info["fps"], OUT_FPS_CAP)
        seconds = min(float(MAX_CLIP_SECONDS), info["duration"] or float(MAX_CLIP_SECONDS))
        start = seconds / 2 if halfway else float(start_at)
        if start >= seconds - 0.5:
            raise UserError(
                f"That video is only {seconds:.0f}s long, so it can't start corrupting at {start:.0f}s."
            )

        clean_video_cache = {}

        def get_clean_video(q: int, gop: int) -> np.ndarray:
            key = (q, gop)
            if key not in clean_video_cache:
                m4v_path = tmp / f"v_{q}_{gop}.m4v"
                run_ffmpeg(
                    [
                        "-i", src, "-map", "0:v:0", "-an", "-t", seconds,
                        "-vf", f"fps={fps:.3f},{cap_resolution_filter(FRAME_PIXELS)}",
                        "-c:v", "mpeg4", "-q:v", q, "-g", gop, "-bf", 0, "-f", "m4v", m4v_path,
                    ],
                    timeout=180,
                )
                clean_video_cache[key] = np.fromfile(m4v_path, dtype=np.uint8)
            return clean_video_cache[key]

        audio_arr = None
        try:
            if want_audio and has_audio:
                adpcm_path = tmp / "a.wav"
                run_ffmpeg(
                    [
                        "-i", src, "-map", "0:a:0", "-vn", "-t", seconds,
                        "-ac", 2, "-ar", SAMPLE_RATE, "-c:a", "adpcm_ima_wav",
                        "-block_size", ADPCM_BLOCK, "-f", "wav", adpcm_path,
                    ],
                    timeout=120,
                )
                audio_arr = np.fromfile(adpcm_path, dtype=np.uint8)
        except FFmpegError as exc:
            log.error("corrupt prep failed: %s", exc)
            raise UserError("I couldn't read that video.") from None

        # Step down intensity if ffmpeg fails to decode the damaged stream.
        for level in (intensity, max(1, intensity - 2), 1):
            v_bad = None
            a_bad = None
            try:
                if want_video:
                    plan = _video_plan(level, style)
                    clean_v = get_clean_video(plan["q"], plan["gop"])
                    damaged_v = damage_video_stream(clean_v, fps, level, style, rng, start, seconds)
                    v_bad = tmp / "v_bad.m4v"
                    damaged_v.tofile(v_bad)

                if audio_arr is not None:
                    damaged_a = damage_audio_stream(audio_arr, level, style, rng, start)
                    a_bad = tmp / "a_bad.wav"
                    damaged_a.tofile(a_bad)

                vf_extra, af_extra = _post_fx(level, rng, start)
                if style == "static":
                    vf_extra = vf_extra[:1]
                elif style == "stutter":
                    vf_extra = []

                for crf, factor in SIZE_LADDER:
                    _mux_corrupted(
                        src, v_bad, a_bad, has_audio, fps, seconds,
                        out_path, crf, factor, vf_extra, af_extra,
                    )
                    if out_path.stat().st_size <= size_limit:
                        actual_dur = media_info(out_path)["duration"]
                        if actual_dur and actual_dur < seconds * 0.6 and level > 1:
                            raise FFmpegError("output too short")
                        return io.BytesIO(out_path.read_bytes()), None

                raise UserError("The corrupted video is too big to upload. Try a shorter clip.")
            except FFmpegError as exc:
                log.warning("corrupt decode failed at intensity %s: %s", level, str(exc)[-200:])
                if level == 1:
                    break

        raise UserError("That one got corrupted beyond saving. Try a lower intensity.")
