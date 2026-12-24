import discord
from discord.ext import commands

import simcord


# --8<-- [start:offline]
async def test_ready_without_discord():
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())

    async with simcord.run(bot) as env:
        guild = env.create_guild()

        assert bot.is_ready()
        assert bot.get_guild(guild.id) is not None


# --8<-- [end:offline]
