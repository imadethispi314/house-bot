from typing import Optional

import discord
from discord import app_commands

import house.effects.imagefx as imagefx
import house.effects.mediafx as mediafx
import house.effects.video_edit as video_edit
from house.core.corrupt_ui import open_corrupt_picker
from house.discord_helpers import (
    check_media,
    choices,
    defer_and_download,
    deliver,
    do_caseoh,
    do_corrupt,
    do_slowed_reverb,
    everywhere,
    refuse,
    run_job,
    safe_ext,
    upload_limit,
)


def register(tree: app_commands.CommandTree):
    @tree.command(
        name="scramble_video",
        description="Cuts a video into random pieces and shuffles them",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 20.0)
    @app_commands.describe(video="The video to scramble (shorter clips work best)")
    async def scramble_video(interaction: discord.Interaction, video: discord.Attachment):
        _, err = check_media(video, ("video",))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, video)
        if data is None:
            return

        ext = safe_ext(video.filename, ".mp4")
        result = await run_job(
            interaction,
            "scramble_video",
            mediafx.scramble_video,
            data,
            ext,
            upload_limit(interaction),
        )
        if result is not None:
            buf, note = result
            await deliver(interaction, buf, "scrambled.mp4", f"-# {note}" if note else None)

    @tree.command(
        name="scramble_audio",
        description="Chops an audio file into pieces and shuffles them",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 15.0)
    @app_commands.describe(audio="An audio file (mp3, wav, ogg, m4a, flac). Voice messages work too")
    async def scramble_audio(interaction: discord.Interaction, audio: discord.Attachment):
        _, err = check_media(audio, ("audio",))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, audio)
        if data is None:
            return

        ext = safe_ext(audio.filename, ".mp3")
        out = await run_job(
            interaction,
            "scramble_audio",
            mediafx.scramble_audio,
            data,
            ext,
            upload_limit(interaction),
        )
        if out is not None:
            await deliver(interaction, out, "scrambled.mp3")

    @tree.command(name="corrupt", description="Ruins videos")
    @everywhere
    @app_commands.checks.cooldown(1, 20.0)
    @app_commands.describe(
        video="The video to corrupt",
        intensity="1 = small glitches, 5 = heavy damage, 10 = obliterated",
        target="What to damage (default: picture and sound)",
        style="The kind of damage (default: mix)",
        start_at="Keep the video clean until this many seconds in, then start corrupting (0 = from the start)",
        halfway="First half stays clean and only the second half gets corrupted (overrides start_at)",
        pick_time="Open an interactive timeline scrubber to pick when corruption starts",
    )
    @app_commands.choices(
        target=choices([
            ("Picture and sound", "both"),
            ("Picture only", "video"),
            ("Sound only", "audio"),
        ]),
        style=choices([
            ("Mix - everything at once", "mix"),
            ("Melt - the picture smears and drips", "melt"),
            ("Static - blocky broken pixels", "static"),
            ("Stutter - freezes, loops and time jumps", "stutter"),
        ]),
    )
    async def corrupt(
        interaction: discord.Interaction,
        video: discord.Attachment,
        intensity: app_commands.Range[int, 1, 10] = 4,
        target: str = "both",
        style: str = "mix",
        start_at: app_commands.Range[float, 0, 60] = 0,
        halfway: bool = False,
        pick_time: bool = False,
    ):
        _, err = check_media(video, ("video",))
        if err:
            return await refuse(interaction, err)
        if pick_time:
            await open_corrupt_picker(interaction, video, intensity, target, style, start_at, halfway)
        else:
            await do_corrupt(interaction, video, intensity, target, style, start_at, halfway)

    @tree.command(
        name="edit_video",
        description="Change a video's shape, size, quality, speed or sound (actually useful?!?!?!)",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 20.0)
    @app_commands.describe(
        video="The video to edit",
        aspect="Change the shape, e.g. 9:16 for TikTok. Leave empty to keep it",
        resolution="Make it smaller (I can't make it sharper than the original)",
        quality="Picture quality. Lower quality = smaller file",
        audio_quality="Sound quality, or mute it",
        speed="1 = normal, 2 = double speed, 0.5 = half speed",
        volume="100 = normal, 0 = silent, 200 = twice as loud",
        fit="How to fill the new shape. Only matters if you changed the shape",
        rotate="Rotate or mirror it",
        look="Add a colour filter",
        fps="Frames per second (higher = smoother)",
        reverse="Play it backwards (works on the first 10 seconds)",
        start="Skip ahead: start this many seconds in",
        length="Only keep this many seconds (0 = keep everything)",
        save_as="Save as a video, a GIF, or just the sound",
    )
    @app_commands.choices(
        aspect=choices(video_edit.EDIT_ASPECT_LABELS),
        resolution=choices(video_edit.EDIT_RESOLUTION_LABELS),
        quality=choices(video_edit.EDIT_QUALITY_LABELS),
        audio_quality=choices(video_edit.EDIT_AUDIO_LABELS),
        fit=choices(video_edit.EDIT_FIT_LABELS),
        rotate=choices(video_edit.EDIT_ROTATE_LABELS),
        look=choices(video_edit.EDIT_LOOK_LABELS),
        fps=choices(video_edit.EDIT_FPS_LABELS),
        save_as=choices(video_edit.EDIT_FORMAT_LABELS),
    )
    async def edit_video(
        interaction: discord.Interaction,
        video: discord.Attachment,
        aspect: str = "keep",
        resolution: str = "keep",
        quality: Optional[str] = None,
        audio_quality: Optional[str] = None,
        speed: app_commands.Range[float, 0.25, 4.0] = 1.0,
        volume: app_commands.Range[int, 0, 400] = 100,
        fit: str = "crop",
        rotate: str = "none",
        look: str = "none",
        fps: Optional[str] = None,
        reverse: bool = False,
        start: app_commands.Range[int, 0, 3600] = 0,
        length: app_commands.Range[int, 0, 60] = 0,
        save_as: str = "mp4",
    ):
        _, err = check_media(video, ("video",))
        if err:
            return await refuse(interaction, err)

        options = dict(
            aspect=aspect,
            fit=fit,
            resolution=resolution,
            quality=quality,
            audio_quality=audio_quality,
            volume=volume,
            speed=float(speed),
            rotate=rotate,
            look=look,
            fps=fps,
            reverse=reverse,
            start=start,
            length=length,
            save_as=save_as,
        )
        nothing_picked = (
            aspect == "keep"
            and resolution == "keep"
            and quality is None
            and audio_quality is None
            and volume == 100
            and speed == 1.0
            and rotate == "none"
            and look == "none"
            and fps is None
            and not reverse
            and start == 0
            and length == 0
            and save_as == "mp4"
        )
        if nothing_picked:
            return await refuse(
                interaction,
                "you didn't pick anything to change! Try `aspect` (9:16 for TikTok), `quality`, "
                "`speed`, or `save_as` GIF. Everything you leave empty stays as it is.",
            )

        data = await defer_and_download(interaction, video)
        if data is None:
            return

        ext = safe_ext(video.filename, ".mp4")
        result = await run_job(
            interaction,
            "edit_video",
            video_edit.edit_video,
            data,
            ext,
            options,
            upload_limit(interaction),
        )
        if result is not None:
            buf, filename, summary, notes = result
            lines = []
            if summary:
                lines.append(", ".join(summary))
            lines.extend(f"-# {note}" for note in notes)
            caption = "\n".join(lines)[:1900] if lines else None
            await deliver(interaction, buf, filename, caption)

    @tree.command(
        name="pixelate",
        description="Turns an image or video into big chunky pixels",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 15.0)
    @app_commands.describe(
        file="An image or a video",
        block="How big the pixels are, 2 to 64 (default 12)",
    )
    async def pixelate(
        interaction: discord.Interaction,
        file: discord.Attachment,
        block: app_commands.Range[int, 2, 64] = 12,
    ):
        kind, err = check_media(file, ("image", "video"))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, file)
        if data is None:
            return

        limit = upload_limit(interaction)
        if kind == "image":
            out = await run_job(interaction, "pixelate", imagefx.pixelate, data, block, limit)
        else:
            ext = safe_ext(file.filename, ".mp4")
            buf = await run_job(
                interaction,
                "pixelate",
                mediafx.pixelate_video,
                data,
                ext,
                block,
                limit,
            )
            out = None if buf is None else (buf, "pixelated.mp4")

        if out is not None:
            await deliver(interaction, out[0], out[1])

    @tree.command(
        name="caseoh",
        description="Puffs the face up wide and pitches the voice up. dont stay away",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 20.0)
    @app_commands.describe(
        file="An image or a video with a face in it",
        strength="How puffed up the face gets, 1 to 10 (default 6)",
        pitch="Voice pitch in percent, 100 is normal and 200 is double (default 160). Speed stays the same",
    )
    async def caseoh(
        interaction: discord.Interaction,
        file: discord.Attachment,
        strength: app_commands.Range[int, 1, 10] = 6,
        pitch: app_commands.Range[int, 50, 200] = 160,
    ):
        kind, err = check_media(file, ("image", "video"))
        if err:
            return await refuse(interaction, err)
        await do_caseoh(interaction, file, kind, strength, pitch)

    @tree.command(name="ruin", description="Does everything bad to a file at once")
    @everywhere
    @app_commands.checks.cooldown(1, 30.0)
    @app_commands.describe(
        file="An image or a video",
        forever="Also make the video infinitely long like /infinite (videos only)",
    )
    async def ruin(
        interaction: discord.Interaction,
        file: discord.Attachment,
        forever: bool = False,
    ):
        kind, err = check_media(file, ("image", "video"))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, file)
        if data is None:
            return

        limit = upload_limit(interaction)
        if kind == "image":
            out = await run_job(interaction, "ruin", imagefx.ruin_image, data, limit)
        else:
            ext = safe_ext(file.filename, ".mp4")
            out = await run_job(
                interaction,
                "ruin",
                mediafx.ruin_video,
                data,
                ext,
                limit,
                forever,
            )

        if out is not None:
            await deliver(interaction, out[0], out[1])

    @tree.command(
        name="infinite",
        description="Makes a video file say its infinitely long (funky webm trick)",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 20.0)
    @app_commands.describe(
        video="The video you want to make infinite",
        how="How the file lies about its length (default: forever)",
    )
    @app_commands.choices(
        how=choices([
            ("Forever - length is infinity", "forever"),
            ("Ridiculous - about 100 years", "huge"),
            ("Unknown - live stream style, no length at all", "unknown"),
        ])
    )
    async def infinite(
        interaction: discord.Interaction,
        video: discord.Attachment,
        how: str = "forever",
    ):
        _, err = check_media(video, ("video",))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, video)
        if data is None:
            return

        ext = safe_ext(video.filename, ".mp4")
        out = await run_job(
            interaction,
            "infinite",
            mediafx.infinite_video,
            data,
            ext,
            how,
            upload_limit(interaction),
        )
        if out is not None:
            await deliver(
                interaction,
                out,
                "infinite.webm",
                "-# what you see depends on the player: infinity, 0:00 or live",
            )

    @tree.command(
        name="slowed_reverb",
        description="Slows a song or video down and adds reverb",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 15.0)
    @app_commands.describe(
        file="A song, a voice message or a video",
        slow="How fast it plays in percent, 50 to 95 (100 would be normal, default 80)",
        reverb="How much echo, 0 to 100 (default 50)",
    )
    async def slowed_reverb(
        interaction: discord.Interaction,
        file: discord.Attachment,
        slow: app_commands.Range[int, 50, 95] = 80,
        reverb: app_commands.Range[int, 0, 100] = 50,
    ):
        kind, err = check_media(file, ("audio", "video"))
        if err:
            return await refuse(interaction, err)
        await do_slowed_reverb(interaction, file, kind, slow, reverb)
