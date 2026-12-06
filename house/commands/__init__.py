from discord import app_commands

from house.commands import fx, images, media, misc


def register_all(tree: app_commands.CommandTree):
    images.register(tree)
    media.register(tree)
    misc.register(tree)
    fx.register(tree)
