import discord
import pytest
from discord.http import Route

from simcord.http.router import UnsupportedField


async def test_bot_creates_text_channel_at_runtime(env):
    guild = env.bot.get_guild(env.guild.id)
    created = await guild.create_text_channel("runtime", topic="hello")
    await env.settle()

    cached = env.bot.get_channel(created.id)
    assert cached is not None and cached.topic == "hello"
    creates = [e for e in env.guild.audit_log() if e.action_type == 10]  # CHANNEL_CREATE
    assert creates and creates[-1].target_id == created.id


async def test_bot_creates_voice_channel_at_runtime(env):
    guild = env.bot.get_guild(env.guild.id)
    vc = await guild.create_voice_channel("Voice", bitrate=32000, user_limit=5)
    await env.settle()

    cached = env.bot.get_channel(vc.id)
    assert isinstance(cached, discord.VoiceChannel)
    assert cached.bitrate == 32000 and cached.user_limit == 5


async def test_fetch_guild_channels(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    fetched = await guild.fetch_channels()
    assert channel.id in {c.id for c in fetched}


async def test_create_channel_requires_manage_channels(env):
    guild = env.bot.get_guild(env.guild.id)
    mask = ~discord.Permissions(manage_channels=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask

    with pytest.raises(discord.Forbidden) as exc_info:
        await guild.create_text_channel("nope")
    assert exc_info.value.code == 50013


async def test_dm_round_trip(env, channel, alice):
    await alice.send(channel, "!dmme")

    dm_history = alice.user.dm_channel.history()
    assert dm_history[-1].content == "Here's your DM"
    assert dm_history[-1].author == env.bot.user


async def test_user_can_dm_the_bot(env, alice):
    received = []

    @env.bot.listen()
    async def on_message(message: discord.Message) -> None:
        if message.guild is None and not message.author.bot:
            received.append(message.content)

    await alice.send_dm("hello bot")
    assert received == ["hello bot"]


async def test_pins(env, channel, alice):
    await alice.send(channel, "!pinit")

    pinned = channel.pinned_messages()
    assert len(pinned) == 1 and pinned[0].content == "pin me"
    cached = env.bot.get_channel(channel.id)
    fetched = [m async for m in cached.pins()]
    assert [m.content for m in fetched] == ["pin me"]


async def test_reactions(env, channel, alice):
    message = await alice.send(channel, "hello")
    await alice.react(message, "👋")

    assert channel.last_message.content == "alice waved!"

    cached = await env.bot.get_channel(channel.id).fetch_message(message.id)
    assert [str(r.emoji) for r in cached.reactions] == ["👋"]


async def test_threads(env, channel, alice):
    await alice.send(channel, "!thread")

    threads = channel.threads
    assert len(threads) == 1 and threads[0].name == "discussion"
    assert threads[0].history()[-1].content == "Let's talk here"

    cached_thread = env.bot.get_channel(threads[0].id)
    assert isinstance(cached_thread, discord.Thread)
    assert cached_thread.parent_id == channel.id


async def test_channel_edit_and_delete(env, channel):
    cached = env.bot.get_channel(channel.id)
    await cached.edit(topic="new topic")
    await env.settle()
    assert env.bot.get_channel(channel.id).topic == "new topic"

    await cached.delete()
    await env.settle()
    assert env.bot.get_channel(channel.id) is None


async def test_attachments(env, channel, alice):
    message = await alice.send(channel, "see file", attachments=[("notes.txt", b"hello world")])

    cached = await env.bot.get_channel(channel.id).fetch_message(message.id)
    assert cached.attachments[0].filename == "notes.txt"
    assert await cached.attachments[0].read() == b"hello world"


async def test_webhook_create_and_execute(env, channel):
    cached = env.bot.get_channel(channel.id)
    webhook = await cached.create_webhook(name="Announcer")
    await webhook.send("Webhook says hi", wait=True)

    last = channel.last_message
    assert last.content == "Webhook says hi"
    assert last.author.id != env.bot.user.id  # authored by the webhook's synthetic user


async def test_webhook_username_override_is_modelled(env, channel):
    """``Webhook.send(username=...)`` posts under that per-message display name.

    The override is modelled, not silently dropped: the stored message's author
    reports the chosen name. ``avatar_url`` rides along and is accepted (simcord
    models no avatars, so it has nothing to apply, but it must not fail loudly).
    """
    cached = env.bot.get_channel(channel.id)
    webhook = await cached.create_webhook(name="Announcer")
    await webhook.send("hi", username="Custom Name", avatar_url="https://example.com/a.png", wait=True)

    last = channel.last_message
    assert last.author.name == "Custom Name"


async def test_webhook_fetch_edit_delete(env, channel):
    cached = env.bot.get_channel(channel.id)
    webhook = await cached.create_webhook(name="Announcer")
    await env.settle()

    fetched = await env.bot.fetch_webhook(webhook.id)
    assert fetched.name == "Announcer"

    await webhook.edit(name="Renamed")
    assert (await env.bot.fetch_webhook(webhook.id)).name == "Renamed"

    await webhook.delete()
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_webhook(webhook.id)


async def test_webhook_fetch_with_token(env, channel):
    cached = env.bot.get_channel(channel.id)
    created = await cached.create_webhook(name="Announcer")

    # A token-only webhook (no bot auth) authenticates by its token.
    partial = discord.Webhook.partial(created.id, created.token, client=env.bot)
    fetched = await partial.fetch()
    assert fetched.name == "Announcer"
    # Only bot-authenticated requests say who created the webhook.
    assert (await created.fetch()).user == env.bot.user
    by_token = await partial.fetch(prefer_auth=False)
    renamed = await partial.edit(name="Herald", prefer_auth=False)
    assert (by_token.user, renamed.user, renamed.name) == (None, None, "Herald")


async def test_webhook_token_edit_and_delete(env, channel):
    cached = env.bot.get_channel(channel.id)
    created = await cached.create_webhook(name="Announcer")

    # Token-scoped edit/delete (no bot auth) goes through the by-token routes.
    partial = discord.Webhook.partial(created.id, created.token, client=env.bot)
    await partial.edit(name="TokenRenamed")
    assert env.backend.get_webhook(created.id).name == "TokenRenamed"

    await partial.delete()
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_webhook(created.id)


async def test_channel_webhooks_listing(env, channel):
    cached = env.bot.get_channel(channel.id)
    await cached.create_webhook(name="Announcer")
    hooks = await cached.webhooks()
    assert [h.name for h in hooks] == ["Announcer"]


async def test_guild_webhooks_listing(env, channel):
    cached = env.bot.get_channel(channel.id)
    await cached.create_webhook(name="Announcer")
    guild = env.bot.get_guild(env.guild.id)

    hooks = await guild.webhooks()
    assert [h.name for h in hooks] == ["Announcer"]


async def test_webhook_edit_requires_manage_webhooks(env, channel):
    cached = env.bot.get_channel(channel.id)
    webhook = await cached.create_webhook(name="Announcer")
    mask = ~discord.Permissions(manage_webhooks=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask

    with pytest.raises(discord.Forbidden) as exc_info:
        await webhook.edit(name="Renamed")
    assert exc_info.value.code == 50013


def _revoke_guild_permissions(env, **bits: bool) -> None:
    mask = discord.Permissions(**bits).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= ~mask


async def test_overwrite_authority_across_create_edit_put_and_delete(env, channel):
    """S06: shared overwrite checks across channel create, edit, put, and delete."""
    from simcord.backend.models import Overwrite
    from simcord.enums import OverwriteType

    guild = env.bot.get_guild(env.guild.id)
    ch = env.bot.get_channel(channel.id)

    # Non-admin bot cannot set MANAGE_ROLES inside an overwrite.
    with pytest.raises(discord.Forbidden) as exc:
        await ch.set_permissions(guild.default_role, manage_roles=True)
    assert exc.value.code == 50013

    # Revoking ban_members prevents granting or denying it on create, edit, and put.
    _revoke_guild_permissions(env, ban_members=True)
    with pytest.raises(discord.Forbidden) as exc:
        await guild.create_text_channel(
            "no-ban", overwrites={guild.default_role: discord.PermissionOverwrite(ban_members=True)}
        )
    assert exc.value.code == 50013
    with pytest.raises(discord.Forbidden) as exc:
        await ch.set_permissions(guild.default_role, ban_members=True)
    assert exc.value.code == 50013
    with pytest.raises(discord.Forbidden) as exc:
        await ch.edit(overwrites={guild.default_role: discord.PermissionOverwrite(ban_members=False)})
    assert exc.value.code == 50013

    # Exception: a MANAGE_ROLES allow overwrite on the channel allows granting bits lacked at guild level.
    env.backend.set_overwrite(
        ch.id,
        Overwrite(
            target_id=env.bot.user.id,
            type=OverwriteType.MEMBER,
            allow=discord.Permissions(manage_roles=True).value,
            deny=0,
        ),
    )
    await ch.set_permissions(guild.default_role, ban_members=True, manage_roles=True)
    await ch.set_permissions(guild.default_role, overwrite=None)

    # Without MANAGE_ROLES, replacing or deleting overwrites fails with 50013.
    env.backend.delete_overwrite(ch.id, env.bot.user.id)
    _revoke_guild_permissions(env, manage_roles=True)
    with pytest.raises(discord.Forbidden) as exc:
        await ch.edit(overwrites={guild.default_role: discord.PermissionOverwrite(send_messages=False)})
    assert exc.value.code == 50013
    with pytest.raises(discord.Forbidden) as exc:
        await ch.set_permissions(guild.default_role, overwrite=None)
    assert exc.value.code == 50013

    # Administrator bypasses all overwrite restrictions, including MANAGE_ROLES overwrites.
    admin_role = env.guild.create_role("Admin", permissions=discord.Permissions(administrator=True))
    env.backend.edit_member(
        env.guild.id,
        env.bot.user.id,
        {"role_ids": [*env.backend.get_guild(env.guild.id).members[env.bot.user.id].role_ids, admin_role.id]},
    )
    await ch.set_permissions(guild.default_role, manage_roles=True, ban_members=True)


async def test_category_permissions_count_for_editing_but_not_creating(env):
    """S06: creation counts guild permissions only; an existing channel also counts its category."""
    guild = env.bot.get_guild(env.guild.id)
    category = await guild.create_category(
        "staff", overwrites={guild.me: discord.PermissionOverwrite(ban_members=True)}
    )
    child = await guild.create_text_channel("child", category=category, overwrites={})
    _revoke_guild_permissions(env, ban_members=True)
    wanted = {guild.default_role: discord.PermissionOverwrite(ban_members=False)}

    with pytest.raises(discord.Forbidden):
        await guild.create_text_channel("other", category=category, overwrites=wanted)
    assert [c.name for c in category.channels] == ["child"]
    await child.edit(overwrites=wanted)


async def test_channel_move_sync_permissions_limits_and_atomicity(env, channel):
    """S07: lock_permissions syncing, destination/source checks, 40009, and batch atomicity."""
    from discord.http import Route

    guild = env.bot.get_guild(env.guild.id)
    ch = env.bot.get_channel(channel.id)

    # Moving into a category with sync_permissions copies the category's overwrites.
    quiet = await guild.create_category(
        "quiet", overwrites={guild.default_role: discord.PermissionOverwrite(send_messages=False)}
    )
    await env.settle()
    await ch.move(category=quiet, end=True, sync_permissions=True)
    moved = await env.bot.fetch_channel(ch.id)
    assert moved.category_id == quiet.id
    assert moved.overwrites_for(guild.default_role).send_messages is False

    # Two channels changing parent_id in one request fails with 400 / 40009 and mutates neither.
    other_cat = await guild.create_category("other")
    a = await guild.create_text_channel("a")
    b = await guild.create_text_channel("b")
    await env.settle()
    with pytest.raises(discord.HTTPException) as exc:
        await env.bot.http.request(
            Route("PATCH", "/guilds/{guild_id}/channels", guild_id=guild.id),
            json=[
                {"id": str(a.id), "parent_id": str(other_cat.id)},
                {"id": str(b.id), "parent_id": str(other_cat.id)},
            ],
        )
    assert (exc.value.status, exc.value.code) == (400, 40009)
    assert env.backend.get_channel(a.id).parent_id is None
    assert env.backend.get_channel(b.id).parent_id is None

    # Destination denying manage_channels rejects with 403 / 50001 and writes nothing in the batch.
    protected = await guild.create_category(
        "protected", overwrites={guild.me: discord.PermissionOverwrite(manage_channels=False)}
    )
    await env.settle()
    orig_pos = env.backend.get_channel(a.id).position
    before_updates = sum(
        kind == "GATEWAY" and name == "CHANNEL_UPDATE" for kind, name, _ in env.backend.transcript
    )
    with pytest.raises(discord.Forbidden) as exc:
        await env.bot.http.request(
            Route("PATCH", "/guilds/{guild_id}/channels", guild_id=guild.id),
            json=[
                {"id": str(a.id), "position": 99},
                {"id": str(b.id), "parent_id": str(protected.id), "position": 0},
            ],
        )
    assert exc.value.code == 50001
    assert env.backend.get_channel(a.id).position == orig_pos
    assert env.backend.get_channel(b.id).parent_id is None
    after_updates = sum(
        kind == "GATEWAY" and name == "CHANNEL_UPDATE" for kind, name, _ in env.backend.transcript
    )
    assert after_updates == before_updates

    # Position-only entry does NOT require view_channel on the channel being reordered.
    hidden = env.guild.create_text_channel(
        "hidden", overwrites={guild.default_role: discord.PermissionOverwrite(view_channel=False)}
    )
    await env.bot.http.request(
        Route("PATCH", "/guilds/{guild_id}/channels", guild_id=guild.id),
        json=[{"id": str(hidden.id), "position": 0}],
    )
    assert env.backend.get_channel(hidden.id).position == 0

    # Moving a hidden channel across categories DOES fail with 403 / 50001.
    with pytest.raises(discord.Forbidden) as exc:
        await env.bot.http.request(
            Route("PATCH", "/guilds/{guild_id}/channels", guild_id=guild.id),
            json=[{"id": str(hidden.id), "parent_id": str(other_cat.id)}],
        )
    assert exc.value.code == 50001

    # lock_permissions=True requires manage_roles.
    _revoke_guild_permissions(env, manage_roles=True)
    with pytest.raises(discord.Forbidden) as exc:
        await env.bot.http.request(
            Route("PATCH", "/guilds/{guild_id}/channels", guild_id=guild.id),
            json=[{"id": str(a.id), "parent_id": str(other_cat.id), "lock_permissions": True}],
        )
    assert exc.value.code == 50013
    assert env.backend.get_channel(a.id).parent_id is None


async def test_category_deletion_detaches_children_and_keeps_overwrites(env):
    """S08: deleting a category clears child parent_id, fires CHANNEL_UPDATE, and keeps overwrites."""
    role = env.guild.create_role("Restricted")
    cat = env.guild.create_category("parent")
    child = env.guild.create_text_channel(
        "child",
        category=cat,
        overwrites={role: discord.PermissionOverwrite(send_messages=False)},
    )
    sibling = env.guild.create_text_channel("sibling")
    await env.settle()

    observed: list[tuple[str, int, int | None]] = []

    @env.bot.listen()
    async def on_guild_channel_update(before, after):
        observed.append(("update", after.id, after.category_id))

    @env.bot.listen()
    async def on_guild_channel_delete(deleted):
        cached_child = env.bot.get_channel(child.id)
        observed.append(("delete", deleted.id, cached_child.category_id if cached_child else -1))

    await env.bot.get_channel(cat.id).delete()
    await env.settle()

    fetched = await env.bot.fetch_channel(child.id)
    assert fetched.category_id is None
    assert fetched.overwrites_for(env.bot.get_guild(env.guild.id).get_role(role.id)).send_messages is False
    assert observed == [("update", child.id, None), ("delete", cat.id, None)]
    # Unrelated sibling receives no spurious update.
    assert env.bot.get_channel(sibling.id).category_id is None


async def test_parent_channel_deletion_evicts_threads_and_scheduled_events(env, channel):
    """S09: deleting a parent evicts threads and scheduled events across cache, REST, and restart."""
    from datetime import timedelta

    from discord.ext import commands

    thread = await env.bot.get_channel(channel.id).create_thread(
        name="child", type=discord.ChannelType.public_thread
    )
    vc = env.guild.create_voice_channel("vc")
    event = env.guild.create_scheduled_event(
        "chat", channel=vc, start_time=(env.now() + timedelta(hours=1)).isoformat()
    )
    await env.settle()

    thread_deletes: list[int] = []
    event_deletes: list[int] = []

    @env.bot.listen()
    async def on_thread_delete(t):
        thread_deletes.append(t.id)

    @env.bot.listen()
    async def on_scheduled_event_delete(e):
        event_deletes.append(e.id)

    await env.bot.get_channel(channel.id).delete()
    await env.bot.get_channel(vc.id).delete()
    await env.settle()

    # discord.py dispatches each delete once from CHANNEL_DELETE; no duplicates.
    assert thread_deletes == [thread.id]
    assert event_deletes == [event.id]
    assert env.bot.get_channel(thread.id) is None
    assert env.bot.get_guild(env.guild.id).get_scheduled_event(event.id) is None

    fresh = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    await env.restart_bot(fresh)
    guild = env.bot.get_guild(env.guild.id)
    assert thread.id not in env.backend.channels
    assert list(guild.scheduled_events) == []
    assert list(guild.threads) == []


async def test_typing_reports_the_virtual_time(env, channel, alice):
    async with env.bot.get_channel(channel.id).typing():
        pass
    await env.advance_time(90)
    await alice.typing(channel)
    typing = [p for kind, name, p in env.backend.transcript if kind == "GATEWAY" and name == "TYPING_START"]
    now = int(env.now().timestamp())
    assert [p["timestamp"] for p in typing] == [now - 90, now]
    assert [p["member"]["user"]["id"] for p in typing] == [str(env.bot.user.id), str(alice.id)]


@pytest.mark.parametrize("kind", ["text", "news", "voice", "stage", "category"])
async def test_clone_keeps_the_channels_settings(env, kind):
    guild = env.bot.get_guild(env.guild.id)
    builder = "create_category" if kind == "category" else f"create_{kind}_channel"
    original = guild.get_channel(getattr(env.guild, builder)("original").id)
    settings = {
        "text": {"default_auto_archive_duration": 60, "default_thread_slowmode_delay": 30},
        "news": {"default_auto_archive_duration": 60},
        "voice": {"video_quality_mode": discord.VideoQualityMode.full},
    }.get(kind, {})
    if settings:
        await original.edit(**settings)
    copy = await original.clone(name="copy")
    assert (copy.name, copy.type) == ("copy", original.type)
    assert {name: getattr(copy, name) for name in settings} == settings


async def test_clone_keeps_a_forums_settings(env):
    guild = env.bot.get_guild(env.guild.id)
    settings = {
        "default_auto_archive_duration": 10080,
        "default_thread_slowmode_delay": 30,
        "default_reaction_emoji": discord.PartialEmoji.from_str("👍"),
        "default_sort_order": discord.ForumOrderType.creation_date,
        "default_layout": discord.ForumLayoutType.gallery_view,
    }
    forum = guild.get_channel(env.guild.create_forum_channel("posts").id)
    await forum.edit(**settings)
    copy = await forum.clone(name="copy", category=None)
    created = await guild.create_forum(
        "new", **{**settings, "default_reaction_emoji": str(settings["default_reaction_emoji"])}
    )
    for channel in (forum, copy, created):
        channel = await env.bot.fetch_channel(channel.id)
        assert {name: getattr(channel, name) for name in settings} == settings

    await forum.edit(default_reaction_emoji=None, default_sort_order=None)
    await env.settle()
    assert (forum.default_reaction_emoji, forum.default_sort_order) == (None, None)


@pytest.mark.parametrize(
    "bad",
    [
        {"default_auto_archive_duration": 90},
        {"default_thread_rate_limit_per_user": 21601},
        {"default_sort_order": 2},
        {"default_forum_layout": 3},
        {"default_reaction_emoji": {"emoji_id": None, "emoji_name": None}},
        {"default_reaction_emoji": {"emoji_id": "1", "emoji_name": "👍"}},
    ],
)
async def test_forum_settings_are_checked(env, bad):
    forum = env.guild.create_forum_channel("posts")
    before = vars(env.backend.get_channel(forum.id)).copy()
    for request in (
        env.bot.http.edit_channel(forum.id, name="changed", **bad),
        env.bot.http.create_channel(env.guild.id, 15, name="new", **bad),
    ):
        with pytest.raises(discord.HTTPException) as caught:
            await request
        assert caught.value.code == 50035
    assert vars(env.backend.get_channel(forum.id)) == before
    assert len(env.backend.get_guild(env.guild.id).channel_ids) == 1


async def test_channels_simcord_does_not_model_are_refused(env):
    guild = env.bot.get_guild(env.guild.id)
    with pytest.raises(UnsupportedField, match="type"):
        await guild.create_forum("gallery", media=True)
    route = Route("POST", "/guilds/{guild_id}/channels", guild_id=guild.id)
    for kind in (1, 10, 11, 99):
        with pytest.raises(discord.HTTPException) as caught:
            await env.bot.http.request(route, json={"name": "odd", "type": kind})
        assert caught.value.code == 50035
    assert env.backend.get_guild(guild.id).channel_ids == []
