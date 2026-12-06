import io
import logging
import time
from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands

import house.convert.converter as converter
import house.effects.textfx as textfx
from house.config import DISCORD_MESSAGE_LIMIT, MAX_CONVERT_BYTES, MAX_TXT_BYTES, QUESTION_ALIAS, QUESTION_NAME
from house.discord_helpers import (
    NO_MENTIONS,
    choices,
    defer_and_download,
    deliver,
    do_corrupt,
    do_deepfry,
    do_pixelsort,
    do_slowed_reverb,
    everywhere,
    fail,
    pick_attachment, 
    refuse,
    run_job,
    upload_limit,
)
from house.core.ffmpeg import ffmpeg_version, has_encoder

log = logging.getLogger("bot")


def _register_random_numbers(tree: app_commands.CommandTree, name: str):
    @tree.command(name=name, description="Random...")
    @everywhere
    @app_commands.describe(how_many="How many (default 12)")
    async def random_numbers(
        interaction: discord.Interaction,
        how_many: app_commands.Range[int, 1, 40] = 12,
    ):
        await interaction.response.send_message(textfx.random_numbers(how_many))


async def _convert_to_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    picks = converter.rank_targets_for(current)[:25]
    return [app_commands.Choice(name=fmt, value=fmt) for fmt in picks]


