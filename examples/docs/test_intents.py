import discord
import pytest
from discord.ext import commands

import simcord


def create_bot(intents: discord.Intents) -> commands.Bot:
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    async def ping(ctx: commands.Context) -> None:
        await ctx.send("Pong!")

    @bot.command()
    async def find(ctx: commands.Context, prefix: str) -> None:
        members = await ctx.guild.query_members(query=prefix)
        await ctx.send(", ".join(sorted(m.name for m in members)))

    return bot


# --8<-- [start:censored]
async def test_prefix_commands_need_message_content():
    bot = create_bot(discord.Intents.default())  # no message_content

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))

        await alice.send(channel, "!ping")

        assert channel.last_message.content == "!ping"  # the bot never answered
        assert "requires the message_content intent" in env.transcript()


# --8<-- [end:censored]


# --8<-- [start:portal]
async def test_privileged_intent_not_enabled_in_the_portal():
    intents = discord.Intents.default()
    intents.members = True
    bot = create_bot(intents)

    with pytest.raises(discord.PrivilegedIntentsRequired):
        async with simcord.run(bot, approved_intents=discord.Intents.default()):
            pass


# --8<-- [end:portal]


# --8<-- [start:chunking]
async def test_member_search():
    intents = discord.Intents.default()
    intents.message_content = True
    intents.members = True
    bot = create_bot(intents)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        guild.add_member(env.create_user("alicia"))
        guild.add_member(env.create_user("bob"))

        await alice.send(channel, "!find ali")

        assert channel.last_message.content == "alice, alicia"


# --8<-- [end:chunking]
