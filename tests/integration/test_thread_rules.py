"""What a thread or forum post is made of, where it can live and who may change it."""

import discord
import pytest
from discord.ext import commands
from discord.http import Route

import simcord

PUBLIC = discord.ChannelType.public_thread
PRIVATE = discord.ChannelType.private_thread


@pytest.fixture
async def room(env, channel):
    return env.bot.get_channel(channel.id)


async def _refused(call, status, code):
    with pytest.raises(discord.HTTPException) as caught:
        await call
    assert (caught.value.status, caught.value.code) == (status, code)


def _limit_bot(env, **denied):
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= ~discord.Permissions(administrator=True, **denied).value


def _post(env, path, body):
    return env.bot.http.request(Route("POST", path), json=body)


# ------------------------------------------------------------------ forum posts


async def test_a_post_and_its_first_message_share_an_id(env, alice):
    forum = env.guild.create_forum_channel("help")
    thread, starter = await env.bot.get_channel(forum.id).create_thread(name="Question", content="How?")
    assert starter.id == thread.id
    assert env.bot.get_channel(forum.id).last_message_id == thread.id
    assert thread.last_message_id == starter.id
    reply = await alice.send(forum.threads[0], "Like this")
    assert [m.id async for m in thread.history(oldest_first=True)] == [starter.id, reply.id]
    assert [m.id async for m in thread.history(after=starter)] == [reply.id]
    # The starter is the post, not a message that a thread was started from.
    fetched = await env.bot.http.get_message(thread.id, thread.id)
    assert (fetched["content"], fetched["flags"], "thread" in fetched) == ("How?", 0, False)
    await env.restart_bot(commands.Bot(command_prefix="!", intents=discord.Intents.all()))
    thread = env.bot.get_channel(thread.id)
    assert (await thread.fetch_message(thread.id)).content == "How?"


async def test_deleting_the_first_message_keeps_the_post(env):
    forum = env.guild.create_forum_channel("help")
    thread, starter = await env.bot.get_channel(forum.id).create_thread(name="Question", content="How?")
    await thread.send("Like this")
    await starter.delete()
    current = await env.bot.fetch_channel(thread.id)
    assert (current.message_count, current.total_message_sent) == (1, 1)
    await _refused(thread.fetch_message(thread.id), 404, 10008)
    await thread.delete()
    assert forum.threads == []


async def test_editing_a_post_accepts_only_its_forums_tags(env):
    handle = env.guild.create_forum_channel("help")
    forum = await env.bot.get_channel(handle.id).edit(
        available_tags=[discord.ForumTag(name=str(n)) for n in range(6)]
    )
    tags = (await env.bot.fetch_channel(handle.id)).available_tags
    thread = (await env.bot.get_channel(handle.id).create_thread(name="Question", content="How?")).thread
    assert forum is not None
    edited = await thread.edit(applied_tags=tags[:5])
    assert edited.applied_tags == tags[:5]
    log = len(env.guild.audit_log())
    await _refused(thread.edit(name="renamed", applied_tags=tags), 400, 50035)
    await _refused(thread.edit(name="renamed", applied_tags=[discord.Object(5)]), 400, 50035)
    current = await env.bot.fetch_channel(thread.id)
    assert (current.name, current.applied_tags) == ("Question", tags[:5])
    assert len(env.guild.audit_log()) == log
    assert (await thread.edit(applied_tags=[])).applied_tags == []


async def test_a_plain_thread_has_no_tags(env, room):
    thread = await room.create_thread(name="topic", type=PUBLIC)
    await _refused(thread.edit(applied_tags=[discord.Object(5)]), 400, 50035)


# ----------------------------------------------------------------------- counts


