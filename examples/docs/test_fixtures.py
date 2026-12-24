import discord
import pytest
import pytest_asyncio
from discord.ext import commands

import simcord

HOME_GUILD_ID = 123_456_789_012_345_678


def create_bot(*, sync: bool = True) -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    async def ping(ctx: commands.Context) -> None:
        await ctx.send("Pong!")

    @bot.tree.command(description="Say hello", guild=discord.Object(id=HOME_GUILD_ID))
    async def hello(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Hello!")

    async def setup_hook() -> None:
        if sync:
            await bot.tree.sync(guild=discord.Object(id=HOME_GUILD_ID))

    bot.setup_hook = setup_hook
    return bot


@pytest.fixture
def simcord_bot():
    return create_bot()


# --8<-- [start:without-pytest]
async def check_ping() -> None:
    bot = create_bot()
    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))

        await alice.send(channel, "!ping")
        assert channel.last_message.content == "Pong!"


# --8<-- [end:without-pytest]


async def test_without_pytest_fixtures():
    await check_ping()


# --8<-- [start:fixed-guild]
async def test_guild_synced_command(simcord_env):
    guild = simcord_env.create_guild(id=HOME_GUILD_ID)
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    result = await alice.slash(channel, "hello")
    assert result.response.content == "Hello!"


# --8<-- [end:fixed-guild]


# --8<-- [start:wrapper]
@pytest_asyncio.fixture
async def unsynced_env():
    env = simcord.Env(create_bot(sync=False), strict_sync=False)
    await env.start()
    try:
        yield env
    finally:
        await env.shutdown()


async def test_unsynced(unsynced_env):
    guild = unsynced_env.create_guild(id=HOME_GUILD_ID)
    channel = guild.create_text_channel("general")
    alice = guild.add_member(unsynced_env.create_user("alice"))
    assert (await alice.slash(channel, "hello")).response.content == "Hello!"


# --8<-- [end:wrapper]


async def test_strict_sync_catches_missing_sync():
    # --8<-- [start:strict]
    async with simcord.run(create_bot(sync=False)) as env:
        guild = env.create_guild(id=HOME_GUILD_ID)
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        with pytest.raises(simcord.SetupError, match="sync"):
            await alice.slash(channel, "hello")
    # --8<-- [end:strict]


async def test_sharded_bot():
    # --8<-- [start:shards]
    intents = discord.Intents.default()
    bot = commands.AutoShardedBot(command_prefix="!", intents=intents, shard_count=4)

    async with simcord.run(bot) as env:
        guild = env.create_guild("Shard two", shard_id=2)
        assert (guild.id >> 22) % bot.shard_count == 2
        assert bot.get_shard(2) is not None
    # --8<-- [end:shards]
