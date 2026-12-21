import asyncio
from datetime import timedelta

import aiohttp
import discord
import pytest

import simcord


@pytest.fixture(params=[False, True], ids=["client", "sharded"])
def outage_bot(request):
    intents = discord.Intents(guilds=True, members=True, guild_messages=True, dm_messages=True)
    if request.param:
        return discord.AutoShardedClient(intents=intents, shard_count=2)
    return discord.Client(intents=intents)


async def test_delivery_pauses_only_for_unavailable_guild(outage_bot):
    bot = outage_bot
    paused = set()

    @bot.event
    async def on_guild_unavailable(guild):
        paused.add(guild.id)

    @bot.event
    async def on_guild_available(guild):
        paused.remove(guild.id)

    async with simcord.run(bot) as env:
        shard = int(isinstance(bot, discord.AutoShardedClient))
        first = env.create_guild("First", shard_id=shard)
        second = env.create_guild("Second", shard_id=shard)
        destinations = [guild.create_text_channel("alerts") for guild in (first, second)]
        cached = bot.get_guild(first.id)

        async def deliver():
            for handle in destinations:
                channel = bot.get_channel(handle.id)
                if channel.guild.id not in paused:
                    await channel.send("alert")

        def posts_since(start):
            return [r.path for r in env.http_requests[start:] if r.method == "POST"]

        paths = [f"/channels/{channel.id}/messages" for channel in destinations]
        start = len(env.http_requests)
        await first.set_unavailable()
        await first.set_unavailable()  # No second transition.
        assert paused == {first.id}
        assert first.unavailable and cached.unavailable
        assert bot.get_guild(first.id) is cached
        await deliver()
        assert posts_since(start) == paths[1:]

        start = len(env.http_requests)
        await first.set_available()
        await first.set_available()
        assert paused == set()
        assert not first.unavailable and not cached.unavailable
        assert bot.get_guild(first.id) is cached
        await deliver()
        assert posts_since(start) == paths
        assert [[m.content for m in channel.history()] for channel in destinations] == [
            ["alert"],
            ["alert", "alert"],
        ]


async def test_member_query_already_in_flight_is_delivered_before_outage(outage_bot):
    async with simcord.run(outage_bot) as env:
        guild = env.create_guild()
        member = guild.add_member(env.create_user("Query target"))
        await env.settle()
        cached = env.bot.get_guild(guild.id)
        start = len(env.transcript().splitlines())

        query = asyncio.create_task(cached.query_members(query="Query"))
        await guild.set_unavailable()
        assert [m.id for m in await query] == [member.id]
        events = [line.split()[1] for line in env.transcript().splitlines()[start:]]
        assert events == ["GUILD_MEMBERS_CHUNK", "GUILD_DELETE"]


@pytest.mark.parametrize("allow_requests", [False, True])
async def test_start_and_restart_with_unavailable_stub_then_chunk_on_recovery(outage_bot, allow_requests):
    bot = outage_bot
    observations = []

    @bot.event
    async def on_guild_unavailable(guild):
        observations.append(("down", guild.id, bool(guild.channels), bool(guild.members)))

    @bot.event
    async def on_guild_available(guild):
        observations.append(("up", guild.id, guild.chunked, {m.id for m in guild.members}))

    @bot.event
    async def on_ready():
        observations.append(("ready",))

    env = simcord.Env(bot)
    shard = int(isinstance(bot, discord.AutoShardedClient))
    down = env.create_guild("Down", shard_id=shard, unavailable=True, allow_requests=allow_requests)
    channel = down.create_text_channel("alerts")
    alice = down.add_member(env.create_user("Alice"))
    healthy = env.create_guild("Healthy", shard_id=shard)
    await env.start()
    try:
        for restart in (False, True):
            if restart:
                observations.clear()
                await env.restart_bot()
            assert observations == [
                ("down", down.id, False, False),
                ("up", healthy.id, True, set(healthy.member_ids())),
                ("ready",),
            ]
            cached = bot.get_guild(down.id)
            assert cached.unavailable
            assert cached.get_channel(channel.id) is None
            assert down.unavailable
            if allow_requests:
                assert (await bot.fetch_channel(channel.id)).id == channel.id
            else:
                with pytest.raises(simcord.UnavailableGuildRequest):
                    await bot.fetch_channel(channel.id)
        with pytest.raises(simcord.UnavailableGuildRequest, match="REQUEST_GUILD_MEMBERS") as blocked:
            await cached.chunk()
        assert "allow_requests" not in str(blocked.value)
        assert "inject_error" not in str(blocked.value)
        with pytest.raises(simcord.UnavailableGuildRequest, match="REQUEST_GUILD_MEMBERS"):
            await cached.query_members(query="Ali")
        await down.set_available()
        assert observations[-1] == ("up", down.id, True, set(down.member_ids()))
        assert bot.get_guild(down.id) is cached
        assert cached.get_channel(channel.id) is not None
        assert cached.get_member(alice.id) is not None
        assert [m.id for m in await cached.query_members(query="Ali")] == [alice.id]
    finally:
        await env.shutdown()


