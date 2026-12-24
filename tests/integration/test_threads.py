import discord
import pytest

from simcord.backend import errors


async def _make_thread(env, name="discussion"):
    channel = env.guild.create_text_channel("general")
    await env.settle()
    cached = env.bot.get_channel(channel.id)
    thread = await cached.create_thread(name=name, type=discord.ChannelType.public_thread)
    await env.settle()
    return thread


@pytest.mark.parametrize("source", ["channel", "message", "forum"])
async def test_new_thread_dispatches_creation_and_updates_forum_parent(env, source):
    created, joined = [], []

    async def on_create(thread):
        created.append(thread.id)

    async def on_join(thread):
        joined.append(thread.id)

    env.bot.add_listener(on_create, "on_thread_create")
    env.bot.add_listener(on_join, "on_thread_join")
    parent = (
        env.guild.create_forum_channel("posts")
        if source == "forum"
        else env.guild.create_text_channel("threads")
    )
    await env.settle()
    cached = env.bot.get_channel(parent.id)
    if source == "forum":
        thread = (await cached.create_thread(name="new post", content="first post")).thread
    elif source == "message":
        message = await cached.send("start discussion")
        thread = await message.create_thread(name="discussion")
    else:
        thread = await cached.create_thread(name="discussion", type=discord.ChannelType.public_thread)
    await env.settle()
    assert created == [thread.id]
    assert joined == []
    if source == "forum":
        assert cached.last_message_id == thread.id


async def test_create_thread_adds_owner_as_member(env):
    thread = await _make_thread(env)
    members = await thread.fetch_members()
    assert [m.id for m in members] == [env.bot.user.id]


async def test_add_and_remove_user(env):
    thread = await _make_thread(env)
    alice = env.guild.add_member(env.create_user("alice"))

    await thread.add_user(discord.Object(id=alice.id))
    await env.settle()
    assert alice.id in {m.id for m in await thread.fetch_members()}

    await thread.remove_user(discord.Object(id=alice.id))
    await env.settle()
    assert alice.id not in {m.id for m in await thread.fetch_members()}


async def test_join_and_leave(env):
    thread = await _make_thread(env)
    await thread.leave()
    await env.settle()
    assert env.bot.user.id not in env.backend.get_channel(thread.id).thread_members

    await thread.join()
    await env.settle()
    assert env.bot.user.id in env.backend.get_channel(thread.id).thread_members


async def test_active_threads(env):
    thread = await _make_thread(env, name="live")
    guild = env.bot.get_guild(env.guild.id)
    active = await guild.active_threads()
    assert thread.id in {t.id for t in active}


async def test_edit_archive_persists(env):
    # Regression: thread.edit(archived=...) previously returned 200 but silently
    # dropped the field. It must round-trip.
    thread = await _make_thread(env)
    await thread.edit(archived=True, locked=True)
    await env.settle()

    meta = env.backend.get_channel(thread.id).thread_metadata
    assert meta.archived is True
    assert meta.locked is True


async def test_archived_threads_listing(env):
    thread = await _make_thread(env)
    await thread.edit(archived=True)
    await env.settle()

    parent = env.bot.get_channel(thread.parent_id)
    found = [t async for t in parent.archived_threads()]
    assert thread.id in {t.id for t in found}


async def test_fetch_single_thread_member(env):
    thread = await _make_thread(env)
    alice = env.guild.add_member(env.create_user("alice"))
    await thread.add_user(discord.Object(id=alice.id))
    await env.settle()

    member = await thread.fetch_member(alice.id)
    assert member.id == alice.id


async def test_fetch_unknown_thread_member_errors(env):
    thread = await _make_thread(env)
    with pytest.raises(discord.NotFound):
        await thread.fetch_member(99999)


async def test_private_and_joined_archived_threads(env):
    channel = env.guild.create_text_channel("priv")
    await env.settle()
    cached = env.bot.get_channel(channel.id)
    thread = await cached.create_thread(name="secret", type=discord.ChannelType.private_thread)
    await thread.edit(archived=True, auto_archive_duration=1440)
    await env.settle()

    parent = env.bot.get_channel(channel.id)
    private = [t async for t in parent.archived_threads(private=True)]
    assert thread.id in {t.id for t in private}

    joined = [t async for t in parent.archived_threads(private=True, joined=True)]
    assert thread.id in {t.id for t in joined}


async def test_leaving_guild_drops_thread_membership(env):
    # A kicked/banned member also leaves every thread, so member_count stays right.
    thread = await _make_thread(env)
    alice = env.guild.add_member(env.create_user("alice"))
    await thread.add_user(discord.Object(id=alice.id))
    await env.settle()
    assert alice.id in env.backend.get_channel(thread.id).thread_members

    await env.bot.get_guild(env.guild.id).kick(discord.Object(id=alice.id))
    await env.settle()
    assert alice.id not in env.backend.get_channel(thread.id).thread_members


