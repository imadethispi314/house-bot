from typing import Optional
import discord
from discord import app_commands

import house.effects.fx as fx
from house.discord_helpers import (
    check_media,
    defer_and_download,
    deliver,
    everywhere,
    refuse,
    run_job,
    upload_limit,
)


async def _run_fx(
    interaction: discord.Interaction,
    file: discord.Attachment,
    job_name: str,
    ops: list[tuple[str, dict]],
    force_gif: bool = False,
):
    kind, err = check_media(file, ("image", "video"))
    if err:
        return await refuse(interaction, err)
    data = await defer_and_download(interaction, file)
    if data is None:
        return
    out = await run_job(
        interaction,
        job_name,
        fx.run_ops,
        data,
        ops,
        upload_limit(interaction),
        force_gif,
        kind == "video",
    )
    if out is not None:
        buf, fname = out
        await deliver(interaction, buf, fname)


def register(tree: app_commands.CommandTree):
    @tree.command(name="caption", description="Add a caption bar to an image, GIF, or video")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(
        file="Image, GIF, or video",
        text="Caption text",
        bottom="Put the caption at the bottom instead",
        black="Black bar with white text",
    )
    async def caption(
        interaction: discord.Interaction,
        file: discord.Attachment,
        text: str,
        bottom: bool = False,
        black: bool = False,
    ):
        await _run_fx(interaction, file, "caption", [("caption", {"text": text, "bottom": bottom, "black": black})])

    @tree.command(name="uncaption", description="Crop the caption bar off an image, GIF, or video")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(
        file="Image, GIF, or video",
        amount="How much % to cut from the top (0 = auto)",
    )
    async def uncaption(
        interaction: discord.Interaction,
        file: discord.Attachment,
        amount: app_commands.Range[int, 0, 90] = 0,
    ):
        await _run_fx(interaction, file, "uncaption", [("uncaption", {"amount": amount})])

    @tree.command(name="meme", description="Top/bottom Impact meme text")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", top="Top text", bottom="Bottom text")
    async def meme(
        interaction: discord.Interaction,
        file: discord.Attachment,
        top: Optional[str] = None,
        bottom: Optional[str] = None,
    ):
        if not (top or bottom):
            return await refuse(interaction, "give me `top` or `bottom` text for the meme")
        await _run_fx(interaction, file, "meme", [("meme", {"top": top or "", "bottom": bottom or ""})])

    @tree.command(name="motivate", description="Demotivational poster frame")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", top="Title", bottom="Subtitle")
    async def motivate(
        interaction: discord.Interaction,
        file: discord.Attachment,
        top: Optional[str] = None,
        bottom: Optional[str] = None,
    ):
        await _run_fx(interaction, file, "motivate", [("motivate", {"top": top or "", "bottom": bottom or ""})])

    @tree.command(name="speechbubble", description="Slap a Discord speech bubble on it")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", solid="Solid white instead of transparent")
    async def speechbubble(
        interaction: discord.Interaction,
        file: discord.Attachment,
        solid: bool = False,
    ):
        await _run_fx(interaction, file, "speechbubble", [("speechbubble", {"solid": solid})])

    @tree.command(name="bloom", description="Add glowy bloom")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", radius="Glow radius", brightness="Brightness", sharpness="Sharpness")
    async def bloom(
        interaction: discord.Interaction,
        file: discord.Attachment,
        radius: app_commands.Range[int, 1, 40] = 12,
        brightness: app_commands.Range[int, 10, 300] = 100,
        sharpness: app_commands.Range[int, 0, 100] = 25,
    ):
        await _run_fx(
            interaction,
            file,
            "bloom",
            [("bloom", {"radius": radius, "brightness": brightness, "sharpness": sharpness})],
        )

    @tree.command(name="blur", description="Blur it")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", strength="Blur radius (default 4)")
    async def blur(
        interaction: discord.Interaction,
        file: discord.Attachment,
        strength: app_commands.Range[float, 0.5, 30.0] = 4.0,
    ):
        await _run_fx(interaction, file, "blur", [("blur", {"strength": strength})])

    @tree.command(name="invert", description="Invert the colors")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    async def invert(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "invert", [("invert", {})])

    @tree.command(name="grayscale", description="Black and white")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    async def grayscale(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "grayscale", [("grayscale", {})])

    @tree.command(name="neon", description="Glowing neon edges")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    async def neon(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "neon", [("neon", {})])

    @tree.command(name="paint", description="Oil painting look")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    async def paint(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "paint", [("paint", {})])

    @tree.command(name="rainbow", description="Rainbow hue cycle")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    async def rainbow(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "rainbow", [("rainbow", {})], force_gif=True)

    @tree.command(name="jpeg", description="Crusty low-quality JPEG compression")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", quality="Quality 1-30 (lower = crunchier)")
    async def jpeg(
        interaction: discord.Interaction,
        file: discord.Attachment,
        quality: app_commands.Range[int, 1, 30] = 4,
    ):
        await _run_fx(interaction, file, "jpeg", [("jpeg", {"quality": quality})])

    @tree.command(name="fisheye", description="Fisheye lens distortion")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    async def fisheye(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "fisheye", [("fisheye", {})])

    @tree.command(name="swirl", description="Swirl around the center")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", strength="Swirl strength (-10 to 10)")
    async def swirl(
        interaction: discord.Interaction,
        file: discord.Attachment,
        strength: app_commands.Range[float, -10.0, 10.0] = 3.0,
    ):
        await _run_fx(interaction, file, "swirl", [("swirl", {"strength": strength})])

    @tree.command(name="magik", description="Wavy magik warp")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    @app_commands.describe(file="Image, GIF, or video", animated="Wobble animation")
    async def magik(
        interaction: discord.Interaction,
        file: discord.Attachment,
        animated: bool = False,
    ):
        await _run_fx(interaction, file, "magik", [("magik", {"animated": animated})], force_gif=animated)

    @tree.command(name="globe", description="Wrap onto a spinning 3D globe")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    async def globe(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "globe", [("globe", {})], force_gif=True)

    @tree.command(name="spin", description="Spin 360 degrees")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    async def spin(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "spin", [("spin", {})], force_gif=True)

    @tree.command(name="zoom", description="Zoom-in loop")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    async def zoom(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "zoom", [("zoom", {})], force_gif=True)

    @tree.command(name="zoom_blur", description="Radial zoom blur")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", power="Blur strength (0.2 to 3.0)")
    async def zoom_blur(
        interaction: discord.Interaction,
        file: discord.Attachment,
        power: app_commands.Range[float, 0.2, 3.0] = 1.0,
    ):
        await _run_fx(interaction, file, "zoom_blur", [("zoom_blur", {"power": power})])

    @tree.command(name="wormhole", description="Wormhole tunnel warp")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    async def wormhole(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "wormhole", [("wormhole", {})], force_gif=True)

    @tree.command(name="spread", description="Scatter pixels around")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", strength="Scatter radius (1-30)")
    async def spread(
        interaction: discord.Interaction,
        file: discord.Attachment,
        strength: app_commands.Range[int, 1, 30] = 8,
    ):
        await _run_fx(interaction, file, "spread", [("spread", {"strength": strength})])

    @tree.command(name="flip", description="Flip upside down")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    async def flip(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "flip", [("flip", {})])

    @tree.command(name="flop", description="Mirror horizontally")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    async def flop(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "flop", [("flop", {})])

    @tree.command(name="rotate", description="Rotate by degrees")
    @everywhere
    @app_commands.checks.cooldown(1, 5.0)
    @app_commands.describe(file="Image, GIF, or video", degrees="Angle in degrees (default 90)")
    async def rotate(
        interaction: discord.Interaction,
        file: discord.Attachment,
        degrees: app_commands.Range[int, -360, 360] = 90,
    ):
        await _run_fx(interaction, file, "rotate", [("rotate", {"degrees": degrees})])

    @tree.command(name="ping_pong", description="Play forward then backward")
    @everywhere
    @app_commands.checks.cooldown(1, 6.0)
    async def ping_pong(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "ping_pong", [("ping_pong", {})], force_gif=True)

    @tree.command(name="reverse", description="Play backwards")
    @everywhere
    @app_commands.checks.cooldown(1, 6.0)
    async def reverse(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "reverse", [("reverse", {})], force_gif=True)

    @tree.command(name="speed", description="Speed up or slow down a GIF or video")
    @everywhere
    @app_commands.checks.cooldown(1, 6.0)
    @app_commands.describe(file="GIF or video", multiplier="Speed multiplier (0.25 to 5.0)")
    async def speed(
        interaction: discord.Interaction,
        file: discord.Attachment,
        multiplier: app_commands.Range[float, 0.25, 5.0] = 2.0,
    ):
        await _run_fx(interaction, file, "speed", [("speed", {"multiplier": multiplier})], force_gif=True)

    @tree.command(name="ghost", description="Motion trail ghosting on a GIF or video")
    @everywhere
    @app_commands.checks.cooldown(1, 6.0)
    @app_commands.describe(file="GIF or video", depth="Trail depth (2-10)")
    async def ghost(
        interaction: discord.Interaction,
        file: discord.Attachment,
        depth: app_commands.Range[int, 2, 10] = 4,
    ):
        await _run_fx(interaction, file, "ghost", [("ghost", {"depth": depth})], force_gif=True)

    @tree.command(name="frameshift", description="Shift RGB channels across frames")
    @everywhere
    @app_commands.checks.cooldown(1, 6.0)
    async def frameshift(interaction: discord.Interaction, file: discord.Attachment):
        await _run_fx(interaction, file, "frameshift", [("frameshift", {})], force_gif=True)

    @tree.command(name="frames", description="Dump every frame into a .zip")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    async def frames(interaction: discord.Interaction, file: discord.Attachment):
        kind, err = check_media(file, ("image", "video"))
        if err:
            return await refuse(interaction, err)
        data = await defer_and_download(interaction, file)
        if data is None:
            return
        out = await run_job(
            interaction,
            "frames",
            fx.extract_frames_zip,
            data,
            upload_limit(interaction),
            kind == "video",
        )
        if out is not None:
            await deliver(interaction, out, "frames.zip")

    @tree.command(name="randomize", description="Stack 1-5 random effects on it")
    @everywhere
    @app_commands.checks.cooldown(1, 8.0)
    @app_commands.describe(file="Image, GIF, or video", count="How many effects (1-5, default 3)")
    async def randomize(
        interaction: discord.Interaction,
        file: discord.Attachment,
        count: app_commands.Range[int, 1, 5] = 3,
    ):
        kind, err = check_media(file, ("image", "video"))
        if err:
            return await refuse(interaction, err)
        data = await defer_and_download(interaction, file)
        if data is None:
            return
        out = await run_job(
            interaction,
            "randomize",
            fx.run_randomize,
            data,
            count,
            upload_limit(interaction),
            kind == "video",
        )
        if out is not None:
            buf, fname, applied = out
            caption_txt = "Applied: " + ", ".join(f"`{e}`" for e in applied)
            await deliver(interaction, buf, fname, caption_txt)
