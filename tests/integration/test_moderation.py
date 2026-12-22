import discord
import pytest

import simcord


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
    # When nobody can be banned (all already banned), Discord still returns the
    # split result — not a 403 — with every id in `failed`.
    alice = env.guild.add_member(env.create_user("alice"))
    await env.settle()
    guild = env.bot.get_guild(env.guild.id)
    await guild.ban(discord.Object(id=alice.id))
    await env.settle()

    result = await guild.bulk_ban([discord.Object(id=alice.id)])
    await env.settle()
    assert [u.id for u in result.failed] == [alice.id]
    assert result.banned == []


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
