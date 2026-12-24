import discord
import pytest
from discord.ext import commands

import simcord


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.tree.command(description="Build a slow report")
    async def report(interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        await interaction.edit_original_response(content="Report complete")

    @bot.tree.command(description="Reply, then add more")
    async def steps(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Step 1")
        await interaction.followup.send("Step 2")
        await interaction.followup.send("Step 3", ephemeral=True)

    @bot.tree.command(description="Show a secret")
    async def secret(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Only you can see this", ephemeral=True)

    @bot.tree.command(description="A buggy command")
    async def twice(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("First")
        await interaction.response.send_message("Second")  # not allowed

    pending: list[discord.Interaction] = []

    @bot.tree.command(description="Start a vote")
    async def start(interaction: discord.Interaction) -> None:
        pending.append(interaction)
        await interaction.response.send_message("Voting is open")

    @bot.command()
    async def close(ctx: commands.Context) -> None:
        await pending.pop().edit_original_response(content="Voting is closed")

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
    return guild, channel, alice


async def test_defer(world):
    _guild, channel, alice = world
    # --8<-- [start:defer]
    result = await alice.slash(channel, "report")

    assert result.acknowledged
    assert not result.deferred  # the "thinking" reply was completed
    assert result.response.content == "Report complete"
    assert result.followups == []
    # --8<-- [end:defer]


async def test_followups(world):
    _guild, channel, alice = world
    # --8<-- [start:followups]
    result = await alice.slash(channel, "steps")

    assert result.response.content == "Step 1"
    assert [m.content for m in result.followups] == ["Step 2", "Step 3"]
    assert result.followups[1].ephemeral
    # --8<-- [end:followups]


async def test_ephemeral(simcord_env, world):
    guild, channel, alice = world
    # --8<-- [start:ephemeral]
    bob = guild.add_member(simcord_env.create_user("bob"))

    result = await alice.slash(channel, "secret")

    assert result.ephemeral
    assert channel.history(viewer=alice)[-1].content == "Only you can see this"
    assert channel.history(viewer=bob) == []
    # --8<-- [end:ephemeral]


async def test_double_reply(simcord_env, world):
    _guild, channel, alice = world
    # --8<-- [start:twice]
    await alice.slash(channel, "twice")

    simcord.assert_error(simcord_env, discord.InteractionResponded)
    # --8<-- [end:twice]


async def test_token_expiry(simcord_env, world):
    _guild, channel, alice = world
    # --8<-- [start:expiry]
    await alice.slash(channel, "start")
    await simcord_env.advance_time(15 * 60)  # interaction tokens last 15 minutes
    await alice.send(channel, "!close")

    simcord.assert_error(simcord_env, discord.NotFound, code=10015)
    # --8<-- [end:expiry]
