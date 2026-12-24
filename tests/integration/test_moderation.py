import discord
import pytest

import simcord
from simcord.enums import MessageType


async def test_bulk_ban(env):
    alice = env.guild.add_member(env.create_user("alice"))
    bob = env.guild.add_member(env.create_user("bob"))
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    result = await guild.bulk_ban([discord.Object(id=alice.id), discord.Object(id=bob.id)])
    await env.settle()

    assert {u.id for u in result.banned} == {alice.id, bob.id}
    assert env.guild.get_ban(alice) is not None
    assert alice.id not in env.backend.get_guild(env.guild.id).members


async def test_ban_request_records_query_params_and_reason(env):
    target = env.guild.add_member(env.create_user("baddie"))
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    await guild.ban(
        discord.Object(id=target.id),
        delete_message_seconds=86400,
        reason="cleanup needed",
    )
    await env.settle()

    bans = [
        entry
        for entry in env.http_requests
        if entry.method == "PUT" and entry.path.endswith(f"/bans/{target.id}")
    ]
    assert len(bans) == 1
    assert bans[0].params == {"delete_message_seconds": 86400}
    assert bans[0].reason == "cleanup needed"
    assert bans[0].json is None


async def test_bulk_ban_already_banned_reported_as_failed(env):
    # guild.mdx, Bulk Guild Ban: failed_users were not banned, and 500000 is
    # returned instead when none of the users could be.
    alice = env.guild.add_member(env.create_user("alice"))
    await env.settle()
    guild = env.bot.get_guild(env.guild.id)
    await guild.ban(discord.Object(id=alice.id))
    await env.settle()

    with pytest.raises(discord.HTTPException) as caught:
        await guild.bulk_ban([discord.Object(id=alice.id)])
    assert caught.value.code == 500000

    bob = env.guild.add_member(env.create_user("bob"))
    result = await guild.bulk_ban([alice.user, bob.user, bob.user])
    assert [u.id for u in result.failed] == [alice.id]
    assert [u.id for u in result.banned] == [bob.id]


async def test_bulk_ban_checks_everyone_before_banning_anyone(env):
    guild = env.bot.get_guild(env.guild.id)
    alice = env.guild.add_member(env.create_user("alice"))
    owner = discord.Object(guild.owner_id)
    everyone = [alice.user] + [discord.Object(n) for n in range(1, 201)]
    for users, code in ((everyone, 50035), ([owner, discord.Object(5)], 500000)):
        with pytest.raises(discord.HTTPException) as caught:
            await guild.bulk_ban(users)
        assert caught.value.code == code
    assert env.backend.guilds[guild.id].bans == {}
    assert guild.get_member(alice.id) is not None
    result = await guild.bulk_ban(everyone[:200])
    assert [user.id for user in result.banned] == [alice.id]
    assert len(result.failed) == 199
    assert [ban.user.id async for ban in guild.bans()] == [alice.id]


async def _history_before_a_ban(env):
    """Messages by alice from two hours ago and now, with one from bob, in two places."""
    room = env.guild.create_text_channel("room")
    other = env.guild.create_text_channel("other")
    alice = env.guild.add_member(env.create_user("alice"))
    bob = env.guild.add_member(env.create_user("bob"))
    await alice.send(room, "old")
    await env.advance_time(7200)
    pinned = await alice.send(room, "recent")
    await env.bot.get_channel(room.id).get_partial_message(pinned.id).pin()
    await bob.send(room, "bystander")
    env.backend.create_system_message(room.id, MessageType.NEW_MEMBER, alice.id)
    thread = await env.bot.get_channel(other.id).create_thread(
        name="talk", type=discord.ChannelType.public_thread
    )
    (thread_handle,) = other.threads
    assert thread_handle.id == thread.id
    await alice.send(thread_handle, "threaded")
    return alice, room, thread_handle


@pytest.mark.parametrize("bulk", [False, True])
async def test_ban_deletes_only_the_members_recent_messages(env, bulk):
    alice, room, thread = await _history_before_a_ban(env)
    guild = env.bot.get_guild(env.guild.id)
    env.backend.transcript.clear()
    if bulk:
        await guild.bulk_ban([alice.user], delete_message_seconds=3600)
    else:
        await guild.ban(alice.user, delete_message_seconds=3600)
    await env.settle()
    written = [m.content for m in room.history() if m.type is discord.MessageType.default]
    assert written == ["old", "bystander"]
    assert discord.MessageType.new_member in {m.type for m in room.history()}  # Discord wrote this one
    assert thread.history() == []
    assert env.backend.channels[thread.id].message_count == 0
    assert [m async for m in env.bot.get_channel(room.id).pins()] == []
    events = [name for kind, name, _ in env.backend.transcript if kind == "GATEWAY"]
    assert events.index("GUILD_BAN_ADD") < events.index("MESSAGE_DELETE_BULK")
    assert events.count("MESSAGE_DELETE_BULK") == 2


