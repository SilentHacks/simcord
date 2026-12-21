import asyncio

import discord
import pytest
from discord.ext import commands

import simcord
from fixtures.sample_bot import create_bot


async def test_ready_and_cache_population():
    intents = discord.Intents.default()
    intents.members = True  # without it discord.py (correctly) won't cache members
    bot = commands.Bot(command_prefix="!", intents=intents)
    async with simcord.run(bot) as env:
        assert bot.user is not None
        assert bot.user.bot
        guild = env.create_guild("My Server")
        channel = guild.create_text_channel("general")
        user = env.create_user("alice")
        guild.add_member(user)

        cached = bot.get_guild(guild.id)
        assert cached is not None and cached.name == "My Server"
        assert bot.get_channel(channel.id) is not None
        assert cached.get_member(user.id) is not None
        assert cached.me is not None  # the bot is a member of its guilds


async def test_live_builder_and_rest_creation_dispatch_guild_join():
    bot = discord.Client(intents=discord.Intents(guilds=True))
    joined: list[int] = []
    available: list[int] = []

    @bot.event
    async def on_guild_join(guild: discord.Guild) -> None:
        joined.append(guild.id)

    @bot.event
    async def on_guild_available(guild: discord.Guild) -> None:
        available.append(guild.id)

    async with simcord.run(bot) as env:
        built = env.create_guild("builder")
        with pytest.warns(DeprecationWarning):
            created = await bot.create_guild(name="REST")
        await env.settle()

        assert joined == [built.id, created.id]
        assert available == []
        assert not created.unavailable
        assert bot.get_guild(created.id) is not created


@pytest.mark.parametrize("sharded", [False, True])
@pytest.mark.parametrize("eager", [False, True])
async def test_start_and_restart_dispatch_available_with_chunked_members_before_ready(sharded, eager):
    eager_factory = getattr(asyncio, "eager_task_factory", None)
    if eager and eager_factory is None:
        pytest.skip("Python 3.11 has no eager task factory")
    client = discord.AutoShardedClient if sharded else discord.Client
    options = {"shard_count": 2} if sharded else {}
    bot = client(intents=discord.Intents(guilds=True, members=True), guild_ready_timeout=0, **options)
    observations: list[tuple[str, int, set[int]]] = []

    @bot.event
    async def on_guild_available(guild: discord.Guild) -> None:
        assert guild.chunked
        assert not guild.unavailable
        observations.append(("available", guild.id, {member.id for member in guild.members}))

    @bot.event
    async def on_guild_join(guild: discord.Guild) -> None:
        observations.append(("join", guild.id, set()))

    @bot.event
    async def on_ready() -> None:
        observations.append(("ready", 0, {guild.id for guild in bot.guilds}))

    env = simcord.Env(bot)
    first = env.create_guild("first", shard_id=0)
    second = env.create_guild("second", shard_id=int(sharded))
    alice = first.add_member(env.create_user("alice"))
    bob = second.add_member(env.create_user("bob"))
    now = env.now()
    loop = asyncio.get_running_loop()
    original = loop.get_task_factory()
    if eager:
        loop.set_task_factory(eager_factory)
    try:
        await env.start()
        for restart in (False, True):
            if restart:
                observations.clear()
                await env.restart_bot()

            assert [event for event, *_ in observations] == ["available", "available", "ready"]
            members = {guild_id: members for _, guild_id, members in observations[:2]}
            assert alice.id in members[first.id]
            assert bob.id in members[second.id]
            assert observations[-1] == ("ready", 0, {first.id, second.id})
            assert env.now() == now
    finally:
        loop.set_task_factory(original)
        await env.shutdown()


async def test_preseeded_guilds_do_not_populate_cache_without_guilds_intent():
    bot = discord.Client(intents=discord.Intents.none())
    env = simcord.Env(bot)
    guild = env.create_guild()
    await env.start()
    try:
        assert bot.is_ready()
        assert bot.get_guild(guild.id) is None
    finally:
        await env.shutdown()


