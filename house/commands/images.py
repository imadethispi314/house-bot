import discord
from discord import app_commands

import house.effects.imagefx as imagefx
from house.config import OBAMA_IMAGE_PATH
from house.discord_helpers import (
    check_media,
    defer_and_download,
    deliver,
    do_deepfry,
    do_pixelsort,
    download,
    everywhere,
    refuse,
    run_job,
    upload_limit,
)


def register(tree: app_commands.CommandTree):
    @tree.command(name="obamify", description="Obama")
    @everywhere
    @app_commands.checks.cooldown(1, 15.0)
    @app_commands.describe(image="The image to turn into Obama")
    async def obamify(interaction: discord.Interaction, image: discord.Attachment):
        _, err = check_media(image, ("image",))
        if err:
            return await refuse(interaction, err)
        if not OBAMA_IMAGE_PATH.exists():
            return await refuse(
                interaction,
                f"I'm missing `{OBAMA_IMAGE_PATH.name}` next to my code, tell my owner",
            )

        data = await defer_and_download(interaction, image)
        if data is None:
            return

        limit = upload_limit(interaction)
        gif = await run_job(
            interaction,
            "obamify",
            lambda: imagefx.pixel_morph(data, imagefx.default_target_image(), limit),
        )
        if gif is not None:
            await deliver(interaction, gif, "obamified.gif")

    @tree.command(name="custom_obamify", description="Obamify but with ur image")
    @everywhere
    @app_commands.checks.cooldown(1, 15.0)
    @app_commands.describe(
        source="The image whose pixels will move",
        target="The image they should turn into",
    )
    async def custom_obamify(
        interaction: discord.Interaction,
        source: discord.Attachment,
        target: discord.Attachment,
    ):
        for att, label in ((source, "source"), (target, "target")):
            _, err = check_media(att, ("image",))
            if err:
                return await refuse(interaction, f"{label}: {err}")

        await interaction.response.defer()
        src_bytes = await download(interaction, source)
        if src_bytes is None:
            return
        dst_bytes = await download(interaction, target)
        if dst_bytes is None:
            return

        gif = await run_job(
            interaction,
            "obamify",
            imagefx.pixel_morph,
            src_bytes,
            dst_bytes,
            upload_limit(interaction),
        )
        if gif is not None:
            await deliver(interaction, gif, "morphed.gif")

    @tree.command(name="scramble_image", description="Ruins images")
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    @app_commands.describe(image="The image to scramble")
    async def scramble_image(interaction: discord.Interaction, image: discord.Attachment):
        _, err = check_media(image, ("image",))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, image)
        if data is None:
            return

        out = await run_job(
            interaction,
            "scramble_image",
            imagefx.scramble_image,
            data,
            upload_limit(interaction),
        )
        if out is not None:
            await deliver(interaction, out, "scrambled.png")

    @tree.command(name="glitch_image", description="Ruins images but not that much")
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    @app_commands.describe(
        image="The image to glitch",
        intensity="1 = subtle, 10 = destroyed",
    )
    async def glitch_image(
        interaction: discord.Interaction,
        image: discord.Attachment,
        intensity: app_commands.Range[int, 1, 10] = 5,
    ):
        _, err = check_media(image, ("image",))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, image)
        if data is None:
            return

        out = await run_job(
            interaction,
            "glitch_image",
            imagefx.glitch_image,
            data,
            intensity,
            upload_limit(interaction),
        )
        if out is not None:
            await deliver(interaction, out, "glitched.jpg")

    @tree.command(
        name="pixelsort",
        description="Sorts the pixels into streaks so the image looks like its melting",
    )
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    @app_commands.describe(
        image="The image you want to sort",
        threshold="Pixels brighter than this get sorted, 0 to 254. Lower = more streaks (default 90)",
        vertical="Sort up and down instead of left and right",
    )
    async def pixelsort(
        interaction: discord.Interaction,
        image: discord.Attachment,
        threshold: app_commands.Range[int, 0, 254] = 90,
        vertical: bool = False,
    ):
        _, err = check_media(image, ("image",))
        if err:
            return await refuse(interaction, err)
        await do_pixelsort(interaction, image, threshold, vertical)

    @tree.command(name="deepfry", description="Fries an image until its crunchy")
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    @app_commands.describe(image="The image you want to fry")
    async def deepfry(interaction: discord.Interaction, image: discord.Attachment):
        _, err = check_media(image, ("image",))
        if err:
            return await refuse(interaction, err)
        await do_deepfry(interaction, image)

    @tree.command(name="ascii", description="Turns an image into ascii art")
    @everywhere
    @app_commands.checks.cooldown(1, 10.0)
    @app_commands.describe(
        image="The image you want to turn into letters",
        width="How many letters wide, 20 to 200 (default 100)",
        color="Keep the colors of the image (without it you get white letters on black)",
        as_text="Send a .txt file instead of a picture so you can copy it",
    )
    async def ascii_command(
        interaction: discord.Interaction,
        image: discord.Attachment,
        width: app_commands.Range[int, 20, 200] = 100,
        color: bool = False,
        as_text: bool = False,
    ):
        _, err = check_media(image, ("image",))
        if err:
            return await refuse(interaction, err)

        data = await defer_and_download(interaction, image)
        if data is None:
            return

        out = await run_job(
            interaction,
            "ascii",
            imagefx.ascii_art,
            data,
            width,
            color,
            as_text,
            upload_limit(interaction),
        )
        if out is not None:
            if len(out) == 4:
                img_buf, img_name, txt_buf, txt_name = out
                await deliver_files(interaction, [(img_buf, img_name), (txt_buf, txt_name)])
            else:
                await deliver(interaction, out[0], out[1])
        )
        if out is not None:
            await deliver(interaction, out[0], out[1])
