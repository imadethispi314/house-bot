import asyncio
import logging
import os
import random
import re
from typing import Optional

import discord
from discord import app_commands

import house.effects.imagefx as imagefx
import house.effects.mediafx as mediafx
from house.config import (
    AUDIO_EXTS,
    DEFAULT_UPLOAD_LIMIT,
    IMAGE_EXTS,
    MAX_AUDIO_BYTES,
    MAX_CONCURRENT_JOBS,
    MAX_IMAGE_BYTES,
    MAX_VIDEO_BYTES,
    OBAMA_IMAGE_PATH,
    VIDEO_EXTS,
    UserError,
)
from house.core.corrupt import corrupt_video
from house.core.ffmpeg import ffmpeg_path, has_encoder

log = logging.getLogger("bot")

JOB_SLOTS = asyncio.Semaphore(MAX_CONCURRENT_JOBS)
NO_MENTIONS = discord.AllowedMentions.none()

STATUSES = [
    "VERY VERY VERY useful",
    "scrambling",
    "corrupting",
    "obama",
    "hi keblino",
    "noojed",
    "hi vyrien",
    "VERY useful bot",
    "garlic is bald",
]

QUEUE_LINES = [
    "wait lil bro⏳",
    "hi keblino ⏳",
    "wait ⏳",
]

KIND_EXTS = {
    "image": IMAGE_EXTS,
    "video": VIDEO_EXTS,
    "audio": AUDIO_EXTS,
}

KIND_LIMITS = {
    "image": MAX_IMAGE_BYTES,
    "video": MAX_VIDEO_BYTES,
    "audio": MAX_AUDIO_BYTES,
}


def choices(pairs):
    return [app_commands.Choice(name=label, value=value) for label, value in pairs]


def everywhere(func):
    """Allow a command in guilds, DMs, group chats, and user-installed contexts."""
    func = app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)(func)
    return app_commands.allowed_installs(guilds=True, users=True)(func)


def startup_report() -> list[str]:
    """Return an ASCII startup checklist safe for Windows console output."""
    lines = []
    exe = ffmpeg_path()
    if exe:
        lines.append(f"[ok] ffmpeg: {exe}")
    else:
        lines.append(
            "[!!] ffmpeg NOT found. Put ffmpeg.exe (and its DLLs) in the same folder as bot.py. "
            "Video and audio commands are switched off until then."
        )
    if exe and not has_encoder("libvpx-vp9"):
        lines.append("[!!] this ffmpeg has no libvpx-vp9, so /infinite (and /ruin forever) won't work")
    if OBAMA_IMAGE_PATH.exists():
        lines.append(f"[ok] target image: {OBAMA_IMAGE_PATH.name}")
    else:
        lines.append(f"[!!] {OBAMA_IMAGE_PATH.name} is missing, so /obamify is off")
    return lines


def upload_limit(interaction: discord.Interaction) -> int:
    raw = getattr(interaction, "filesize_limit", None) or DEFAULT_UPLOAD_LIMIT
    return int(raw * 0.95)


def _article(word: str) -> str:
    return "an" if word[0] in "aeiou" else "a"


def media_kind(attachment: discord.Attachment, kinds) -> Optional[str]:
    ctype = (attachment.content_type or "").lower()
    ext = os.path.splitext(attachment.filename.lower())[1]
    for kind in kinds:
        if ctype.startswith(kind + "/") or ext in KIND_EXTS[kind]:
            return kind
    return None


def check_media(attachment: discord.Attachment, kinds) -> tuple[Optional[str], Optional[str]]:
    kind = media_kind(attachment, kinds)
    if kind is None:
        wanted = " / ".join(f"{_article(k)} {k}" for k in kinds)
        allowed = sorted({ext.lstrip(".") for k in kinds for ext in KIND_EXTS[k]})
        return None, f"i need {wanted} file for this one\n-# works with: {', '.join(allowed)}"

    limit = KIND_LIMITS[kind]
    if attachment.size > limit:
        return None, (
            f"that {kind} is too big, keep it under {limit // 2**20}MB "
            f"(yours is {attachment.size / 2**20:.0f}MB)"
        )
    return kind, None


def pick_attachment(message: discord.Message, kinds):
    """Pick the first valid attachment matching `kinds` from a message."""
    too_big_err = None
    for att in message.attachments:
        kind, err = check_media(att, kinds)
        if kind:
            return att, kind, None
        if media_kind(att, kinds):
            too_big_err = too_big_err or err

    wanted = " or ".join(f"{_article(k)} {k}" for k in kinds)
    return None, None, too_big_err or f"that message has no file I can use (I need {wanted})"


