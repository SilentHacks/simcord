import base64
from datetime import timedelta

import discord
import pytest

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


async def logged(env, action=None):
    """Each entry as (action, reason), oldest first, as discord.py reads them."""
    guild = env.bot.get_guild(env.guild.id)
    return [
        (entry.action.name, entry.reason)
        async for entry in guild.audit_logs(limit=None, oldest_first=True)
        if action in (None, entry.action.name)
    ]


async def newest(env):
    guild = env.bot.get_guild(env.guild.id)
    (entry,) = [entry async for entry in guild.audit_logs(limit=1)]
    return entry


async def test_ban_records_audit_entry(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    target = env.guild.add_member(env.create_user("spammer"))
    await env.settle()

    member = guild.get_member(target.id)
    await member.ban(reason="spam")
    await env.settle()

    entries = [e async for e in guild.audit_logs(action=discord.AuditLogAction.ban)]
    assert len(entries) == 1
    assert entries[0].target.id == target.id
    assert entries[0].user.id == guild.me.id
    assert entries[0].reason == "spam"
    # The reason is also threaded into the ban record itself (S1 fix).
    assert env.guild.get_ban(target)["reason"] == "spam"


async def test_role_update_records_changes(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="VIP")
    await guild.get_member(alice.id).add_roles(role)
    await env.settle()

    entries = [e async for e in guild.audit_logs(action=discord.AuditLogAction.member_role_update)]
    assert entries
    assert entries[0].target.id == alice.id
    assert (entries[0].before.roles, entries[0].after.roles) == ([], [role])


async def test_audit_log_filters_by_user(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    a = env.guild.add_member(env.create_user("a"))
    b = env.guild.add_member(env.create_user("b"))
    await env.settle()
    await guild.get_member(a.id).kick()
    await guild.get_member(b.id).kick()
    await env.settle()

    # Every entry's executor is the bot; filtering by it returns both kicks.
    by_bot = [e async for e in guild.audit_logs(user=guild.me, action=discord.AuditLogAction.kick)]
    assert len(by_bot) == 2


async def test_audit_log_requires_view_audit_log(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    # Strip view_audit_log from every role (the bot's managed role is above the
    # bot itself, so it can't drop it over the API — set it on the backend).
    mask = ~discord.Permissions(view_audit_log=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask

    with pytest.raises(discord.Forbidden):
        _ = [e async for e in guild.audit_logs(limit=1)]


async def test_sample_bot_recent_bans_command(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    mod = env.guild.add_member(env.create_user("mod"))
    target = env.guild.add_member(env.create_user("troll"))
    await env.settle()
    await guild.get_member(target.id).ban(reason="spam")

    result = await mod.slash(channel, "recent-bans")
    assert "troll" in result.response.content


async def test_overwrite_entries_name_the_role_or_member(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    room = guild.get_channel(channel.id)
    off, on = (
        discord.PermissionOverwrite(send_messages=False),
        discord.PermissionOverwrite(send_messages=True),
    )
    helper = await guild.create_role(name="Helper")

    await room.set_permissions(helper, overwrite=off, reason="quiet hours")
    created = await newest(env)
    assert (created.action, created.reason) == (discord.AuditLogAction.overwrite_create, "quiet hours")
    assert (created.target, created.extra) == (room, helper)
    assert (created.after.id, created.after.deny) == (helper.id, off.pair()[1])

    await room.set_permissions(helper, overwrite=on)
    updated = await newest(env)
    assert updated.action is discord.AuditLogAction.overwrite_update
    assert (updated.before.allow, updated.after.allow) == (discord.Permissions.none(), on.pair()[0])
    assert (updated.before.deny, updated.after.deny) == (off.pair()[1], discord.Permissions.none())

    await room.set_permissions(helper, overwrite=None)
    assert (await newest(env)).action is discord.AuditLogAction.overwrite_delete

    member = guild.get_member(alice.id)
    await room.set_permissions(member, overwrite=off)
    assert (await newest(env)).extra == member


async def test_expression_webhook_invite_stage_and_automod_entries(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    room = guild.get_channel(channel.id)
    stage = guild.get_channel(env.guild.create_stage_channel("stage").id)

    hook = await room.create_webhook(name="news", reason="1")
    await hook.edit(name="alerts", reason="2")
    await hook.delete(reason="3")
    invite = await room.create_invite(max_uses=3, reason="4")
    entry = await newest(env)
    assert (entry.after.code, entry.after.max_uses, entry.after.channel) == (invite.code, 3, room)
    await invite.delete(reason="5")
    emoji = await guild.create_custom_emoji(name="hello", image=PNG, reason="6")
    await emoji.edit(name="hi", reason="7")
    entry = await newest(env)
    assert (entry.before.name, entry.after.name) == ("hello", "hi")
    await emoji.delete(reason="8")
    instance = await stage.create_instance(topic="a", reason="9")
    await instance.edit(topic="b", reason="10")
    assert (await newest(env)).extra.channel == stage
    await instance.delete(reason="11")
    rule = await guild.create_automod_rule(
        name="words",
        event_type=discord.AutoModRuleEventType.message_send,
        trigger=discord.AutoModTrigger(keyword_filter=["spam"]),
        actions=[discord.AutoModRuleAction()],
        reason="12",
    )
    await rule.edit(name="keywords", reason="13")
    assert (await newest(env)).target.id == rule.id
    await rule.delete(reason="14")

    assert await logged(env) == [
        (name, str(number))
        for number, name in enumerate(
            (
                "webhook_create webhook_update webhook_delete invite_create invite_delete "
                "emoji_create emoji_update emoji_delete "
                "stage_instance_create stage_instance_update stage_instance_delete "
                "automod_rule_create automod_rule_update automod_rule_delete"
            ).split(),
            start=1,
        )
    ]


async def test_threads_are_logged_as_threads(env, channel):
    room = env.bot.get_channel(channel.id)
    thread = await room.create_thread(name="t", type=discord.ChannelType.public_thread, reason="1")
    await thread.edit(name="t2", reason="2")
    entry = await newest(env)
    assert (entry.before.name, entry.after.name, entry.target.id) == ("t", "t2", thread.id)
    await thread.edit(archived=True, reason="3")
    assert (await newest(env)).after.archived is True
    await thread.delete(reason="4")
    assert await logged(env) == [
        ("thread_create", "1"),
        ("thread_update", "2"),
        ("thread_update", "3"),
        ("thread_delete", "4"),
    ]


async def test_member_entries_report_only_what_changed(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    await guild.me.edit(nick="helper", reason="own name")
    own = await newest(env)
    assert (own.target, own.before.nick, own.after.nick) == (guild.me, None, "helper")

    member = guild.get_member(alice.id)
    lounge = env.guild.create_voice_channel("lounge")
    await alice.join_voice(lounge)
    await env.settle()
    await member.edit(nick="ally", voice_channel=guild.get_channel(lounge.id))
    entry = await newest(env)
    # Alice was already in the lounge, so only the new nick is logged.
    assert (entry.action, entry.after.nick) == (discord.AuditLogAction.member_update, "ally")
    assert await logged(env, "member_move") == []

    await member.move_to(None)
    entry = await newest(env)
    assert (entry.action, entry.target, entry.extra.count) == (
        discord.AuditLogAction.member_disconnect,
        None,
        1,
    )


async def test_bulk_channel_moves_log_parents_and_positions_apart(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    other = env.guild.create_text_channel("other")
    category = env.guild.create_category("news")
    before = len(env.guild.audit_log())
    await env.bot.http.bulk_channel_update(
        guild.id,
        [
            {"id": channel.id, "position": 9, "parent_id": category.id},
            {"id": other.id, "position": 8},
        ],
        reason="tidy",
    )
    entries = env.guild.audit_log()[before:]
    assert [(e.action_type, e.target_id, e.options, e.reason) for e in entries] == [
        (11, channel.id, {}, "tidy"),
        (16, None, {"count": "2"}, "tidy"),
    ]
    assert [change["key"] for change in entries[0].changes] == ["parent_id"]


async def test_requests_that_change_nothing_are_not_logged(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    room = guild.get_channel(channel.id)
    member = guild.get_member(alice.id)
    role = await guild.create_role(name="Helper")
    await member.add_roles(role)
    event = await guild.create_scheduled_event(
        name="meet",
        start_time=env.now() + timedelta(hours=1),
        end_time=env.now() + timedelta(hours=2),
        entity_type=discord.EntityType.external,
        location="park",
        privacy_level=discord.PrivacyLevel.guild_only,
    )
    hook = await room.create_webhook(name="news")
    before = await logged(env)

    await room.edit(name="general")
    await role.edit(name="Helper")
    await member.add_roles(role)
    await member.edit(nick=None)
    await event.edit(name="meet")
    await hook.edit(name="news")
    await room.set_permissions(role, overwrite=None)
    assert await guild.prune_members(days=7) == 0
    assert await logged(env) == before


async def test_refused_requests_are_not_logged(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    room = guild.get_channel(channel.id)
    await guild.me.edit(nick="helper")
    before = await logged(env)
    with pytest.raises(discord.HTTPException):
        await env.bot.http.edit_channel(room.id, name="ok", rate_limit_per_user=-1)
    with pytest.raises(discord.HTTPException):
        await guild.me.edit(nick="x" * 33)
    with pytest.raises(discord.NotFound):
        await env.bot.http.delete_invite("missing")
    assert await logged(env) == before


async def test_builders_and_simulated_members_are_not_logged(env, channel, alice):
    message = await alice.send(channel, "hello")
    env.guild.create_role("Helper")
    env.guild.create_text_channel("other")
    room = env.bot.get_channel(channel.id)
    await room.get_partial_message(message.id).delete()
    # A bot that deletes a single message is not logged either.
    assert env.guild.audit_log() == []


async def test_a_webhook_token_edit_is_logged_without_a_user(env, channel):
    room = env.bot.get_channel(channel.id)
    hook = await room.create_webhook(name="news")
    await discord.Webhook.partial(hook.id, hook.token, session=env.bot.http._HTTPClient__session).edit(
        name="alerts", reason="rename"
    )
    entry = env.guild.audit_log()[-1]
    assert (entry.action_type, entry.user_id, entry.reason) == (51, None, "rename")


async def test_the_audit_log_includes_users_named_only_in_changes(env, channel, alice):
    room = env.bot.get_channel(channel.id)
    guest = env.guild.add_member(env.create_user("guest"))
    invite = env.backend.create_invite(room.id, alice.id)
    await room.edit(overwrites={room.guild.get_member(guest.id): discord.PermissionOverwrite(connect=True)})
    await env.bot.http.delete_invite(invite.code)
    env.backend.remove_member(env.guild.id, alice.id)
    env.backend.remove_member(env.guild.id, guest.id)
    await env.settle()

    log = await env.bot.http.request(discord.http.Route("GET", f"/guilds/{env.guild.id}/audit-logs"))
    assert {user["id"] for user in log["users"]} == {str(env.bot.user.id), str(alice.id), str(guest.id)}
    assert (await newest(env)).target.inviter.id == alice.id


async def test_the_audit_log_names_webhooks_without_their_tokens(env, channel):
    hook = await env.bot.get_channel(channel.id).create_webhook(name="news")
    log = await env.bot.http.request(discord.http.Route("GET", f"/guilds/{env.guild.id}/audit-logs"))
    assert [webhook["id"] for webhook in log["webhooks"]] == [str(hook.id)]
    assert "token" not in log["webhooks"][0]


async def test_removing_an_unknown_role_is_refused_even_for_the_owner(env, channel, alice):
    env.backend.get_guild(env.guild.id).owner_id = env.bot.user.id
    member = env.bot.get_guild(env.guild.id).get_member(alice.id)
    with pytest.raises(discord.NotFound) as caught:
        await member.remove_roles(discord.Object(999))
    assert caught.value.code == 10011
    assert env.guild.audit_log() == []