async def test_outage_drains_new_guild_join_and_recovery_only_sends_current_state(outage_bot):
    bot = outage_bot
    seen = []

    @bot.event
    async def on_guild_join(guild):
        seen.append(("join", guild.unavailable, guild.chunked))

    @bot.event
    async def on_guild_unavailable(guild):
        seen.append(("down", guild.unavailable))

    @bot.event
    async def on_guild_available(guild):
        seen.append(("up", guild.unavailable, guild.chunked))

    @bot.event
    async def on_guild_channel_create(channel):
        seen.append(("channel", channel.id))

    async with simcord.run(bot) as env:
        with pytest.raises(simcord.SetupError, match="set_unavailable"):
            env.create_guild(unavailable=True)
        guild = env.create_guild()
        await guild.set_unavailable()  # No intervening settle after synchronous creation.
        assert seen == [("join", False, True), ("down", True)]
        channel = guild.create_text_channel("created while down")
        member = guild.add_member(env.create_user("Joined during outage"))
        await env.settle()
        cached = bot.get_guild(guild.id)
        assert cached.get_channel(channel.id) is None
        assert cached.get_member(member.id) is None
        drops = [line for line in env.transcript().splitlines() if line.startswith("DROPPED")]
        assert any("CHANNEL_CREATE" in line and f"guild {guild.id} is unavailable" in line for line in drops)
        await guild.set_available()
        assert seen == [("join", False, True), ("down", True), ("up", False, True)]
        assert cached.get_channel(channel.id).name == channel.name
        assert cached.get_member(member.id).name == member.name


async def test_reidentify_during_outage_and_remove_without_recovery():
    bot = discord.AutoShardedClient(intents=discord.Intents(guilds=True), shard_count=2)
    events = []

    @bot.event
    async def on_guild_unavailable(guild):
        events.append(("down", guild.id, guild.shard_id))

    @bot.event
    async def on_guild_available(guild):
        events.append(("up", guild.id, guild.shard_id))

    @bot.event
    async def on_guild_remove(guild):
        events.append(("removed", guild.id, guild.shard_id))

    async with simcord.run(bot) as env:
        unrelated = env.create_guild("Unrelated", shard_id=0)
        guild = env.create_guild(shard_id=1)
        channel = guild.create_text_channel("alerts")
        shard = bot.get_shard(1)
        await shard.disconnect()
        await guild.set_unavailable(allow_requests=True)
        assert events == []
        await shard.connect()
        await env.settle()
        assert events == [("down", guild.id, 1)]
        assert bot.get_guild(guild.id).unavailable
        assert bot.get_channel(channel.id) is None
        assert not bot.get_guild(unrelated.id).unavailable
        assert (await bot.fetch_channel(channel.id)).id == channel.id

        await guild.set_unavailable()
        assert events == [("down", guild.id, 1)]

        with pytest.raises(simcord.UnavailableGuildRequest):
            await bot.get_guild(guild.id).leave()
        await guild.remove_bot()
        assert events == [("down", guild.id, 1), ("removed", guild.id, 1)]
        assert bot.get_guild(guild.id) is None
        with pytest.raises(simcord.SetupError, match="removed"):
            await guild.set_available()
        await shard.disconnect()
        await shard.connect()
        await env.settle()
        assert bot.get_guild(guild.id) is None


