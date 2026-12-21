import asyncio
from datetime import timedelta

import discord
import pytest
from discord.ext import commands

import simcord


async def test_inject_error(env, channel, alice):
    env.inject_error("POST", "/channels/*/messages", status=503, message="boom")

    await alice.send(channel, "!ping")

    assert env.errors
    error = env.errors[-1]
    assert isinstance(error, commands.CommandInvokeError)
    assert isinstance(error.original, discord.DiscordServerError)
    assert error.original.status == 503
    assert channel.history() != []  # alice's message went through; only the reply failed

    # The fault was one-shot: the next command works.
    await alice.send(channel, "!ping")
    assert channel.last_message.content == "Pong!"


@pytest.mark.parametrize("status", [500, 502, 504, 524])
async def test_rest_retries_one_server_error_into_success(env, channel, status):
    before = env.now()
    path = f"/channels/{channel.id}/messages"
    env.inject_error("POST", path, status=status)

    message = await env.bot.get_channel(channel.id).send("retried")

    assert env.now() == before + timedelta(seconds=1)
    assert [entry.path for entry in env.http_requests if entry.path == path] == [path] * 2
    assert [entry.id for entry in channel.history()] == [message.id]


async def test_concurrent_direct_retries_share_virtual_time(env, channel):
    channel2 = env.guild.create_text_channel("other")
    for destination in (channel, channel2):
        env.inject_error("POST", f"/channels/{destination.id}/messages", status=500)
    before = env.now()

    messages = await asyncio.gather(
        env.bot.get_channel(channel.id).send("first"),
        env.bot.get_channel(channel2.id).send("second"),
    )

    assert [message.content for message in messages] == ["first", "second"]
    assert env.now() == before + timedelta(seconds=1)


async def test_direct_retry_can_outlast_concurrent_manual_advance(env, channel):
    env.inject_error("POST", f"/channels/{channel.id}/messages", status=500)
    pending = asyncio.create_task(env.bot.get_channel(channel.id).send("retried"))
    before = env.now()

    await env.advance_time(0.5)
    async with asyncio.timeout(2):
        assert (await pending).content == "retried"
    assert env.now() == before + timedelta(seconds=1)


async def test_setup_hook_can_await_sdk_retries_in_child_tasks():
    bot = discord.Client(intents=discord.Intents.none())
    env = simcord.Env(bot)
    alice = env.create_user("alice")
    bob = env.create_user("bob")
    env.inject_error("GET", f"/users/{alice.id}", status=500)
    users = []

    async def setup_hook() -> None:
        users.extend(await asyncio.gather(bot.fetch_user(alice.id), bot.fetch_user(bob.id)))

    bot.setup_hook = setup_hook
    before = env.now()
    try:
        async with asyncio.timeout(2):
            await env.start()
        assert [user.id for user in users] == [alice.id, bob.id]
        assert env.now() == before + timedelta(seconds=1)
    finally:
        await env.shutdown()


@pytest.mark.parametrize("eager", [False, True])
async def test_bot_retries_on_virtual_schedule_and_raises_after_final_backoff(env, channel, alice, eager):
    eager_factory = getattr(asyncio, "eager_task_factory", None)
    if eager and eager_factory is None:
        pytest.skip("Python 3.11 has no eager task factory")
    before = env.now()
    path = f"/channels/{channel.id}/messages"
    env.inject_error("POST", path, status=500, times=5, message="boom")

    def attempts() -> int:
        return sum(entry.method == "POST" and entry.path == path for entry in env.http_requests)

    loop = asyncio.get_running_loop()
    original = loop.get_task_factory()
    if eager:
        loop.set_task_factory(eager_factory)
    try:
        await alice.send(channel, "!ping")
    finally:
        loop.set_task_factory(original)
    assert env.now() == before
    assert attempts() == 1
    for attempt, delay in enumerate((1, 3, 5, 7), 2):
        await env.advance_time(delay)
        assert attempts() == attempt
        assert env.errors == []
    await env.advance_time(8)
    assert attempts() == 5
    assert env.errors == []
    await env.advance_time(1)
    assert env.now() == before + timedelta(seconds=25)
    assert attempts() == 5
    (error,) = env.errors
    assert isinstance(error.original, discord.DiscordServerError)
    assert error.original.status == 500
    assert error.original.text == "boom"
    assert [message.content for message in channel.history()] == ["!ping"]

    await alice.send(channel, "!ping")
    assert channel.last_message.content == "Pong!"