async def test_eager_connect_handler_can_leave_guild_before_backfill():
    eager_factory = getattr(asyncio, "eager_task_factory", None)
    if eager_factory is None:
        pytest.skip("Python 3.11 has no eager task factory")
    bot = discord.Client(intents=discord.Intents(guilds=True))
    env = simcord.Env(bot)
    guild = env.create_guild("leave on connect")
    guild.create_text_channel("general")

    @bot.event
    async def on_connect() -> None:
        await (await bot.fetch_guild(guild.id)).leave()

    loop = asyncio.get_running_loop()
    original = loop.get_task_factory()
    loop.set_task_factory(eager_factory)
    try:
        await env.start()
        assert bot.get_guild(guild.id) is None
        assert bot.is_ready()
    finally:
        loop.set_task_factory(original)
        await env.shutdown()


async def test_persistent_view_survives_restart(env, channel, alice):
    result = await alice.slash(channel, "panel")
    panel = result.response.message

    # A brand-new bot instance, built from the same factory, must re-attach its
    # persistent view (registered in setup_hook) to a message it never created.
    await env.restart_bot(create_bot())

    click = await alice.click(panel, custom_id="persistent:ping")
    assert click.response.content == "pong"


async def test_restart_preserves_world(env, channel, alice):
    await alice.send(channel, "before restart")

    await env.restart_bot(create_bot())

    cached = env.bot.get_guild(env.guild.id)
    assert cached is not None and cached.get_channel(channel.id) is not None
    assert channel.history()[-1].content == "before restart"


async def test_bot_retries_requests_from_an_sdk_handle_kept_across_restart(env, channel, alice):
    old_channel = env.bot.get_channel(channel.id)
    replacement = discord.Client(
        intents=discord.Intents(guilds=True, guild_messages=True, message_content=True)
    )

    @replacement.event
    async def on_message(message: discord.Message) -> None:
        if message.content == "go":
            await old_channel.send("retried")

    await env.restart_bot(replacement)
    env.inject_error("POST", f"/channels/{channel.id}/messages", status=500)
    await alice.send(channel, "go")
    assert channel.last_message.content == "go"
    await env.advance_time(1)
    assert channel.last_message.content == "retried"


async def test_restart_preserves_errors(env, channel, alice):
    # A bug the old bot hit must not be laundered away by a restart: the
    # un-inspected error has to still be there to fail the test at teardown.
    env.inject_error("POST", "/channels/*/messages", status=503, message="boom")
    await alice.send(channel, "!ping")  # the reply fails and is captured
    assert env.errors

    before = list(env.errors)
    await env.restart_bot(create_bot())

    assert env.errors == before


async def test_restart_before_start_is_rejected():
    bot = create_bot()
    env = simcord.Env(bot)
    with pytest.raises(simcord.SetupError, match="not started"):
        await env.restart_bot()


async def test_shutdown_runs_registered_cleanup_before_operation_guard(env):
    calls: list[asyncio.Task[object] | None] = []

    async def cleanup() -> None:
        calls.append(env._operation_task)

    env._register_pre_shutdown(cleanup)
    await env.shutdown()
    await env.shutdown()

    assert calls == [None]


async def test_restart_rejects_overlapping_external_operation(env):
    release = asyncio.Event()
    started = asyncio.Event()

    async def external_operation() -> None:
        env._begin_operation("external probe")
        try:
            started.set()
            await release.wait()
        finally:
            env._end_operation()

    operation = asyncio.create_task(external_operation())
    await started.wait()
    original_bot = env.bot
    with pytest.raises(simcord.SetupError, match="overlaps active external probe"):
        await env.restart_bot(create_bot())
    assert env.bot is original_bot
    release.set()
    await operation


async def test_unknown_route_is_loud(env, channel):
    ch = env.bot.get_channel(channel.id)
    # The signal must not masquerade as a discord.HTTPException, or a bot's
    # broad `except discord.HTTPException` would silently swallow it.
    try:
        await ch.guild.integrations()
    except discord.HTTPException:
        raise AssertionError("RouteNotImplemented must not be a discord.HTTPException") from None
    except simcord.BackendError as exc:
        assert "does not implement" in str(exc)
    else:
        raise AssertionError("expected a loud RouteNotImplemented error")