@pytest.mark.parametrize("allow_requests", [False, True])
async def test_outage_rejects_humans_but_not_dms(env, channel, alice, allow_requests):
    hook = env.guild.create_webhook(channel)
    voice = env.guild.create_voice_channel("voice")
    await alice.join_voice(voice)
    message = await alice.send(channel, "before outage")
    other = env.create_guild("Other")
    recipient = other.add_member(alice.user)
    destination = other.create_text_channel("destination")

    await env.guild.set_unavailable(allow_requests=allow_requests)
    with pytest.raises(simcord.SetupError, match="unavailable"):
        await alice.send(channel, "rejected")
    with pytest.raises(simcord.SetupError, match="unavailable"):
        await alice.edit(message, "rejected")
    with pytest.raises(simcord.SetupError, match="unavailable"):
        await alice.leave_voice()
    with pytest.raises(simcord.SetupError, match="unavailable"):
        await alice.slash(channel, "ping")
    with pytest.raises(simcord.SetupError, match="unavailable"):
        await recipient.forward(message, destination)
    with pytest.raises(simcord.SetupError, match="unavailable"):
        await hook.send("rejected")
    assert [m.content for m in channel.history()] == ["before outage"]
    assert destination.history() == []
    assert env.guild.voice_states()[alice.id].channel_id == voice.id
    assert (await alice.send_dm("still here")).content == "still here"


async def test_gateway_only_outage_exposes_webhook_delivery_and_keeps_rest_changes(env, channel):
    affected = env.bot.get_channel(channel.id)
    original_name = affected.name
    webhook = await affected.create_webhook(name="Alerts")
    guild = env.guild
    await guild.set_unavailable(allow_requests=True)
    start = len(env.http_requests)

    # A delivery job that ignores on_guild_unavailable still sends successfully.
    assert (await webhook.send("alert", wait=True)).content == "alert"
    assert [(r.method, r.path) for r in env.http_requests[start:]] == [
        ("POST", f"/webhooks/{webhook.id}/{webhook.token}")
    ]

    # A webhook-only fault leaves REST writes alone.
    env.inject_error("POST", "/webhooks/*", guild=guild, status=403)
    with pytest.raises(discord.Forbidden):
        await webhook.send("blocked by fault", wait=True)
    await affected.edit(name="renamed while down")
    await env.settle()
    assert env.bot.get_channel(channel.id).name == original_name

    # Read-only for this route: the write fault does not affect the read.
    env.inject_error("PATCH", "/channels/*", guild=guild, status=503)
    with pytest.raises(discord.DiscordServerError):
        await affected.edit(name="blocked rename")
    assert (await env.bot.fetch_channel(channel.id)).name == "renamed while down"

    await guild.set_available()
    assert env.bot.get_channel(channel.id).name == "renamed while down"
    await guild.set_unavailable()
    with pytest.raises(simcord.UnavailableGuildRequest):
        await env.bot.fetch_channel(channel.id)


@pytest.mark.parametrize("use_client", [True, False], ids=["client", "session"])
async def test_webhook_from_url_during_startup_outage_and_after_recovery(use_client):
    bot = discord.Client(intents=discord.Intents.default())
    env = simcord.Env(bot)
    guild = env.create_guild(unavailable=True)
    channel = guild.create_text_channel("alerts")
    handle = guild.create_webhook(channel)
    subscription = handle.url

    async with aiohttp.ClientSession() as session:
        await env.start()
        try:
            webhook = (
                discord.Webhook.from_url(subscription, client=bot)
                if use_client
                else discord.Webhook.from_url(subscription, session=session)
            )
            assert len(webhook.token) == 68
            with env.time_context():
                with pytest.raises(simcord.UnavailableGuildRequest, match="allow_requests=True") as blocked:
                    await webhook.send("blocked by outage", wait=True)
                assert "env.inject_error(..., guild=...)" in str(blocked.value)

                env.inject_error("POST", "/webhooks/*", guild=guild, status=503, times=None)
                with pytest.raises(discord.DiscordServerError) as fault:
                    await webhook.send("blocked by fault", wait=True)
                assert fault.value.status == 503
                assert channel.history() == []

                env.clear_injected_errors(guild=guild)
                await guild.set_available()
                message = await webhook.send("recovered", wait=True)
                assert message.webhook_id == handle.id
                assert [entry.content for entry in channel.history()] == ["recovered"]
        finally:
            await env.shutdown()