async def test_thread_member_ops_reject_non_thread(env):
    # A normal channel is not a thread: the thread-member surface must 50024,
    # not crash on the thread_metadata assertion.
    channel = env.guild.create_text_channel("general")
    await env.settle()
    with pytest.raises(errors.BackendError) as exc:
        env.backend.add_thread_member(channel.id, env.bot.user.id)
    assert exc.value.code == 50024


@pytest.mark.parametrize("source", ["standalone", "message"])
async def test_announcement_thread_round_trips_as_thread(env, source):
    parent = env.guild.create_news_channel("announcements")
    cached = env.bot.get_channel(parent.id)
    if source == "message":
        starter = await cached.send("announcement")
        thread = await starter.create_thread(name="discussion")
    else:
        thread = await cached.create_thread(name="discussion", type=discord.ChannelType.news_thread)
    await env.settle()
    assert env.backend.get_channel(thread.id).is_thread
    assert env.bot.get_channel(thread.id).type is discord.ChannelType.news_thread
    message = await thread.send("announcement discussion")
    assert (await thread.fetch_message(message.id)).content == "announcement discussion"
    await thread.edit(archived=True)
    archived = [item.id async for item in cached.archived_threads()]
    assert thread.id in archived
    await thread.delete()
    assert env.bot.get_channel(thread.id) is None


def _record(env, *names):
    """Record the listeners the bot runs from now on, with their arguments."""
    seen = []
    for name in names:

        async def listener(*args, name=name):
            seen.append((name, *args))

        env.bot.add_listener(listener, f"on_{name}")
    return seen


def _sent(env, event):
    return [payload for kind, name, payload in env.backend.transcript if (kind, name) == ("GATEWAY", event)]


async def test_thread_from_a_message_flags_the_source_and_adds_a_starter(env, channel, alice):
    room = env.bot.get_channel(channel.id)
    source = await alice.send(channel, "seed")
    seen = _record(env, "thread_create", "message_edit", "message")
    thread = await room.get_partial_message(source.id).create_thread(name="topic")
    await env.settle()

    assert [name for name, *_ in seen] == ["thread_create", "message_edit", "message"]
    before, after = seen[1][1:]
    assert (before.flags.has_thread, after.flags.has_thread) == (False, True)
    fetched = await room.fetch_message(source.id)
    assert fetched.flags.has_thread and fetched.thread.id == thread.id

    (starter,) = [item async for item in thread.history()]
    assert (starter.type, starter.content) == (discord.MessageType.thread_starter_message, "")
    assert (starter.reference.message_id, starter.reference.channel_id, starter.reference.guild_id) == (
        source.id,
        channel.id,
        env.guild.id,
    )
    assert starter.reference.resolved.content == "seed"
    assert env.bot.get_channel(thread.id).message_count == 0

    # The parent's notice points at the thread, not at a message.
    notice = seen[2][1]
    assert (notice.type, notice.content) == (discord.MessageType.thread_created, "topic")
    assert (notice.reference.channel_id, notice.reference.message_id) == (thread.id, None)

    await thread.delete()
    assert not (await room.fetch_message(source.id)).flags.has_thread


async def test_a_standalone_thread_has_no_source_or_starter(env):
    seen = _record(env, "message_edit")
    thread = await _make_thread(env)
    assert seen == []
    assert [item async for item in thread.history()] == []


async def test_private_threads_post_notices_only_inside_the_thread(env, channel, alice):
    room = env.bot.get_channel(channel.id)
    thread = await room.create_thread(name="private", type=discord.ChannelType.private_thread)
    await thread.add_user(discord.Object(alice.id))
    await thread.add_user(discord.Object(alice.id))  # already a member: nothing new
    await thread.edit(name="updated")
    await thread.remove_user(discord.Object(alice.id))
    assert channel.history() == []
    notices = [item async for item in thread.history(oldest_first=True)]
    assert [item.type.name for item in notices] == [
        "recipient_add",
        "channel_name_change",
        "recipient_remove",
    ]
    assert notices[0].author == env.bot.user and [user.id for user in notices[0].mentions] == [alice.id]


async def test_joining_or_leaving_oneself_posts_no_notice(env):
    thread = await _make_thread(env)
    await thread.leave()
    await thread.join()
    assert [item async for item in thread.history()] == []


async def test_adding_someone_outside_the_server_changes_nothing(env):
    thread = await _make_thread(env)
    stranger = env.create_user("stranger")
    with pytest.raises(discord.NotFound) as caught:
        await thread.add_user(discord.Object(stranger.id))
    assert caught.value.code == 10007
    assert (_sent(env, "THREAD_MEMBERS_UPDATE"), [item async for item in thread.history()]) == ([], [])


