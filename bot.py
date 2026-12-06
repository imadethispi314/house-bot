import logging
import os
import random
import sys
import time

import discord
from discord import app_commands
from discord.ext import tasks

from house.commands import register_all
from house.config import QUESTION_NAME, UserError
from house.discord_helpers import STATUSES, fail, startup_report

log = logging.getLogger("bot")


class HouseBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.started_at = time.time()

    async def setup_hook(self):
        try:
            await self.tree.sync()
        except discord.HTTPException as exc:
            # One rejected command name blocks the entire sync, so retry without the Unicode alias.
            log.warning("Command sync was refused (%s). Retrying without /%s", exc, QUESTION_NAME)
            self.tree.remove_command(QUESTION_NAME)
            await self.tree.sync()
        log.info("Synced global slash commands")
        rotate_status.start()

    async def on_ready(self):
        log.info("Logged in as %s (ID: %s)", self.user, self.user.id)


client = HouseBot()
register_all(client.tree)


@tasks.loop(minutes=30)
async def rotate_status():
    await client.change_presence(activity=discord.Game(random.choice(STATUSES)))


@rotate_status.before_loop
async def _wait_for_login():
    await client.wait_until_ready()


@client.tree.error
async def on_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    error = getattr(error, "original", error)
    if isinstance(error, app_commands.CommandOnCooldown):
        msg = f"try again in {error.retry_after:.0f}s ⏳"
    elif isinstance(error, UserError):
        msg = str(error)
    else:
        log.error("Unhandled command error", exc_info=error)
        msg = "something broke on my end"

    try:
        if interaction.response.is_done():
            await fail(interaction, msg)
        else:
            await interaction.response.send_message(f"❌ {msg}", ephemeral=True)
    except discord.HTTPException:
        pass


def main():
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token.startswith("YOUR_"):
        sys.exit(
            "DISCORD_TOKEN isn't set. Put your bot token in a file called .env (or _env) "
            "next to bot.py, like:  DISCORD_TOKEN=your-token-here"
        )
    print("Starting up...")
    for line in startup_report():
        print(line)
    client.run(token)


if __name__ == "__main__":
    main()