def register(tree: app_commands.CommandTree):
    # ---------- text ----------

    @tree.command(
        name="scramble",
        description="Scrambles your text or a .txt file and adds emoji",
    )
    @everywhere
    @app_commands.describe(
        text="The text to scramble (optional if you upload a file)",
        file="A .txt file, for longer stuff",
    )
    async def scramble(
        interaction: discord.Interaction,
        text: Optional[str] = None,
        file: Optional[discord.Attachment] = None,
    ):
        if file:
            if not file.filename.lower().endswith(".txt"):
                return await refuse(interaction, "I only take .txt files for this one")
            if file.size > MAX_TXT_BYTES:
                return await refuse(
                    interaction,
                    f"that file is too big, keep it under {MAX_TXT_BYTES // 1024}KB",
                )
        elif not text:
            return await refuse(interaction, "give me some text or a .txt file to scramble")

        if file:
            raw = await defer_and_download(interaction, file)
            if raw is None:
                return
            try:
                source = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                source = raw.decode("latin-1")
            out_name = f"scrambled_{file.filename}"
        else:
            await interaction.response.defer()
            source = text
            out_name = "scrambled.txt"

        result = await run_job(interaction, "text", textfx.scramble_text, source)
        if result is None:
            return
        if not result.strip():
            return await fail(
                interaction,
                "there's nothing left to scramble in that (punctuation gets stripped)",
            )

        if file or len(result) > DISCORD_MESSAGE_LIMIT:
            await deliver(interaction, io.BytesIO(result.encode("utf-8")), out_name)
        else:
            await interaction.edit_original_response(content=result, allowed_mentions=NO_MENTIONS)


    @tree.command(
        name="bad_translate",
        description="Ruins text using early-model style translation",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    @app_commands.describe(
        text="The text to mangle",
        mode="Which early-MT failure mode to use",
        hops="How many languages to bounce through in Chain mode (2-15)",
        target="Final language code (default: en)",
    )
    @app_commands.choices(
        mode=choices([
            ("1960s Word-by-Word (no context)", "word_by_word"),
            ("1990s Phrase SMT (broken 2-word chunks)", "phrase_smt"),
            ("Multi-Hop Telephone Chain", "chain"),
        ])
    )
    async def bad_translate(
        interaction: discord.Interaction,
        text: str,
        mode: str = "word_by_word",
        hops: app_commands.Range[int, 2, 15] = 6,
        target: str = "en",
    ):
        if len(text) > 1000:
            return await refuse(interaction, "keep it under 1000 characters")
        await interaction.response.defer()
        res = await run_job(
            interaction,
            "bad_translate",
            textfx.bad_translate,
            text,
            mode,
            hops,
            target,
        )
        if res is not None:
            translated, route = res
            msg = f"{translated}\n-# {route}"
            if len(msg) > DISCORD_MESSAGE_LIMIT:
                msg = msg[: DISCORD_MESSAGE_LIMIT - 3] + "..."
            await interaction.edit_original_response(content=msg, allowed_mentions=NO_MENTIONS)

    @tree.command(
        name="convert",
        description="Convert almost any file to another format through conversion paths",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    @app_commands.describe(
        file="Any file (image, video, audio, text, pdf, archive, etc.)",
        to="Target format (e.g. png, mp4, mp3, gif, pdf, webp, json, zip)",
    )
    @app_commands.autocomplete(to=_convert_to_autocomplete)
    async def convert(
        interaction: discord.Interaction,
        file: discord.Attachment,
        to: str,
    ):
        if file.size > MAX_CONVERT_BYTES:
            return await refuse(
                interaction,
                f"that file is too big, keep it under {MAX_CONVERT_BYTES // 2**20}MB",
            )

        data = await defer_and_download(interaction, file)
        if data is None:
            return

        result = await run_job(
            interaction,
            "convert",
            converter.convert_file,
            data,
            file.filename,
            to,
            file.content_type,
            upload_limit(interaction),
        )
        if result is not None:
            buf, out_name, path_nodes = result
            caption = f"-# {' → '.join(path_nodes)}" if len(path_nodes) > 1 else None
            await deliver(interaction, buf, out_name, caption)

    # ---------- right-click context menus (Discord allows 5 per bot) ----------

    @tree.context_menu(name="corrupt this")
    @everywhere
    @app_commands.checks.cooldown(1, 20.0)
    async def corrupt_this(interaction: discord.Interaction, message: discord.Message):
        att, _, err = pick_attachment(message, ("video",))
        if err:
            return await refuse(interaction, err)
        await do_corrupt(interaction, att, intensity=5)

    @tree.context_menu(name="deepfry this")
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    async def deepfry_this(interaction: discord.Interaction, message: discord.Message):
        att, _, err = pick_attachment(message, ("image",))
        if err:
            return await refuse(interaction, err)
        await do_deepfry(interaction, att)

    @tree.context_menu(name="pixel sort this")
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    async def pixelsort_this(interaction: discord.Interaction, message: discord.Message):
        att, _, err = pick_attachment(message, ("image",))
        if err:
            return await refuse(interaction, err)
        await do_pixelsort(interaction, att)

    @tree.context_menu(name="slowed + reverb")
    @everywhere
    @app_commands.checks.cooldown(1, 15.0)
    async def slowed_reverb_this(interaction: discord.Interaction, message: discord.Message):
        att, kind, err = pick_attachment(message, ("audio", "video"))
        if err:
            return await refuse(interaction, err)
        await do_slowed_reverb(interaction, att, kind)

    # ---------- help / info / random ----------

    @tree.command(name="help", description="Poop")
    @everywhere
    async def help_command(interaction: discord.Interaction):
        embed = discord.Embed(
            title="How to use Dr. House 合",
            description=(
                "Type `/` and pick a command from the list. If it wants a file, click the "
                "**file box** that appears and press Enter.\n"
            ),
            color=0x5865F2,
        )
        embed.add_field(
            name="Video",
            inline=False,
            value=(
                "`/edit_video` change the shape, size, quality, speed, sound, or turn it into a GIF / mp3\n"
                "`/corrupt` ruin a video (`start_at` / `halfway` / `pick_time` keep the start clean)\n"
                "`/scramble_video` cut a video into random pieces and put into a random order\n"
                "`/infinite` make a video file say its infinitely long"
            ),
        )
        embed.add_field(
            name="Pictures",
            inline=False,
            value=(
                "`/obamify` rearrange any picture's pixels into Obama\n"
                "`/custom_obamify` same, but into a picture of your choice\n"
                "`/glitch_image` scramble image but comprehensible  ·  `/scramble_image` shuffle every pixel\n"
                "`/pixelsort` melt it into streaks  ·  `/deepfry` fry it  ·  `/ascii` turn it into letters"
            ),
        )
        embed.add_field(
            name="Pictures or videos",
            inline=False,
            value=(
                "`/pixelate` big chunky pixels\n"
                "`/caseoh` puff the face up and pitch the voice up\n"
                "`/ruin` does everything bad to it at once"
            ),
        )
        embed.add_field(
            name="Sound, text & files",
            inline=False,
            value=(
                "`/convert` convert almost any file to another format (`png`, `mp4`, `mp3`, `pdf`, `json`, `zip`, ...)\n"
                "`/slowed_reverb` slow a song or video down and add reverb\n"
                "`/scramble_audio` chop an audio file up and shuffle it  ·  `/scramble` scramble some text"
            ),
        )
        embed.add_field(
            name="Right click a message",
            inline=False,
            value=(
                "Right click (hold on phone) a message with a file → **Apps** → corrupt this, deepfry this, "
                "pixel sort this, slowed + reverb, caseoh this"
            ),
        )
        embed.add_field(
            name="🎲 Pointless",
            inline=False,
            value=f"`/{QUESTION_NAME}` (or `/{QUESTION_ALIAS}`) random",
        )
        embed.add_field(
            name="Good to know",
            inline=False,
            value=(
                "• Videos up to 25MB, audio up to 20MB, pictures up to 15MB.\n"
                "• `/about` shows whether i work or nah."
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tree.command(name="about", description="Shows some stuff")
    @everywhere
    async def about(interaction: discord.Interaction):
        bot_client = interaction.client
        uptime = timedelta(seconds=int(time.time() - bot_client.started_at))
        version = ffmpeg_version()
        lines = [
            "**house 合** · `/help` explains everything",
            f"ping: {bot_client.latency * 1000:.0f}ms · up for {uptime} · in {len(bot_client.guilds)} servers",
            f"video/audio: {'ready' if version else 'unavailable (no ffmpeg on my host)'}",
        ]
        if version:
            lines.append(f"-# {version.split(' Copyright')[0]}")
            if not has_encoder("libvpx-vp9"):
                lines.append("-# no libvpx-vp9 in this ffmpeg, so /infinite is off")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    for cmd_name in (QUESTION_NAME, QUESTION_ALIAS):
        try:
            _register_random_numbers(tree, cmd_name)
        except ValueError as exc:
            log.warning("Can't use /%s as a command name (%s), skipping it", cmd_name, exc)