async def test_deleting_lowers_the_count_but_not_the_total(env, room, alice, channel):
    thread = await room.create_thread(name="topic", type=PUBLIC)

    async def counts():
        current = await env.bot.fetch_channel(thread.id)
        return current.message_count, current.total_message_sent

    assert await counts() == (0, 0)
    messages = [await alice.send(channel.threads[0], str(n)) for n in range(4)]
    assert await counts() == (4, 4)
    await (await thread.fetch_message(messages[0].id)).delete()
    assert await counts() == (3, 4)
    await thread.delete_messages([discord.Object(m.id) for m in messages[1:3]])
    assert await counts() == (1, 4)


async def test_the_message_a_thread_starts_from_is_not_counted(env, room):
    source = await room.send("news")
    thread = await source.create_thread(name="topic")
    starter = await anext(thread.history())
    assert starter.type is discord.MessageType.thread_starter_message
    assert (await env.bot.fetch_channel(thread.id)).message_count == 0


# --------------------------------------------------------- where threads can live


async def test_a_message_has_one_thread(env, room):
    source = await room.send("news")
    first = await source.create_thread(name="first")
    before = len(env.backend.transcript), len(env.guild.audit_log())
    await _refused(source.create_thread(name="second"), 400, 160004)
    assert [e for e in env.backend.transcript[before[0] :] if e[0] == "GATEWAY"] == []
    assert len(env.guild.audit_log()) == before[1]
    assert (await env.bot.fetch_channel(first.id)).name == "first"
    await first.edit(archived=True)
    await _refused(source.create_thread(name="second"), 400, 160004)
    await first.delete()
    second = await (await room.fetch_message(source.id)).create_thread(name="second")
    assert second.id == source.id


@pytest.mark.parametrize("kind", (discord.ChannelType.voice, discord.ChannelType.stage_voice, PUBLIC, "post"))
async def test_threads_only_start_in_channels_that_hold_them(env, room, kind):
    if kind == "post":
        forum = env.guild.create_forum_channel("help")
        parent = (await env.bot.get_channel(forum.id).create_thread(name="post", content="hi")).thread
    elif kind == PUBLIC:
        parent = await room.create_thread(name="topic", type=PUBLIC)
    else:
        parent = env.backend.create_channel(env.guild.id, "room", type=kind.value)
        parent = await env.bot.fetch_channel(parent.id)
    message = await parent.send("hello")
    for thread_type in (11, 12):
        body = {"name": "nested", "type": thread_type}
        await _refused(_post(env, f"/channels/{parent.id}/threads", body), 400, 50024)
    await _refused(
        _post(env, f"/channels/{parent.id}/messages/{message.id}/threads", {"name": "nested"}), 400, 50024
    )


async def test_an_announcement_channel_holds_only_announcement_threads(env):
    news = env.backend.create_channel(env.guild.id, "news", type=discord.ChannelType.news.value)
    path = f"/channels/{news.id}/threads"
    await _refused(_post(env, path, {"name": "secret", "type": 12}), 400, 50024)
    await _refused(_post(env, path, {"name": "secret"}), 400, 50024)
    assert (await _post(env, path, {"name": "open", "type": 11}))["type"] == 10
    assert (await _post(env, path, {"name": "open", "type": 10}))["type"] == 10
    message = await env.bot.get_channel(news.id).send("hello")
    assert (await message.create_thread(name="topic")).type == discord.ChannelType.news_thread


async def test_a_text_channel_holds_no_announcement_threads(env, room):
    await _refused(_post(env, f"/channels/{room.id}/threads", {"name": "x", "type": 10}), 400, 50024)


async def test_only_a_category_can_hold_a_channel(env, channel, room):
    guild = env.bot.get_guild(env.guild.id)
    category = await guild.create_category("Area")
    other = env.backend.create_guild("Other")
    foreign = env.backend.create_channel(other.id, "Area", type=discord.ChannelType.category.value)
    path = f"/guilds/{guild.id}/channels"
    count = len(guild.channels)
    for parent in (channel.id, foreign.id, 5):
        await _refused(_post(env, path, {"name": "child", "type": 0, "parent_id": parent}), 400, 50035)
        await _refused(room.edit(category=discord.Object(parent)), 400, 50035)
    await _refused(_post(env, path, {"name": "child", "type": 4, "parent_id": category.id}), 400, 50035)
    assert len(guild.channels) == count
    for kind in (0, 2, 5, 13, 15):
        made = await _post(env, path, {"name": "child", "type": kind, "parent_id": category.id})
        assert made["parent_id"] == str(category.id)
    assert (await room.edit(category=category)).category_id == category.id
    assert (await room.edit(category=None)).category_id is None