async def test_ban_keeps_messages_by_default(env):
    alice, _, thread = await _history_before_a_ban(env)
    await env.bot.get_guild(env.guild.id).ban(alice.user, delete_message_seconds=0)
    assert [m.content for m in thread.history()] == ["threaded"]
    assert "MESSAGE_DELETE_BULK" not in env.transcript()


async def test_bulk_ban_empty_rejected(env):
    guild = env.bot.get_guild(env.guild.id)
    with pytest.raises(discord.HTTPException) as exc:
        await guild.bulk_ban([])
    assert exc.value.code == 50035


async def test_estimate_and_prune_members(env):
    # Roleless members are prunable; a member with a role is retained.
    env.guild.add_member(env.create_user("idle"))
    role = env.guild.create_role("active")
    env.guild.add_member(env.create_user("keeper"), roles=[role])
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    assert await guild.estimate_pruned_members(days=7) == 1

    pruned = await guild.prune_members(days=3, reason="cleanup")
    await env.settle()
    assert pruned == 1
    assert "idle" not in {m.name for m in guild.members}
    entry = await anext(guild.audit_logs(action=discord.AuditLogAction.member_prune))
    assert (entry.extra.delete_member_days, entry.extra.members_removed) == (3, 1)


async def test_estimate_rejects_role_filter_like_prune(env):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Active")
    for action in (guild.estimate_pruned_members, guild.prune_members):
        with pytest.raises(simcord.UnsupportedField) as caught:
            await action(days=7, roles=[role])
        assert caught.value.fields == ["include_roles"]
        assert "role filter" in " ".join(caught.value.__notes__)


async def test_publish_announcement(env):
    news = env.guild.create_news_channel("announcements")
    await env.settle()

    cached = env.bot.get_channel(news.id)
    message = await cached.send("ship it")
    await message.publish()
    await env.settle()

    stored = env.backend.get_message(news.id, message.id)
    assert stored.flags & env.backend.CROSSPOSTED_FLAG


async def test_double_publish_rejected(env):
    news = env.guild.create_news_channel("announcements")
    await env.settle()

    cached = env.bot.get_channel(news.id)
    message = await cached.send("ship it")
    await message.publish()
    await env.settle()

    with pytest.raises(discord.HTTPException) as exc:
        await message.publish()
    assert exc.value.code == 40033


async def test_publish_requires_news_channel(env):
    channel = env.guild.create_text_channel("general")
    await env.settle()

    cached = env.bot.get_channel(channel.id)
    message = await cached.send("not announceable")
    try:
        await message.publish()
    except discord.HTTPException as exc:
        assert exc.code == 50024
    else:
        raise AssertionError("publish in a non-news channel should fail")


def _set_bot_perms(env, **bits: bool) -> None:
    guild = env.backend.get_guild(env.guild.id)
    for role in guild.roles.values():
        role.permissions = 0
    role_ids = guild.members[env.bot.user.id].role_ids
    guild.roles[role_ids[0]].permissions = discord.Permissions(**bits).value


async def test_ban_read_and_prune_permissions(env):
    """S10: ban reads require ban_members OR view_audit_log; prune estimate/run require manage_guild AND kick_members."""
    alice = env.guild.add_member(env.create_user("alice"))
    env.guild.add_member(env.create_user("idle"))
    guild = env.bot.get_guild(env.guild.id)
    await guild.ban(discord.Object(alice.id), delete_message_seconds=0)

    # Ban reads: ban_members alone passes.
    _set_bot_perms(env, ban_members=True)
    assert (await guild.fetch_ban(discord.Object(alice.id))).user.id == alice.id
    assert [b.user.id async for b in guild.bans()] == [alice.id]

    # Ban reads: view_audit_log alone passes.
    _set_bot_perms(env, view_audit_log=True)
    assert (await guild.fetch_ban(discord.Object(alice.id))).user.id == alice.id
    assert [b.user.id async for b in guild.bans()] == [alice.id]

    # Ban reads: neither fails with 403.
    _set_bot_perms(env)
    with pytest.raises(discord.Forbidden):
        await guild.fetch_ban(discord.Object(alice.id))
    with pytest.raises(discord.Forbidden):
        [b async for b in guild.bans()]

    # Prune estimate and begin: require BOTH manage_guild and kick_members.
    for perms in ({"kick_members": True}, {"manage_guild": True}, {}):
        _set_bot_perms(env, **perms)
        with pytest.raises(discord.Forbidden):
            await guild.estimate_pruned_members(days=7)
        with pytest.raises(discord.Forbidden):
            await guild.prune_members(days=7)

    # Holding both manage_guild and kick_members passes.
    _set_bot_perms(env, manage_guild=True, kick_members=True)
    assert await guild.estimate_pruned_members(days=7) == 1
    assert await guild.prune_members(days=7) == 1
