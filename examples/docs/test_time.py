import asyncio
from datetime import UTC, datetime, timedelta

import discord
import pytest
from discord.ext import commands, tasks

import simcord


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    @commands.cooldown(1, 24 * 60 * 60, commands.BucketType.user)
    async def daily(ctx: commands.Context) -> None:
        await ctx.send("Daily reward claimed")

    @daily.error
    async def daily_error(ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send("Please wait before claiming again")
        else:
            raise error

    @bot.command()
    async def countdown(ctx: commands.Context) -> None:
        await ctx.send("3 minutes left")
        await asyncio.sleep(120)
        await ctx.send("1 minute left")
        await asyncio.sleep(60)
        await ctx.send("Time is up")

    @bot.command()
    async def today(ctx: commands.Context) -> None:
        await ctx.send(discord.utils.utcnow().date().isoformat())

    @tasks.loop(hours=1)
    async def hourly() -> None:
        bot.ticks = getattr(bot, "ticks", 0) + 1

    async def setup_hook() -> None:
        hourly.start()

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


async def test_cooldown(simcord_env, world):
    channel, alice = world
    # --8<-- [start:cooldown]
    await alice.send(channel, "!daily")
    await alice.send(channel, "!daily")
    assert channel.last_message.content == "Please wait before claiming again"
    simcord.assert_error(simcord_env, commands.CommandOnCooldown)

    await simcord_env.advance_time(24 * 60 * 60)  # a day passes at once
    await alice.send(channel, "!daily")
    assert channel.last_message.content == "Daily reward claimed"
    # --8<-- [end:cooldown]


async def test_sleeps(simcord_env, world):
    channel, alice = world
    # --8<-- [start:sleeps]
    await alice.send(channel, "!countdown")
    assert channel.last_message.content == "3 minutes left"

    await simcord_env.advance_time(180)
    assert [m.content for m in channel.history()[-3:]] == [
        "3 minutes left",
        "1 minute left",
        "Time is up",
    ]
    # --8<-- [end:sleeps]


async def test_task_loop(simcord_env, world):
    # --8<-- [start:loop]
    bot = simcord_env.bot
    ticks = getattr(bot, "ticks", 0)
    await simcord_env.advance_time(3 * 60 * 60)
    assert bot.ticks == ticks + 3
    # --8<-- [end:loop]


# --8<-- [start:start-time]
@pytest.mark.simcord(start_time=datetime(2030, 4, 5, 12, tzinfo=UTC))
async def test_start_time(simcord_env, world):
    channel, alice = world
    assert simcord_env.now() == datetime(2030, 4, 5, 12, tzinfo=UTC)

    await alice.send(channel, "!today")
    assert channel.last_message.content == "2030-04-05"

    await simcord_env.advance_time(timedelta(days=1).total_seconds())
    await alice.send(channel, "!today")
    assert channel.last_message.content == "2030-04-06"


# --8<-- [end:start-time]


async def test_manual_env():
    # --8<-- [start:manual]
    bot = create_bot()
    env = simcord.Env(bot, start_time=datetime(2030, 4, 5, 12, tzinfo=UTC))
    bot.clock = env.now  # give your own code the simulated clock before startup
    await env.start()
    try:
        with env.time_context():
            assert discord.utils.utcnow() == env.now()
    finally:
        await env.shutdown()
    # --8<-- [end:manual]