def safe_ext(filename: str, default: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    return ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else default


async def refuse(interaction: discord.Interaction, message: str):
    await interaction.response.send_message(f"❌ {message}", ephemeral=True)


async def fail(interaction: discord.Interaction, message: str):
    """Replace a public deferred placeholder with an ephemeral error when possible."""
    text = f"❌ {message}"
    try:
        await interaction.delete_original_response()
        await interaction.followup.send(text, ephemeral=True)
    except discord.HTTPException:
        try:
            await interaction.edit_original_response(content=text)
        except discord.HTTPException:
            pass


async def download(interaction: discord.Interaction, attachment: discord.Attachment) -> Optional[bytes]:
    try:
        return await attachment.read()
    except discord.HTTPException:
        await fail(interaction, "I couldn't download that file (was the message deleted?)")
        return None


async def run_job(interaction: discord.Interaction, label: str, func, *args):
    """Run a blocking processing job in a worker thread with bounded concurrency."""
    try:
        if JOB_SLOTS.locked():
            try:
                await interaction.edit_original_response(content=random.choice(QUEUE_LINES))
            except discord.HTTPException:
                pass
        async with JOB_SLOTS:
            return await asyncio.to_thread(func, *args)
    except UserError as exc:
        await fail(interaction, str(exc))
    except Exception:
        log.exception("%s job failed", label)
        await fail(interaction, "something went wrong while working on that, sorry")
    return None


async def deliver(
    interaction: discord.Interaction,
    buf,
    filename: str,
    caption: Optional[str] = None,
):
    try:
        await interaction.edit_original_response(
            content=caption,
            attachments=[discord.File(buf, filename=filename)],
            allowed_mentions=NO_MENTIONS,
        )
    except discord.HTTPException as exc:
        log.warning("Upload failed: %s", exc)
        await fail(interaction, "Discord refused the result (probably too big)")
async def deliver_files(
    interaction: discord.Interaction,
    files: list[tuple[object, str]],
    caption: Optional[str] = None,
):
    try:
        await interaction.edit_original_response(
            content=caption,
            attachments=[discord.File(buf, filename=name) for buf, name in files],
            allowed_mentions=NO_MENTIONS,
        )
    except discord.HTTPException as exc:
        log.warning("Upload failed: %s", exc)
        await fail(interaction, "Discord refused the result (probably too big)")

async def defer_and_download(
    interaction: discord.Interaction,
    attachment: discord.Attachment,
) -> Optional[bytes]:
    await interaction.response.defer()
    return await download(interaction, attachment)


# ---------- shared handlers for slash + right-click commands ----------

async def run_corrupt_bytes(
    interaction: discord.Interaction,
    data: bytes,
    ext: str,
    intensity: int = 4,
    target: str = "both",
    style: str = "mix",
    start_at: float = 0.0,
    halfway: bool = False,
):
    result = await run_job(
        interaction,
        "corrupt",
        corrupt_video,
        data,
        ext,
        intensity,
        target,
        upload_limit(interaction),
        style,
        float(start_at),
        halfway,
    )
    if result is not None:
        buf, note = result
        caption = f"-# {note}" if note else None
        await deliver(interaction, buf, "corrupted.mp4", caption)


async def do_corrupt(
    interaction: discord.Interaction,
    att: discord.Attachment,
    intensity: int = 4,
    target: str = "both",
    style: str = "mix",
    start_at: float = 0.0,
    halfway: bool = False,
):
    data = await defer_and_download(interaction, att)
    if data is None:
        return

    ext = safe_ext(att.filename, ".mp4")
    await run_corrupt_bytes(interaction, data, ext, intensity, target, style, start_at, halfway)


async def do_pixelsort(
    interaction: discord.Interaction,
    att: discord.Attachment,
    threshold: int = 90,
    vertical: bool = False,
):
    data = await defer_and_download(interaction, att)
    if data is None:
        return

    out = await run_job(
        interaction,
        "pixelsort",
        imagefx.pixelsort,
        data,
        threshold,
        vertical,
        upload_limit(interaction),
    )
    if out is not None:
        await deliver(interaction, out[0], out[1])


async def do_deepfry(interaction: discord.Interaction, att: discord.Attachment):
    data = await defer_and_download(interaction, att)
    if data is None:
        return

    out = await run_job(interaction, "deepfry", imagefx.deepfry, data, upload_limit(interaction))
    if out is not None:
        await deliver(interaction, out[0], out[1])


async def do_slowed_reverb(
    interaction: discord.Interaction,
    att: discord.Attachment,
    kind: str,
    slow: int = 80,
    reverb: int = 50,
):
    data = await defer_and_download(interaction, att)
    if data is None:
        return

    ext = safe_ext(att.filename, ".mp4" if kind == "video" else ".mp3")
    out = await run_job(
        interaction,
        "slowed_reverb",
        mediafx.slowed_reverb,
        data,
        ext,
        slow,
        reverb,
        upload_limit(interaction),
    )
    if out is not None:
        await deliver(interaction, out[0], out[1])


async def do_caseoh(
    interaction: discord.Interaction,
    att: discord.Attachment,
    kind: str,
    strength: int = 6,
    pitch: int = 160,
):
    data = await defer_and_download(interaction, att)
    if data is None:
        return

    limit = upload_limit(interaction)
    if kind == "image":
        result = await run_job(interaction, "caseoh", imagefx.caseoh_image, data, strength, limit)
    else:
        ext = safe_ext(att.filename, ".mp4")
        out = await run_job(
            interaction,
            "caseoh",
            mediafx.caseoh_video,
            data,
            ext,
            strength,
            pitch,
            limit,
        )
        result = None if out is None else (out, "caseoh.mp4")

    if result is not None:
        await deliver(interaction, result[0], result[1])