async def test_clear_injected_errors_preserves_other_faults_until_global_clear(env, channel):
    other = env.create_guild()
    other_channel = other.create_text_channel("alerts")
    first = env.bot.get_channel(channel.id)
    second = env.bot.get_channel(other_channel.id)
    env.inject_error("POST", "/channels/*/messages", guild=env.guild, status=403, times=None)
    env.inject_error("POST", "/channels/*/messages", guild=other, status=403, times=None)
    env.inject_error("GET", "/channels/*", status=403, times=None)

    env.clear_injected_errors(guild=env.guild.id)
    assert (await first.send("first")).content == "first"
    with pytest.raises(discord.Forbidden):
        await second.send("still blocked")
    with pytest.raises(discord.Forbidden):
        await env.bot.fetch_channel(channel.id)

    env.clear_injected_errors()
    assert (await second.send("second")).content == "second"
    assert (await env.bot.fetch_channel(channel.id)).id == channel.id


async def test_allow_requests_can_be_enabled_without_repeating_outage_event(env, channel):
    await env.guild.set_unavailable()
    with pytest.raises(simcord.UnavailableGuildRequest):
        await env.bot.fetch_channel(channel.id)

    await env.guild.set_unavailable(allow_requests=True)
    assert (await env.bot.fetch_channel(channel.id)).id == channel.id
    events = [line.split()[:2] for line in env.transcript().splitlines()]
    assert events.count(["GATEWAY", "GUILD_DELETE"]) == 1


async def test_allow_requests_validates_test_setup(env):
    with pytest.raises(simcord.SetupError, match="requires unavailable=True"):
        env.create_guild(allow_requests=True)
    with pytest.raises(simcord.SetupError, match="allow_requests must be a boolean"):
        env.create_guild(allow_requests="yes")
    with pytest.raises(simcord.SetupError, match="allow_requests must be a boolean"):
        await env.guild.set_unavailable(allow_requests="yes")


async def test_guild_scoped_faults_precede_loud_default_for_rest_and_sdk_webhooks(env, channel):
    affected = env.bot.get_channel(channel.id)
    healthy_guild = env.create_guild("Healthy")
    healthy = env.bot.get_channel(healthy_guild.create_text_channel("alerts").id)
    webhook = await affected.create_webhook(name="Outage")
    healthy_webhook = await healthy.create_webhook(name="Healthy")
    invite = await affected.create_invite()
    stage = env.bot.get_channel(env.guild.create_stage_channel("Stage").id)
    news = env.bot.get_channel(healthy_guild.create_news_channel("News").id)
    thread = await affected.create_thread(name="Thread")
    original = await affected.send("Original")
    history = [message.id for message in channel.history()]
    await env.guild.set_unavailable()

    env.inject_error("POST", "/channels/*/messages", guild=env.guild, status=503)
    assert (await healthy.send("unaffected")).content == "unaffected"
    with pytest.raises(discord.DiscordServerError) as fault:
        await affected.send("injected")
    assert fault.value.status == 503
    with pytest.raises(simcord.UnavailableGuildRequest) as loud:
        await affected.send("no outcome declared")
    assert loud.value.guild_id == env.guild.id
    assert not isinstance(loud.value, discord.HTTPException)

    blocked_requests = (
        lambda: env.bot.fetch_channel(thread.id),
        lambda: env.bot.fetch_invite(invite.code),
        lambda: env.bot.fetch_webhook(webhook.id),
        lambda: env.bot.tree.fetch_commands(guild=discord.Object(env.guild.id)),
        lambda: stage.create_instance(topic="No show"),
        lambda: news.follow(destination=affected),
        lambda: original.forward(healthy),
        lambda: webhook.send("no outcome declared", wait=True),
    )
    for request in blocked_requests:
        with pytest.raises(simcord.UnavailableGuildRequest) as blocked:
            await request()
        assert blocked.value.guild_id == env.guild.id
    assert await env.bot.tree.fetch_commands()  # Global commands do not belong to a guild.

    env.inject_error("POST", "/webhooks/*", guild=env.guild.id, status=503, times=5)
    with env.time_context():
        assert (await healthy_webhook.send("unaffected", wait=True)).content == "unaffected"
        start = env.now()
        with pytest.raises(discord.DiscordServerError) as fault:
            await webhook.send("injected", wait=True)
        assert fault.value.status == 503
        assert env.now() == start + timedelta(seconds=25)
    assert [message.id for message in channel.history()] == history
    await env.guild.set_available()
    assert (await webhook.send("recovered", wait=True)).content == "recovered"


