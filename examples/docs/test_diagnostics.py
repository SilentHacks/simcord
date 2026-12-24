import asyncio

import discord
import pytest
from discord.ext import commands

import simcord
from simcord import assert_error, assert_no_errors, assert_responded, assert_sent


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)
    bot.report_ready = asyncio.Event()  # set by another part of the program
    bot.wait_outside = lambda awaitable: awaitable  # tests replace this

    @bot.command()
    async def ping(ctx: commands.Context) -> None:
        await ctx.send("Pong!")

    @bot.command()
    async def broken(ctx: commands.Context) -> None:
        raise RuntimeError("oops")

    @bot.command()
    async def announce(ctx: commands.Context) -> None:
        try:
            await ctx.send("Big news!")
        except discord.HTTPException:
            await ctx.author.send("I couldn't post there.")

    @bot.command()
    async def report(ctx: commands.Context) -> None:
        await bot.wait_outside(bot.report_ready.wait())
        await ctx.send("Report ready")

    @bot.tree.command(description="Say hello")
    async def hello(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Hi there", ephemeral=True)

    async def setup_hook() -> None:
        await bot.tree.sync()

    bot.setup_hook = setup_hook
    return bot


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    return create_bot()


@pytest.fixture
def world(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    return channel, alice


async def test_errors(simcord_env, world):
    channel, alice = world
    # --8<-- [start:errors]
    await alice.send(channel, "!broken")

    error = simcord_env.errors[-1]
    assert isinstance(error, commands.CommandInvokeError)
    assert str(error.original) == "oops"
    # --8<-- [end:errors]


async def test_assertions(simcord_env, world):
    channel, alice = world
    # --8<-- [start:assertions]
    await alice.send(channel, "!ping")
    assert_sent(channel, content="Pong!")

    result = await alice.slash(channel, "hello")
    assert_responded(result, contains="Hi", ephemeral=True)
    assert_no_errors(simcord_env)
    # --8<-- [end:assertions]


async def test_assertion_message(simcord_env, world):
    channel, alice = world
    await alice.send(channel, "!ping")
    with pytest.raises(AssertionError, match="recent messages") as failure:
        assert_sent(channel, content="Pong")
    assert "got 'Pong!'" in str(failure.value)


async def test_inject_error(simcord_env, world):
    channel, alice = world
    # --8<-- [start:inject]
    simcord_env.inject_error("POST", "/channels/*/messages", status=403, code=50013)

    await alice.send(channel, "!announce")

    assert alice.user.dm_channel.last_message.content == "I couldn't post there."
    assert simcord_env.errors == []  # the bot handled it without raising
    # --8<-- [end:inject]


async def test_inject_retries(simcord_env, world):
    channel, alice = world
    # --8<-- [start:retries]
    simcord_env.inject_error("POST", "/channels/*/messages", status=500, times=5)

    await alice.send(channel, "!ping")  # the bot is now waiting to retry
    await simcord_env.advance_time(25)  # the retry waits add up to 25 seconds

    assert_error(simcord_env, discord.DiscordServerError)
    # --8<-- [end:retries]


async def test_http_requests(simcord_env, world):
    channel, alice = world
    # --8<-- [start:http]
    await alice.send(channel, "!ping")

    posts = [
        entry
        for entry in simcord_env.http_requests
        if entry.method == "POST" and entry.path.endswith("/messages")
    ]
    assert [entry.json["content"] for entry in posts] == ["Pong!"]
    # --8<-- [end:http]


async def test_transcript(simcord_env, world):
    channel, alice = world
    await alice.send(channel, "!ping")
    text = simcord_env.transcript()
    assert "MESSAGE_CREATE" in text
    assert "content='Pong!'" in text


# --8<-- [start:stuck]
@pytest.mark.simcord(settle_timeout=0.2)
async def test_unknown_wait_times_out(simcord_env, world):
    channel, alice = world
    with pytest.raises(TimeoutError, match="did not settle"):
        await alice.send(channel, "!report")

    simcord_env.bot.report_ready.set()  # let the bot continue
    await simcord_env.settle()
    assert channel.last_message.content == "Report ready"


# --8<-- [end:stuck]


async def test_external_wait(simcord_env, world):
    channel, alice = world
    # --8<-- [start:external-wait]
    bot = simcord_env.bot
    bot.wait_outside = lambda awaitable: simcord_env.external_wait(awaitable, reason="report from the worker")

    await alice.send(channel, "!report")  # returns while the bot waits
    assert channel.last_message.content == "!report"

    bot.report_ready.set()
    await simcord_env.settle()
    assert channel.last_message.content == "Report ready"
    # --8<-- [end:external-wait]


async def test_unimplemented_is_loud():
    assert not issubclass(simcord.RouteNotImplemented, discord.HTTPException)
