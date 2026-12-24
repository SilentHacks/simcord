import datetime

import discord
import pytest
from discord.ext import commands

import simcord


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    async def whois(ctx: commands.Context, member: discord.Member) -> None:
        await ctx.reply(f"{member.display_name} has {len(member.roles) - 1} roles")

    @bot.command()
    async def count(ctx: commands.Context) -> None:
        sizes = [len(await attachment.read()) for attachment in ctx.message.attachments]
        await ctx.send(f"{sum(sizes)} bytes")

    @bot.command()
    async def help_card(ctx: commands.Context) -> None:
        embed = discord.Embed(title="Help", description="Commands: !whois, !count")
        await ctx.send(embed=embed)

    @bot.command()
    async def essay(ctx: commands.Context) -> None:
        await ctx.send(embed=discord.Embed(title="Too long", description="x" * 4097))

    @bot.command()
    async def lunch(ctx: commands.Context) -> None:
        poll = discord.Poll(question="Lunch?", duration=datetime.timedelta(hours=1))
        poll.add_answer(text="Soup").add_answer(text="Salad")
        await ctx.send(poll=poll)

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
    return guild, channel, alice


# --8<-- [start:converter]
async def test_member_converter(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    helpers = guild.create_role("Helpers")
    alice = guild.add_member(simcord_env.create_user("alice"), roles=[helpers])

    request = await alice.send(channel, f"!whois {alice.mention}")

    reply = channel.last_message
    assert reply.content == "alice has 1 roles"
    assert reply.reference.message_id == request.id


# --8<-- [end:converter]


async def test_attachments_and_embeds(world):
    _guild, channel, alice = world
    # --8<-- [start:attachments]
    await alice.send(channel, "!count", attachments=[("notes.txt", b"hello")])
    assert channel.last_message.content == "5 bytes"

    await alice.send(channel, "!help_card")
    simcord.assert_sent(channel, embed_title="Help")
    assert channel.last_message.embeds[0].description.startswith("Commands")
    # --8<-- [end:attachments]


async def test_user_message_verbs(simcord_env, world):
    guild, channel, alice = world
    # --8<-- [start:verbs]
    message = await alice.send(channel, "first draft")
    await alice.edit(message, "final version")
    assert channel.last_message.content == "final version"

    archive = guild.create_text_channel("archive")
    forwarded = await alice.forward(message, archive)
    assert forwarded.message_snapshots[0].content == "final version"

    await alice.delete(message)
    assert [m.content for m in channel.history()] == []
    # --8<-- [end:verbs]


async def test_limits(simcord_env, world):
    _guild, channel, alice = world
    # --8<-- [start:limits]
    await alice.send(channel, "!essay")  # an embed description over 4096 characters

    simcord.assert_error(simcord_env, discord.HTTPException, code=50035)
    # --8<-- [end:limits]


async def test_poll(world):
    _guild, channel, alice = world
    # --8<-- [start:poll]
    await alice.send(channel, "!lunch")
    poll_message = channel.last_message

    await alice.vote(poll_message, answer=2)

    poll = channel.last_message.poll
    assert [answer.vote_count for answer in poll.answers] == [0, 1]
    # --8<-- [end:poll]
