"""Samples for docs/guides/mocks-vs-simulation.md."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

import simcord


def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    @commands.has_permissions(manage_messages=True)
    async def clear(ctx: commands.Context) -> None:
        await ctx.send("Cleared.")

    return bot


@pytest.fixture
def simcord_bot():
    return create_bot()


async def test_mock():
    bot = create_bot()
    clear = bot.get_command("clear")
    # --8<-- [start:mock]
    ctx = MagicMock()
    ctx.send = AsyncMock()

    await clear.callback(ctx)

    ctx.send.assert_awaited_once_with("Cleared.")
    # --8<-- [end:mock]


# --8<-- [start:simulated]
async def test_clear_needs_manage_messages(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!clear")

    simcord.assert_error(simcord_env, commands.MissingPermissions)
    assert channel.last_message.content == "!clear"


# --8<-- [end:simulated]