async def test_external_sticker_is_owned_by_its_source_guild(env, channel):
    source = env.create_guild("Sticker source")
    sticker_id = source.create_sticker("wave").id
    sticker = await env.bot.get_guild(source.id).fetch_sticker(sticker_id)
    destination = env.bot.get_channel(channel.id)

    await env.guild.set_unavailable(allow_requests=True)
    await source.set_unavailable()
    env.inject_error("POST", "/channels/*/messages", guild=source, status=503)
    with pytest.raises(discord.DiscordServerError):
        await destination.send(stickers=[sticker])
    with pytest.raises(simcord.UnavailableGuildRequest) as blocked:
        await destination.send(stickers=[sticker])
    assert blocked.value.guild_id == source.id
    assert channel.history() == []
    await source.set_unavailable(allow_requests=True)
    assert (await destination.send(stickers=[sticker])).stickers[0].id == sticker_id

    await env.guild.set_unavailable()
    with pytest.raises(simcord.UnavailableGuildRequest) as blocked:
        await destination.send(stickers=[sticker])
    assert blocked.value.guild_id == env.guild.id
    await env.guild.set_available()
    assert (await destination.send(stickers=[sticker])).stickers[0].id == sticker_id


async def test_guild_scoped_fault_does_not_hide_unimplemented_route(env):
    guild = env.bot.get_guild(env.guild.id)
    env.inject_error("PATCH", "/guilds/*/widget", guild=env.guild, status=403)
    with pytest.raises(simcord.RouteNotImplemented):
        await guild.edit_widget(enabled=True)
    env.inject_error("PATCH", "/guilds/*/widget", status=403)
    with pytest.raises(discord.Forbidden):
        await guild.edit_widget(enabled=True)


async def test_interaction_callback_and_followup_in_flight_follow_guild_outage(env, channel, alice):
    captured = []

    @env.bot.tree.command(name="delivery")
    async def delivery(interaction: discord.Interaction):
        captured.append(interaction)

    await env.bot.tree.sync()
    await alice.slash(channel, "delivery")
    awaiting_response = captured[-1]
    await alice.slash(channel, "delivery")
    deferred = captured[-1]
    await deferred.response.defer(thinking=True)
    await env.guild.set_unavailable()

    with pytest.raises(simcord.UnavailableGuildRequest):
        await awaiting_response.response.send_message("blocked response")
    with pytest.raises(simcord.UnavailableGuildRequest):
        await deferred.followup.send("blocked followup", wait=True)
    await env.guild.set_unavailable(allow_requests=True)
    env.inject_error("POST", "/interactions/*/callback", guild=env.guild, status=403)
    with pytest.raises(discord.Forbidden):
        await awaiting_response.response.send_message("injected fault")

    await awaiting_response.response.send_message("response during outage")
    response = await awaiting_response.original_response()
    assert response.content == "response during outage"
    followup = await deferred.followup.send("followup during outage", wait=True)
    assert followup.content == "followup during outage"