async def test_rejoining_sends_thread_create_with_membership(env):
    thread = await _make_thread(env)
    await thread.leave()
    seen = _record(env, "thread_join", "thread_create")
    created = len(_sent(env, "THREAD_CREATE"))
    await thread.join()
    await thread.join()  # already a member: nothing new
    await env.settle()
    (payload,) = _sent(env, "THREAD_CREATE")[created:]
    assert "newly_created" not in payload
    assert payload["member"]["user_id"] == str(env.bot.user.id)
    assert [name for name, *_ in seen] == ["thread_join"]
    assert env.bot.get_channel(thread.id).me is not None


async def test_membership_survives_a_restart(env):
    joined = await _make_thread(env)
    left = await _make_thread(env)
    await left.leave()
    await env.restart_bot(type(env.bot)(command_prefix="!", intents=env.bot.intents))
    assert env.bot.get_channel(joined.id).me is not None
    assert env.bot.get_channel(left.id).me is None


async def test_being_added_to_and_removed_from_a_private_thread(env, channel, alice):
    # Without Manage Threads the bot sees only the private threads it is in.
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= ~discord.Permissions(manage_threads=True, administrator=True).value
    thread = env.backend.create_thread(channel.id, "private", alice.id, type=12)
    assert env.bot.get_channel(thread.id) is None
    seen = _record(env, "thread_join", "thread_remove")
    env.backend.add_thread_member(thread.id, env.bot.user.id, actor_id=alice.id)
    await env.settle()
    assert env.bot.get_channel(thread.id).me is not None
    env.backend.remove_thread_member(thread.id, env.bot.user.id, actor_id=alice.id)
    await env.settle()
    assert [name for name, *_ in seen] == ["thread_join", "thread_remove"]
    assert _sent(env, "THREAD_MEMBERS_UPDATE")[-1] == {
        "id": str(thread.id),
        "guild_id": str(env.guild.id),
        "member_count": 1,
        "removed_member_ids": [str(env.bot.user.id)],
    }


async def test_unarchiving_updates_the_thread_then_the_bots_membership(env):
    thread = await _make_thread(env)
    await thread.edit(archived=True)
    before = len(env.backend.transcript)
    await thread.edit(archived=False)
    await env.settle()
    sent = [
        name
        for kind, name, _ in env.backend.transcript[before:]
        if kind == "GATEWAY" and name.startswith("THREAD_")
    ]
    assert sent == ["THREAD_UPDATE", "THREAD_MEMBER_UPDATE"]
    assert env.bot.get_channel(thread.id).me is not None

    await thread.leave()
    await thread.edit(archived=True)
    before = len(env.backend.transcript)
    await thread.edit(archived=False)
    assert "THREAD_MEMBER_UPDATE" not in [name for _, name, _ in env.backend.transcript[before:]]


async def test_thread_delete_carries_only_the_documented_fields(env):
    thread = await _make_thread(env)
    await thread.delete()
    (payload,) = _sent(env, "THREAD_DELETE")
    assert set(payload) == {"id", "guild_id", "parent_id", "type"}


async def _new_threads(env):
    """A thread, a thread from a message, the bot's post and a webhook's post."""
    guild = env.bot.get_guild(env.guild.id)
    room = guild.get_channel(env.guild.create_text_channel("room").id)
    forum = guild.get_channel(env.guild.create_forum_channel("posts").id)

    async def start(**given):
        hook = await forum.create_webhook(name="hook")
        message = await room.send("source")
        posted = await hook.send("post", thread_name="hooked", wait=True)
        return [
            await room.create_thread(name="plain", type=discord.ChannelType.public_thread, **given),
            await message.create_thread(name="from message", **given),
            (await forum.create_thread(name="post", content="post", **given)).thread,
            await env.bot.fetch_channel(posted.channel.id),
        ]

    return room, forum, start


async def test_new_threads_take_their_parents_defaults(env):
    room, forum, start = await _new_threads(env)

    def settings(threads):
        return [(t.auto_archive_duration, t.slowmode_delay) for t in threads]

    assert settings(await start()) == [(1440, 0), (1440, 0), (4320, 0), (4320, 0)]
    old = await start()
    await room.edit(default_auto_archive_duration=60, default_thread_slowmode_delay=5)
    await forum.edit(default_auto_archive_duration=10080, default_thread_slowmode_delay=10)
    assert settings(await start()) == [(60, 5), (60, 5), (10080, 10), (10080, 10)]
    # What the creator says wins, even when it is the usual value or zero.
    chosen = await start(auto_archive_duration=1440, slowmode_delay=0)
    assert settings(chosen[:3]) == [(1440, 0)] * 3
    # The defaults are copied when a thread starts, not followed afterwards.
    assert settings([await env.bot.fetch_channel(t.id) for t in old]) == settings(old)