# ---------------------------------------------------------------- private threads


async def test_a_thread_is_private_unless_told_otherwise(env, room):
    path = f"/channels/{room.id}/threads"
    made = await _post(env, path, {"name": "topic"})
    assert (made["type"], made["thread_metadata"]["invitable"]) == (12, True)
    _limit_bot(env, create_private_threads=True)
    await _refused(_post(env, path, {"name": "topic"}), 403, 50013)
    assert (await _post(env, path, {"name": "topic", "type": 11}))["type"] == 11


async def test_making_a_private_thread_needs_only_its_own_permission(env, room):
    _limit_bot(env, create_public_threads=True)
    path = f"/channels/{room.id}/threads"
    assert (await _post(env, path, {"name": "topic"}))["type"] == 12
    await _refused(_post(env, path, {"name": "topic", "type": 11}), 403, 50013)


async def test_invitable_is_kept_and_limits_who_can_be_added(env, room, alice):
    moderator = env.guild.add_member(
        env.create_user("mod"),
        roles=[env.guild.create_role("Mod", permissions=discord.Permissions(manage_threads=True))],
    )
    closed = await room.create_thread(name="closed", type=PRIVATE, invitable=False)
    opened = await room.create_thread(name="open", type=PRIVATE)
    assert ((await env.bot.fetch_channel(closed.id)).invitable, opened.invitable) == (False, True)
    _limit_bot(env, manage_threads=True)
    env.backend.get_guild(env.guild.id).roles[
        moderator.member.roles[-1].id
    ].permissions |= discord.Permissions(manage_threads=True).value
    await _refused(closed.add_user(discord.Object(alice.id)), 403, 50013)
    await closed.add_user(discord.Object(moderator.id))
    await opened.add_user(discord.Object(alice.id))
    assert {m.id for m in await closed.fetch_members()} == {env.bot.user.id, moderator.id}


async def test_a_moderator_adds_anyone_to_a_closed_thread(env, room, alice):
    closed = await room.create_thread(name="closed", type=PRIVATE, invitable=False)
    await closed.add_user(discord.Object(alice.id))
    assert alice.id in {m.id for m in await closed.fetch_members()}


async def test_a_private_threads_creator_can_remove_people(env, room, alice, channel):
    own = await room.create_thread(name="own", type=PRIVATE)
    public = await room.create_thread(name="public", type=PUBLIC)
    other = env.backend.create_thread(channel.id, "other", alice.id, type=PRIVATE.value)
    env.backend.add_thread_member(other.id, env.bot.user.id)
    await env.settle()
    for thread in (own, public):
        await thread.add_user(discord.Object(alice.id))
    _limit_bot(env, manage_threads=True)
    await own.remove_user(discord.Object(alice.id))
    assert {m.id for m in await own.fetch_members()} == {env.bot.user.id}
    for thread_id in (public.id, other.id):
        route = Route("DELETE", f"/channels/{thread_id}/thread-members/{alice.id}")
        await _refused(env.bot.http.request(route), 403, 50013)
        assert alice.id in env.backend.get_channel(thread_id).thread_members


# ------------------------------------------------------- what needs a moderator