async def test_timed_handler_parks_during_sdk_retry(env, channel, alice):
    @env.bot.listen("on_message")
    async def timed(message: discord.Message) -> None:
        if message.content == "go":
            await asyncio.wait_for(message.channel.send("retried"), timeout=30)

    env.inject_error("POST", f"/channels/{channel.id}/messages", status=500)
    await alice.send(channel, "go")
    assert channel.last_message.content == "go"
    await env.advance_time(1)
    assert channel.last_message.content == "retried"


@pytest.mark.parametrize("times", [1, None])
async def test_webhook_retries_503_and_raises_server_error_after_exhaustion(env, channel, times):
    cached = env.bot.get_channel(channel.id)
    webhook = await cached.create_webhook(name="reports")
    path = f"/webhooks/{webhook.id}/*"
    env.inject_error("POST", path, status=503, times=times, message="unavailable")
    before = env.now()

    with env.time_context():
        if times is None:
            with pytest.raises(discord.DiscordServerError, match="unavailable") as exc:
                await webhook.send("report", wait=True)
            assert exc.value.status == 503
            assert env.now() == before + timedelta(seconds=25)
            assert channel.history() == []
        else:
            message = await webhook.send("report", wait=True)
            assert env.now() == before + timedelta(seconds=1)
            assert [entry.id for entry in channel.history()] == [message.id]

    attempts = [
        entry for entry in env.http_requests if entry.method == "POST" and entry.path.startswith(path[:-1])
    ]
    assert len(attempts) == (5 if times is None else 2)


async def test_raise_errors_groups_captured_errors(env, channel, alice):
    env.inject_error("POST", "/channels/*/messages", status=503, message="boom")
    await alice.send(channel, "!ping")  # the bot's reply fails and is captured
    assert env.errors

    with pytest.raises(ExceptionGroup) as exc_info:
        env.raise_errors()
    assert len(exc_info.value.exceptions) == len(env.errors)


async def test_raise_errors_is_a_noop_when_clean(env, channel, alice):
    await alice.send(channel, "!ping")
    env.raise_errors()  # nothing captured → does not raise


async def test_uninspected_errors_fail_at_teardown():
    from fixtures.sample_bot import create_bot

    with pytest.raises(ExceptionGroup):
        async with simcord.run(create_bot()) as env:
            guild = env.create_guild()
            channel = guild.create_text_channel("general")
            alice = guild.add_member(env.create_user("alice"))
            env.inject_error("POST", "/channels/*/messages", status=503, message="boom")
            await alice.send(channel, "!ping")  # bot's reply fails; never inspected


async def test_check_errors_opt_out():
    from fixtures.sample_bot import create_bot

    async with simcord.run(create_bot(), check_errors=False) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        env.inject_error("POST", "/channels/*/messages", status=503, message="boom")
        await alice.send(channel, "!ping")  # captured error tolerated


async def test_transcript_records_both_seams(env, channel, alice):
    await alice.send(channel, "!ping")
    text = env.transcript()
    assert "GATEWAY  MESSAGE_CREATE" in text
    assert "HTTP     POST /channels/" in text
    assert "Pong!" in text


async def test_unimplemented_route_attaches_parity_note(env, channel):
    ch = env.bot.get_channel(channel.id)
    with pytest.raises(simcord.BackendError) as exc_info:
        await ch.guild.integrations()
    notes = getattr(exc_info.value, "__notes__", [])
    assert any("parity matrix" in note for note in notes)


async def test_http_requests_records_bot_calls(env, channel, alice):
    await alice.send(channel, "!ping")
    sends = [
        (entry.method, entry.path)
        for entry in env.http_requests
        if entry.method == "POST" and entry.path.endswith("/messages")
    ]
    assert sends, env.http_requests


async def test_removed_http_log_property_raises_attribute_error(env):
    with pytest.raises(AttributeError):
        env.http_log  # noqa: B018 - deliberate removed-attribute access


async def test_embed_limits_enforced(env, channel):
    cached = env.bot.get_channel(channel.id)
    import pytest

    embed = discord.Embed(title="x" * 256, description="y" * 4096)
    embed.add_field(name="a" * 256, value="b" * 1024)
    embed.add_field(name="c" * 256, value="d" * 1024)
    with pytest.raises(discord.HTTPException) as exc_info:
        await cached.send(embed=embed)
    assert exc_info.value.code == 50035
