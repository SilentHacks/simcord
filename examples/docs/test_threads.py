import discord
import pytest
from discord.ext import commands

import simcord

GAMER_EMOJI = "🎮"


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    intents.members = True  # lets tests read alice.member from the bot's cache
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    async def discuss(ctx: commands.Context, *, topic: str) -> None:
        thread = await ctx.message.create_thread(name=topic)
        await thread.send(f"Discuss {topic} here.")

    @bot.command()
    async def roles(ctx: commands.Context) -> None:
        await ctx.send(f"React with {GAMER_EMOJI} to get the Gamer role.")

    @bot.event
    async def on_raw_reaction_add(payload: discord.RawReactionActionEvent) -> None:
        if payload.member is None or payload.member.bot or str(payload.emoji) != GAMER_EMOJI:
            return
        role = discord.utils.get(payload.member.guild.roles, name="Gamer")
        await payload.member.add_roles(role)

    @bot.event
    async def on_message(message: discord.Message) -> None:
        if message.guild is None and not message.author.bot:
            await message.channel.send(f"Hi {message.author.name}, I got your message.")
        await bot.process_commands(message)

    return bot


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    return create_bot()


@pytest.fixture
async def world(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    return guild, channel, alice


async def test_thread(world):
    _guild, channel, alice = world
    # --8<-- [start:thread]
    await alice.send(channel, "!discuss Release plans")

    thread = channel.threads[0]
    assert thread.is_thread
    assert thread.last_message.content == "Discuss Release plans here."

    await alice.send(thread, "Ship it on Friday?")
    assert thread.last_message.content == "Ship it on Friday?"
    # --8<-- [end:thread]


async def test_auto_archive(simcord_env, world):
    _guild, channel, alice = world
    await alice.send(channel, "!discuss Release plans")
    thread = channel.threads[0]
    # --8<-- [start:archive]
    await simcord_env.advance_time(24 * 60 * 60)  # the default auto-archive duration

    with pytest.raises(simcord.BackendError) as refused:
        await alice.react(thread.last_message, "👍")
    assert refused.value.code == 50083  # the thread is archived

    await alice.send(thread, "Still here")  # sending reopens it
    await alice.react(thread.last_message, "👍")
    # --8<-- [end:archive]


async def test_reaction_role(simcord_env):
    # --8<-- [start:reactions]
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("roles")
    guild.create_role("Gamer")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!roles")
    await alice.react(channel.last_message, GAMER_EMOJI)

    assert [role.name for role in alice.member.roles] == ["@everyone", "Gamer"]
    # --8<-- [end:reactions]


async def test_reaction_counts(simcord_env, world):
    guild, channel, alice = world
    # --8<-- [start:counts]
    bob = guild.add_member(simcord_env.create_user("bob"))
    message = await alice.send(channel, "Lunch at noon?")

    await alice.react(message, "👍")
    await bob.react(message, "👍")
    await alice.unreact(message, "👍")

    counts = {str(r.emoji): r.count for r in channel.last_message.reactions}
    assert counts == {"👍": 1}
    # --8<-- [end:counts]


async def test_dm(world):
    _guild, _channel, alice = world
    # --8<-- [start:dm]
    await alice.user.send_dm("hello bot")

    reply = alice.user.dm_channel.last_message
    assert reply.content == "Hi alice, I got your message."
    # --8<-- [end:dm]