async def test_a_locked_thread_is_only_edited_by_moderators(env, room, channel, alice):
    # threads.mdx, Locked Threads. Locking its own thread was recorded as allowed.
    _limit_bot(env, manage_threads=True)
    thread = await room.create_thread(name="topic", type=PUBLIC)
    mine = await thread.send("mine")
    hers = await alice.send(channel.threads[0], "hers")
    await thread.edit(locked=True)
    await _refused(mine.edit(content="changed"), 403, 50001)
    await _refused(thread.edit(name="renamed"), 403, 50001)
    await _refused(thread.edit(archived=False), 403, 160005)
    with pytest.raises(simcord.BackendError) as caught:
        await alice.edit(hers, "changed")
    assert caught.value.code == 50001
    assert [m.content for m in channel.threads[0].history()] == ["mine", "hers"]
    # Reacting and deleting stay open to everyone while the thread is active.
    await mine.add_reaction("👍")
    await alice.delete(hers)
    await mine.delete()


async def test_a_moderator_edits_a_locked_thread(env, room):
    thread = await room.create_thread(name="topic", type=PUBLIC)
    message = await thread.send("mine")
    await thread.edit(locked=True)
    await message.edit(content="changed")
    assert (await thread.edit(name="renamed")).name == "renamed"


async def test_only_a_moderator_sets_a_threads_slowmode(env, room):
    thread = await room.create_thread(name="topic", type=PUBLIC)
    await thread.edit(slowmode_delay=5)
    _limit_bot(env, manage_threads=True)
    await _refused(thread.edit(slowmode_delay=10), 403, 50001)
    await thread.edit(name="renamed")


async def test_only_a_moderator_changes_moderated_tags(env):
    handle = env.guild.create_forum_channel("help")
    forum = env.bot.get_channel(handle.id)
    await forum.edit(
        available_tags=[discord.ForumTag(name="solved", moderated=True), discord.ForumTag(name="other")]
    )
    solved, other = (await env.bot.fetch_channel(handle.id)).available_tags
    tagged = (await forum.create_thread(name="first", content="How?", applied_tags=[solved])).thread
    _limit_bot(env, manage_threads=True)
    await _refused(forum.create_thread(name="second", content="How?", applied_tags=[solved]), 403, 50001)
    assert len(handle.threads) == 1
    await _refused(tagged.edit(applied_tags=[other]), 403, 50001)
    # Keeping it is no change.
    assert (await tagged.edit(applied_tags=[solved, other])).applied_tags == [solved, other]


# ------------------------------------------------------------- deleting notices


async def test_some_notices_cannot_be_deleted(env, room, channel, alice):
    # message.mdx, Message Types: the Deletable column.
    source = await room.send("news")
    thread = await source.create_thread(name="topic")
    await thread.add_user(discord.Object(alice.id))
    await thread.edit(name="renamed")
    notices = [m async for m in thread.history()]
    assert {m.type for m in notices} == {
        discord.MessageType.thread_starter_message,
        discord.MessageType.recipient_add,
        discord.MessageType.channel_name_change,
    }
    everyone = env.backend.get_guild(env.guild.id).everyone_role
    everyone.permissions |= discord.Permissions(manage_messages=True).value
    for notice in notices:
        assert not notice.type.is_deletable()
        await _refused(notice.delete(), 403, 50021)
        with pytest.raises(simcord.BackendError) as caught:
            await alice.delete(notice)
        assert caught.value.code == 50021
    assert await thread.purge() == []
    assert len(channel.threads[0].history()) == 3


async def test_other_notices_can_be_deleted(env, room, channel):
    message = await room.send("news")
    await message.pin()
    notice = await anext(room.history(limit=1))
    assert notice.type is discord.MessageType.pins_add
    await notice.delete()
    assert [m.id for m in channel.history()] == [message.id]


async def test_only_a_moderator_deletes_an_automod_alert(env, channel, alice):
    alert = env.backend.create_system_message(
        channel.id, discord.MessageType.auto_moderation_action.value, alice.id
    )
    with pytest.raises(simcord.BackendError) as caught:
        await alice.delete(channel.last_message)
    assert caught.value.code == 50013
    await (await env.bot.get_channel(channel.id).fetch_message(alert.id)).delete()
    assert channel.history() == []
