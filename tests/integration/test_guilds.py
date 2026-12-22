import discord
import pytest


async def test_bot_creates_guild_at_runtime(env):
    # discord.py deprecates Client.create_guild (bots in 10+ guilds cannot use
    # it), but the route is still served for the bots that can.
    with pytest.warns(DeprecationWarning):
        created = await env.bot.create_guild(name="Fresh Server")
    await env.settle()

    assert created.name == "Fresh Server"
    cached = env.bot.get_guild(created.id)
    assert cached is not None
    # A bot that creates a guild owns it.
    assert env.backend.get_guild(created.id).owner_id == env.bot.user.id


async def test_guild_edit_name(env):
    guild = env.bot.get_guild(env.guild.id)
    await guild.edit(name="Renamed")
    await env.settle()

    assert env.bot.get_guild(env.guild.id).name == "Renamed"
    updates = [e for e in env.guild.audit_log() if e.action_type == 1]  # GUILD_UPDATE
    assert updates
    assert any(c["key"] == "name" and c["new_value"] == "Renamed" for c in updates[-1].changes)


async def test_guild_edit_settings(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    system_channel = guild.get_channel(channel.id)
    await guild.edit(
        description="A test guild",
        verification_level=discord.VerificationLevel.high,
        default_notifications=discord.NotificationLevel.only_mentions,
        explicit_content_filter=discord.ContentFilter.all_members,
        afk_timeout=900,
        preferred_locale=discord.Locale.american_english,
        system_channel=system_channel,
    )
    await env.settle()

    refetched = await env.bot.fetch_guild(env.guild.id)
    assert refetched.description == "A test guild"
    assert refetched.verification_level is discord.VerificationLevel.high
    assert refetched.default_notifications is discord.NotificationLevel.only_mentions
    assert refetched.explicit_content_filter is discord.ContentFilter.all_members
    assert refetched.afk_timeout == 900
    assert env.backend.get_guild(env.guild.id).system_channel_id == channel.id


async def test_guild_edit_clears_nullable_field(env):
    guild = env.bot.get_guild(env.guild.id)
    await guild.edit(description="temporary")
    await env.settle()
    assert env.backend.get_guild(env.guild.id).description == "temporary"

    await guild.edit(description=None)
    await env.settle()
    assert env.backend.get_guild(env.guild.id).description is None


async def test_guild_edit_requires_manage_guild(env):
    guild = env.bot.get_guild(env.guild.id)
    mask = ~discord.Permissions(manage_guild=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask

    with pytest.raises(discord.Forbidden) as exc_info:
        await guild.edit(name="nope")
    assert exc_info.value.code == 50013


async def test_bot_leaves_guild(env):
    guild = env.bot.get_guild(env.guild.id)
    assert guild is not None

    await guild.leave()
    await env.settle()

    # GUILD_DELETE evicts it from the bot's cache, just like a kick.
    assert env.bot.get_guild(env.guild.id) is None
    assert env.guild.id not in env.backend.guilds


async def test_fetch_guilds_lists_bot_guilds(env):
    with pytest.warns(DeprecationWarning):  # second world the bot is in
        await env.bot.create_guild(name="Second")
    await env.settle()

    fetched = {g.id async for g in env.bot.fetch_guilds()}
    assert env.guild.id in fetched
    assert len(fetched) == len(env.backend.guilds)


async def test_edit_bot_profile_username(env):
    edited = await env.bot.user.edit(username="Renamed Bot")
    await env.settle()

    assert edited.name == "Renamed Bot"
    assert env.backend.bot_user.name == "Renamed Bot"


async def test_edit_own_nickname(env):
    guild = env.bot.get_guild(env.guild.id)
    await guild.me.edit(nick="Helper")
    await env.settle()

    assert env.backend.get_member(env.guild.id, env.bot.user.id).nick == "Helper"
    assert env.bot.get_guild(env.guild.id).me.nick == "Helper"


async def test_leaving_guild_cleans_all_guild_resources_without_affecting_other_guilds(env):
    """Leaving a guild removes its invites, webhooks, stages, voice, commands, perms, and deadlines."""
    from datetime import timedelta

    from simcord.backend.models import Poll, PollAnswer

    other = env.create_guild("Survivor")
    other_ch = other.create_text_channel("stay")
    other_hook = other.create_webhook(other_ch, "StayHook")
    other_inv = env.backend.create_invite(other_ch.id, env.bot.user.id, max_age=0)
    other_cmd = env.backend.register_commands(other.id, [{"name": "staycmd", "description": "Stay"}])[0]
    other.set_command_permissions(int(other_cmd["id"]), {other_ch: True})

    ch = env.guild.create_text_channel("doomed")
    vc = env.guild.create_voice_channel("vc")
    stage = env.guild.create_stage_channel("stage")
    alice = env.guild.add_member(env.create_user("alice"))
    hook = env.guild.create_webhook(ch, "GoneHook")
    env.guild.create_scheduled_event(
        "Soon", channel=vc, start_time=(env.now() + timedelta(seconds=30)).isoformat()
    )
    await env.settle()

    inv = await env.bot.get_channel(ch.id).create_invite(max_age=30)
    await env.bot.get_channel(stage.id).create_instance(topic="Live")
    await alice.join_voice(vc)
    poll = Poll(
        question="Q",
        answers=[PollAnswer(answer_id=1, text="A")],
        expiry=env.backend.iso_after(30),
    )
    env.backend.create_message(ch.id, env.bot.user.id, "poll", poll=poll)
    cmd = env.backend.register_commands(env.guild.id, [{"name": "gonecmd", "description": "Gone"}])[0]
    env.guild.set_command_permissions(int(cmd["id"]), {ch: False})
    await env.settle()

    await env.bot.get_guild(env.guild.id).leave()
    await env.settle()

    with pytest.raises(discord.NotFound):
        await env.bot.fetch_webhook(hook.id)
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_invite(inv.code)
    assert stage.id not in env.backend.stage_instances
    assert env.guild.id not in env.backend.commands
    assert not any(gid == env.guild.id for gid, _ in env.backend.command_permissions)

    # Other guild's resources remain intact.
    assert (await env.bot.fetch_webhook(other_hook.id)).id == other_hook.id
    assert (await env.bot.fetch_invite(other_inv.code)).code == other_inv.code
    assert (other.id, int(other_cmd["id"])) in env.backend.command_permissions

    # Advancing time past all deadlines from the left guild emits nothing.
    events_before = len([e for e in env.backend.transcript if e[0] == "GATEWAY"])
    await env.advance_time(120)
    events_after = len([e for e in env.backend.transcript if e[0] == "GATEWAY"])
    assert events_after == events_before
