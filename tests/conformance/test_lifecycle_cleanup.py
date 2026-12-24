"""Conformance table for parent/child lifecycle clean-up and dangling-ID guard.

Each row builds a parent and its dependent child(ren), removes/expires/leaves
the parent through a real route where one exists, verifies bot-visible
list/fetch/execute results, stored backend state, and a restarted bot, and
finally runs ``assert_no_dangling_ids`` over the entire backend store.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from typing import Any

import discord
import pytest
from discord.ext import commands
from discord.http import Route
from sortedcontainers import SortedList

import simcord
from simcord.backend import models
from simcord.backend._deadlines import Deadlines
from simcord.backend.models import Poll, PollAnswer
from simcord.backend.state import Backend
from simcord.enums import ChannelType, OverwriteType


def _make_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.members = True
    return commands.Bot(command_prefix="!", intents=intents)


async def _api(bot: commands.Bot, method: str, path: str, **kwargs: Any) -> Any:
    return await bot.http.request(Route(method, path), **kwargs)


def assert_no_dangling_ids(backend: Backend) -> None:
    """Walk every backend store and fail if any live ID points at a missing target.

    Allowlist — references Discord intentionally preserves after target removal:
    - ``AuditLogEntry.target_id``: audit records keep historical target IDs.
    - ``Channel.last_message_id``: Discord docs note this may point to a deleted message.
    - ``Guild.bans``: keyed by user ID (not a current member) by design.
    - Historical creator/owner user IDs (``Channel.owner_id``, ``ScheduledEvent.creator_id``,
      ``GuildEmoji.user_id``, ``Sticker.user_id``, ``AutoModRule.creator_id``,
      ``Webhook.creator_id``, ``Invite.inviter_id``): users persist in ``backend.users``
      even after leaving a guild.
    - ``Webhook.source_channel_id``: a channel follower outlives the channel it follows;
      its payload then leaves the source out, as Discord documents.
    - Historical ``Message`` metadata (``author_id``, ``webhook_id``, mentions,
      ``reference``/``reply_author_id``/``snapshots``/``system_metadata``, reaction/poll
      voter user IDs, sticker snapshots): messages preserve historical links.
    - ``ScheduledEvent.user_ids``: Discord's ``Get Guild Scheduled Event Users`` docs
      specify ``member`` is included "if it exists", so departed users' subscriber IDs
      remain valid user references in ``backend.users``.
    - ``Channel.slowmode_until``: keyed by user ID (persists in ``backend.users``).
    - ``Channel.overwrites`` of type ``MEMBER``: keyed by user ID (persists in ``backend.users``).
    - ``Command`` permission entries of type ``2`` (user): keyed by user ID.
    - ``Backend.interactions``: short-lived/historical interaction records.
    - ``Backend.entitlements`` and ``Backend.subscriptions``: application-scoped billing
      records and tombstones (survive leaving a guild). Their user and guild IDs may
      name owners that this Env never created.
    - ``Backend.cdn`` and ``Backend._reserved_ids``: immutable blobs and snowflake registry.
    """
    errors: list[str] = []

    live_command_ids: dict[int | None, set[int]] = {
        scope: {int(cmd["id"]) for cmd in cmds.values()} for scope, cmds in backend.commands.items()
    }
    global_command_ids = live_command_ids.get(None, set())

    # ----------------------------------------------------------------- guilds
    for gid, guild in backend.guilds.items():
        if guild.id != gid:
            errors.append(f"guilds[{gid}].id == {guild.id}")
        if guild.owner_id not in backend.users:
            errors.append(f"guild {gid} owner_id {guild.owner_id} missing from users")
        for attr in ("afk_channel_id", "system_channel_id", "rules_channel_id", "public_updates_channel_id"):
            cid = getattr(guild, attr)
            if cid is not None and (cid not in backend.channels or cid not in guild.channel_ids):
                errors.append(f"guild {gid}.{attr} = {cid} missing from guild channels")
        if guild.vanity_url_code is not None:
            inv = backend.invites.get(guild.vanity_url_code)
            if inv is None or inv.guild_id != gid:
                errors.append(f"guild {gid}.vanity_url_code = {guild.vanity_url_code!r} missing from invites")
        for cid in guild.channel_ids:
            ch = backend.channels.get(cid)
            if ch is None or ch.guild_id != gid:
                errors.append(f"guild {gid}.channel_ids contains missing/foreign channel {cid}")
        for tid in guild.thread_ids:
            th = backend.channels.get(tid)
            if th is None or th.guild_id != gid or not th.is_thread:
                errors.append(f"guild {gid}.thread_ids contains missing/non-thread {tid}")
        for uid, member in guild.members.items():
            if uid not in backend.users:
                errors.append(f"guild {gid}.members[{uid}] missing from users")
            for rid in member.role_ids:
                if rid not in guild.roles:
                    errors.append(f"guild {gid}.members[{uid}].role_ids contains deleted role {rid}")
        for uid in guild.bans:
            if uid not in backend.users:
                errors.append(f"guild {gid}.bans[{uid}] missing from users")
        for entry in guild.audit_log_entries:
            if entry.user_id not in backend.users:
                errors.append(f"guild {gid}.audit_log[{entry.id}].user_id {entry.user_id} missing")
        for eid, event in guild.scheduled_events.items():
            if event.guild_id != gid:
                errors.append(f"guild {gid}.scheduled_events[{eid}].guild_id == {event.guild_id}")
            if event.creator_id not in backend.users:
                errors.append(f"guild {gid}.scheduled_events[{eid}].creator_id {event.creator_id} missing")
            if event.channel_id is not None:
                ch = backend.channels.get(event.channel_id)
                if ch is None or ch.guild_id != gid:
                    errors.append(
                        f"guild {gid}.scheduled_events[{eid}].channel_id {event.channel_id} missing"
                    )
            for sub_uid in event.user_ids:
                if sub_uid not in backend.users:
                    errors.append(
                        f"guild {gid}.scheduled_events[{eid}].user_ids contains missing user {sub_uid}"
                    )
        for uid, vs in guild.voice_states.items():
            if vs.guild_id != gid or vs.user_id != uid:
                errors.append(f"guild {gid}.voice_states[{uid}] identity mismatch")
            if uid not in guild.members:
                errors.append(f"guild {gid}.voice_states[{uid}] is not a member")
            if vs.channel_id is None or vs.channel_id not in backend.channels:
                errors.append(f"guild {gid}.voice_states[{uid}].channel_id {vs.channel_id} missing")
            elif backend.channels[vs.channel_id].guild_id != gid:
                errors.append(f"guild {gid}.voice_states[{uid}].channel_id {vs.channel_id} foreign")
        for emoji in guild.emojis.values():
            if emoji.user_id not in backend.users:
                errors.append(f"guild {gid}.emojis[{emoji.id}].user_id {emoji.user_id} missing")
            for rid in emoji.role_ids:
                if rid not in guild.roles:
                    errors.append(f"guild {gid}.emojis[{emoji.id}].role_ids contains deleted role {rid}")
        for sticker in guild.stickers.values():
            if sticker.guild_id != gid:
                errors.append(f"guild {gid}.stickers[{sticker.id}].guild_id == {sticker.guild_id}")
            if sticker.user_id not in backend.users:
                errors.append(f"guild {gid}.stickers[{sticker.id}].user_id {sticker.user_id} missing")
        for rule in guild.auto_mod_rules.values():
            if rule.guild_id != gid:
                errors.append(f"guild {gid}.auto_mod_rules[{rule.id}].guild_id == {rule.guild_id}")
            if rule.creator_id not in backend.users:
                errors.append(f"guild {gid}.auto_mod_rules[{rule.id}].creator_id {rule.creator_id} missing")
            for rid in rule.exempt_roles:
                if rid not in guild.roles:
                    errors.append(
                        f"guild {gid}.auto_mod_rules[{rule.id}].exempt_roles contains deleted role {rid}"
                    )
            for cid in rule.exempt_channels:
                if cid not in backend.channels or backend.channels[cid].guild_id != gid:
                    errors.append(
                        f"guild {gid}.auto_mod_rules[{rule.id}].exempt_channels contains deleted channel {cid}"
                    )
            for action in rule.actions:
                meta = action.get("metadata") or {}
                if "channel_id" in meta and meta["channel_id"] is not None:
                    acid = int(meta["channel_id"])
                    if acid not in backend.channels or backend.channels[acid].guild_id != gid:
                        errors.append(
                            f"guild {gid}.auto_mod_rules[{rule.id}].actions channel_id {acid} missing"
                        )

    # --------------------------------------------------------------- channels
    for cid, channel in backend.channels.items():
        if channel.id != cid:
            errors.append(f"channels[{cid}].id == {channel.id}")
        if channel.guild_id is not None:
            guild = backend.guilds.get(channel.guild_id)
            if guild is None:
                errors.append(f"channels[{cid}].guild_id {channel.guild_id} missing from guilds")
            else:
                expected_list = guild.thread_ids if channel.is_thread else guild.channel_ids
                if cid not in expected_list:
                    errors.append(f"channels[{cid}] missing from guild {channel.guild_id} list")
                for ov in channel.overwrites:
                    if ov.type == OverwriteType.ROLE and ov.target_id not in guild.roles:
                        errors.append(f"channels[{cid}].overwrites contains deleted role {ov.target_id}")
                    elif ov.type == OverwriteType.MEMBER and ov.target_id not in backend.users:
                        errors.append(f"channels[{cid}].overwrites contains missing user {ov.target_id}")
                for uid in channel.thread_members:
                    if uid not in guild.members:
                        errors.append(f"channels[{cid}].thread_members contains non-member {uid}")
        if channel.parent_id is not None:
            parent = backend.channels.get(channel.parent_id)
            if parent is None or parent.guild_id != channel.guild_id:
                errors.append(f"channels[{cid}].parent_id {channel.parent_id} missing/foreign")
        for uid in channel.recipient_ids:
            if uid not in backend.users:
                errors.append(f"channels[{cid}].recipient_ids contains missing user {uid}")
        if channel.owner_id is not None and channel.owner_id not in backend.users:
            errors.append(f"channels[{cid}].owner_id {channel.owner_id} missing")

    # ------------------------------------------------------------ dm_channels
    for uid, cid in backend.dm_channels.items():
        if uid not in backend.users:
            errors.append(f"dm_channels[{uid}] user missing")
        ch = backend.channels.get(cid)
        if ch is None or ch.type != ChannelType.DM:
            errors.append(f"dm_channels[{uid}] -> {cid} missing or non-DM")

    # --------------------------------------------------------------- messages
    all_live_msg_ids: set[int] = set()
    for cid, msg_map in backend.messages.items():
        if cid not in backend.channels:
            errors.append(f"messages[{cid}] channel missing")
        for mid, msg in msg_map.items():
            all_live_msg_ids.add(mid)
            if msg.channel_id != cid or msg.id != mid:
                errors.append(f"messages[{cid}][{mid}] identity mismatch")
            if msg.application_id not in (None, backend.application_id):
                errors.append(f"messages[{cid}][{mid}].application_id {msg.application_id} foreign")
            if msg.author_id not in backend.users:
                errors.append(f"messages[{cid}][{mid}].author_id {msg.author_id} missing")

    for (cid, _owner, _pinned), mids in backend._message_ids.items():
        if cid not in backend.channels:
            errors.append(f"_message_ids key channel {cid} missing")
        channel_msgs = backend.messages.get(cid, {})
        for mid in mids:
            if mid not in channel_msgs:
                errors.append(f"_message_ids[{cid}] contains missing message {mid}")

    # ------------------------------------------------------- webhooks/invites
    for wid, wh in backend.webhooks.items():
        if wh.channel_id not in backend.channels:
            errors.append(f"webhooks[{wid}].channel_id {wh.channel_id} missing")
        if wh.guild_id is not None and wh.guild_id not in backend.guilds:
            errors.append(f"webhooks[{wid}].guild_id {wh.guild_id} missing")
        if wh.application_id not in (None, backend.application_id):
            errors.append(f"webhooks[{wid}].application_id {wh.application_id} foreign")
        if (wh.source_channel_id is None) != (wh.token is not None):
            errors.append(f"webhooks[{wid}] has a token only if it is not a channel follower")
        if wh.token is not None and backend.webhook_tokens.get(wh.token) != wid:
            errors.append(f"webhooks[{wid}] missing from webhook_tokens")
    for token, wid in backend.webhook_tokens.items():
        if wid not in backend.webhooks:
            errors.append(f"webhook_tokens[{token!r}] -> {wid} missing from webhooks")

    for code, inv in backend.invites.items():
        if inv.guild_id not in backend.guilds:
            errors.append(f"invites[{code!r}].guild_id {inv.guild_id} missing")
        ch = backend.channels.get(inv.channel_id)
        if ch is None or ch.guild_id != inv.guild_id:
            errors.append(f"invites[{code!r}].channel_id {inv.channel_id} missing/foreign")
        if inv.inviter_id not in backend.users:
            errors.append(f"invites[{code!r}].inviter_id {inv.inviter_id} missing")

    # -------------------------------------------------------- stage instances
    for cid, si in backend.stage_instances.items():
        if si.channel_id != cid or cid not in backend.channels:
            errors.append(f"stage_instances[{cid}] channel missing")
        if si.guild_id not in backend.guilds:
            errors.append(f"stage_instances[{cid}].guild_id {si.guild_id} missing")
        elif si.scheduled_event_id is not None:
            if si.scheduled_event_id not in backend.guilds[si.guild_id].scheduled_events:
                errors.append(f"stage_instances[{cid}].scheduled_event_id {si.scheduled_event_id} missing")

    # ---------------------------------------------------- commands & overrides
    for scope in backend.commands:
        if scope is not None and scope not in backend.guilds:
            errors.append(f"commands[{scope}] guild missing")
    for (gid, cmd_id), entries in backend.command_permissions.items():
        guild = backend.guilds.get(gid)
        if guild is None:
            errors.append(f"command_permissions[({gid}, {cmd_id})] guild missing")
            continue
        valid_cmd_ids = global_command_ids | live_command_ids.get(gid, set()) | {backend.application_id}
        if cmd_id not in valid_cmd_ids:
            errors.append(f"command_permissions[({gid}, {cmd_id})] command missing")
        for entry in entries:
            tid = int(entry["id"])
            ttype = int(entry["type"])
            if ttype == 1 and tid not in guild.roles:
                errors.append(f"command_permissions[({gid}, {cmd_id})] deleted role {tid}")
            elif ttype == 2 and tid not in backend.users:
                errors.append(f"command_permissions[({gid}, {cmd_id})] missing user {tid}")
            elif ttype == 3 and tid != gid - 1:
                ch = backend.channels.get(tid)
                if ch is None or ch.guild_id != gid:
                    errors.append(f"command_permissions[({gid}, {cmd_id})] deleted channel {tid}")

    # ------------------------------------------ ordering indexes & deadlines
    for gid in backend._guild_order:
        if gid not in backend.guilds:
            errors.append(f"_guild_order contains deleted guild {gid}")
    for cid in backend._channel_order:
        if cid not in backend.channels:
            errors.append(f"_channel_order contains deleted channel {cid}")
    for mid in backend._message_order:
        if mid not in all_live_msg_ids:
            errors.append(f"_message_order contains deleted message {mid}")
    all_event_ids = {eid for g in backend.guilds.values() for eid in g.scheduled_events}
    for eid in backend._event_order:
        if eid not in all_event_ids:
            errors.append(f"_event_order contains deleted event {eid}")
    for code in backend._invite_order:
        if code not in backend.invites:
            errors.append(f"_invite_order contains deleted invite {code!r}")

    for cid, mid in backend._poll_deadlines._live:
        msg = backend.messages.get(cid, {}).get(mid)
        if msg is None or msg.poll is None or msg.poll.finalized:
            errors.append(f"_poll_deadlines contains stale ({cid}, {mid})")
    for gid, eid in backend._event_deadlines._live:
        guild = backend.guilds.get(gid)
        if guild is None or eid not in guild.scheduled_events:
            errors.append(f"_event_deadlines contains stale ({gid}, {eid})")
    for code in backend._invite_deadlines._live:
        inv = backend.invites.get(code)
        if inv is None or inv.expires_at is None:
            errors.append(f"_invite_deadlines contains stale {code!r}")
    for tid in backend._thread_deadlines._live:
        thread = backend.channels.get(tid)
        if thread is None or thread.thread_metadata is None or thread.thread_metadata.archived:
            errors.append(f"_thread_deadlines contains stale {tid}")

    # ---------------------------------------------------- interactions & SKUs
    for token, iid in backend.interaction_tokens.items():
        if iid not in backend.interactions:
            errors.append(f"interaction_tokens[{token!r}] -> {iid} missing")
    for eid, ent in backend.entitlements.items():
        if ent.sku_id not in backend.skus:
            errors.append(f"entitlements[{eid}].sku_id {ent.sku_id} missing")
    for sid, sub in backend.subscriptions.items():
        for sku_id in (*sub.sku_ids, *(sub.renewal_sku_ids or ())):
            if sku_id not in backend.skus:
                errors.append(f"subscriptions[{sid}] SKU {sku_id} missing")
        for eid in sub.entitlement_ids:
            if eid not in backend.entitlements:
                errors.append(f"subscriptions[{sid}].entitlement_ids {eid} missing")
        if sid not in backend._subscription_users.get(sub.user_id, ()):
            errors.append(f"subscriptions[{sid}] missing from user {sub.user_id}'s index")
    for uid, sids in backend._subscription_users.items():
        for sid in sids:
            if sid not in backend.subscriptions:
                errors.append(f"_subscription_users[{uid}] contains missing {sid}")

    assert not errors, "Dangling backend IDs found:\n  " + "\n  ".join(errors)


# ============================================================ lifecycle rows


async def _row_category_deleted(env: simcord.Env) -> None:
    guild = env.create_guild("CatGuild")
    cat = guild.create_category("Docs")
    role = guild.create_role("Reader")
    child = guild.create_text_channel(
        "guides",
        category=cat,
        overwrites={role: discord.PermissionOverwrite(send_messages=False)},
    )
    await env.settle()

    await env.bot.get_channel(cat.id).delete()
    await env.settle()

    fetched = await env.bot.fetch_channel(child.id)
    assert fetched.category_id is None
    assert len(fetched.overwrites) == 1
    updates = [p["id"] for k, n, p in env.backend.transcript if k == "GATEWAY" and n == "CHANNEL_UPDATE"]
    assert str(child.id) in updates
    assert env.backend.get_channel(child.id).parent_id is None

    await env.restart_bot(_make_bot())
    restarted = env.bot.get_channel(child.id)
    assert restarted is not None and restarted.category_id is None


async def _row_channel_deleted_threads(env: simcord.Env) -> None:
    guild = env.create_guild("ThreadGuild")
    ch = guild.create_text_channel("forum-like")
    alice = guild.add_member(env.create_user("alice"))
    await env.settle()

    thread = await env.bot.get_channel(ch.id).create_thread(
        name="topic", type=discord.ChannelType.public_thread
    )
    env.backend.add_thread_member(thread.id, alice.id)
    poll = Poll(
        question="Q?",
        answers=[PollAnswer(answer_id=1, text="Yes")],
        expiry=env.backend.iso_after(30),
    )
    env.backend.create_message(thread.id, env.bot.user.id, "poll", poll=poll)
    await env.settle()

    await env.bot.get_channel(ch.id).delete()
    await env.settle()

    assert env.bot.get_channel(thread.id) is None
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_channel(thread.id)
    assert thread.id not in env.backend.channels
    assert thread.id not in env.backend.get_guild(guild.id).thread_ids

    # Poll deadline in deleted thread must not fire.
    await env.advance_time(60)
    await env.restart_bot(_make_bot())
    assert env.bot.get_channel(thread.id) is None
    assert list(env.bot.get_guild(guild.id).threads) == []


async def _row_channel_deleted_webhooks(env: simcord.Env) -> None:
    guild = env.create_guild("HookGuild")
    ch = guild.create_text_channel("alerts")
    hook = guild.create_webhook(ch, name="Alerts")
    await env.settle()

    await env.bot.get_channel(ch.id).delete()
    await env.settle()

    g = env.bot.get_guild(guild.id)
    assert await g.webhooks() == []
    with pytest.raises(discord.NotFound) as exc:
        await env.bot.fetch_webhook(hook.id)
    assert exc.value.code == 10015
    with pytest.raises(discord.NotFound) as exec_exc:
        await _api(env.bot, "POST", f"/webhooks/{hook.id}/{hook._webhook.token}", json={"content": "hi"})
    assert exec_exc.value.code == 10015
    assert hook.id not in env.backend.webhooks

    await env.restart_bot(_make_bot())
    assert await env.bot.get_guild(guild.id).webhooks() == []


async def _row_channel_deleted_invites(env: simcord.Env) -> None:
    guild = env.create_guild("InvGuild")
    ch = guild.create_text_channel("welcome")
    guild.set_vanity_url("vanity-code")
    await env.settle()
    inv = await env.bot.get_channel(ch.id).create_invite(max_age=300)
    await env.settle()

    await env.bot.get_channel(ch.id).delete()
    await env.settle()

    assert await env.bot.get_guild(guild.id).invites() == []
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_invite(inv.code)
    assert inv.code not in env.backend.invites
    assert env.backend.get_guild(guild.id).vanity_url_code is None

    await env.restart_bot(_make_bot())
    assert await env.bot.get_guild(guild.id).invites() == []


async def _row_channel_deleted_stage_instance(env: simcord.Env) -> None:
    guild = env.create_guild("StageGuild")
    stage = guild.create_stage_channel("town-hall")
    await env.settle()
    await env.bot.get_channel(stage.id).create_instance(topic="Update")
    await env.settle()

    await env.bot.get_channel(stage.id).delete()
    await env.settle()

    assert stage.id not in env.backend.stage_instances
    with pytest.raises(discord.NotFound):
        await _api(env.bot, "GET", f"/stage-instances/{stage.id}")

    await env.restart_bot(_make_bot())
    assert list(env.bot.get_guild(guild.id).stage_instances) == []


async def _row_channel_deleted_scheduled_events(env: simcord.Env) -> None:
    guild = env.create_guild("EventGuild")
    vc = guild.create_voice_channel("stage-vc")
    ev = guild.create_scheduled_event(
        "Talk",
        channel=vc,
        start_time=(env.now() + timedelta(hours=1)).isoformat(),
    )
    await env.settle()

    await env.bot.get_channel(vc.id).delete()
    await env.settle()

    assert await env.bot.get_guild(guild.id).fetch_scheduled_events() == []
    with pytest.raises(discord.NotFound):
        await env.bot.get_guild(guild.id).fetch_scheduled_event(ev.id)
    assert ev.id not in env.backend.get_guild(guild.id).scheduled_events

    await env.advance_time(7200)
    await env.restart_bot(_make_bot())
    assert list(env.bot.get_guild(guild.id).scheduled_events) == []


async def _row_channel_deleted_voice_occupants(env: simcord.Env) -> None:
    guild = env.create_guild("VoiceDelGuild")
    vc = guild.create_voice_channel("lounge")
    alice = guild.add_member(env.create_user("alice"))
    await env.settle()
    await alice.join_voice(vc)

    await env.bot.get_channel(vc.id).delete()
    await env.settle()

    assert guild.voice_states() == {}
    assert env.bot.get_guild(guild.id).get_member(alice.id).voice is None
    with pytest.raises(discord.HTTPException) as exc:
        await env.bot.http.get_voice_state(guild.id, alice.id)
    assert exc.value.code == 40032

    await env.restart_bot(_make_bot())
    assert env.bot.get_guild(guild.id).get_member(alice.id).voice is None


async def _row_channel_deleted_messages_and_polls(env: simcord.Env) -> None:
    guild = env.create_guild("MsgGuild")
    ch = guild.create_text_channel("chat")
    await env.settle()
    poll = Poll(
        question="Pick",
        answers=[PollAnswer(answer_id=1, text="A")],
        expiry=env.backend.iso_after(30),
    )
    env.backend.create_message(ch.id, env.bot.user.id, "hi", poll=poll)
    await env.settle()

    await env.bot.get_channel(ch.id).delete()
    await env.settle()

    assert ch.id not in env.backend.messages
    updates_before = sum(1 for k, n, _ in env.backend.transcript if k == "GATEWAY" and n == "MESSAGE_UPDATE")
    await env.advance_time(60)
    updates_after = sum(1 for k, n, _ in env.backend.transcript if k == "GATEWAY" and n == "MESSAGE_UPDATE")
    assert updates_after == updates_before

    await env.restart_bot(_make_bot())
    assert env.bot.get_channel(ch.id) is None


async def _row_channel_deleted_guild_settings_and_automod(env: simcord.Env) -> None:
    guild = env.create_guild("SettingsGuild")
    sys_ch = guild.create_text_channel("system")
    afk_ch = guild.create_voice_channel("afk")
    await env.settle()

    await env.bot.get_guild(guild.id).edit(
        system_channel=env.bot.get_channel(sys_ch.id),
        afk_channel=env.bot.get_channel(afk_ch.id),
    )
    env.backend.edit_guild(
        guild.id,
        {"rules_channel_id": sys_ch.id, "public_updates_channel_id": sys_ch.id},
    )
    rule = await _api(
        env.bot,
        "POST",
        f"/guilds/{guild.id}/auto-moderation/rules",
        json={
            "name": "Filter",
            "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"keyword_filter": ["bad"]},
            "actions": [
                {"type": 1},
                {"type": 2, "metadata": {"channel_id": str(sys_ch.id)}},
            ],
            "exempt_channels": [str(sys_ch.id)],
        },
    )
    cmd = env.backend.register_commands(guild.id, [{"name": "ping", "description": "Ping"}])[0]
    guild.set_command_permissions(int(cmd["id"]), {sys_ch: False})
    await env.settle()

    await env.bot.get_channel(sys_ch.id).delete()
    await env.bot.get_channel(afk_ch.id).delete()
    await env.settle()

    raw_guild = await _api(env.bot, "GET", f"/guilds/{guild.id}")
    assert raw_guild["system_channel_id"] is None
    assert raw_guild["afk_channel_id"] is None
    assert raw_guild["rules_channel_id"] is None
    assert raw_guild["public_updates_channel_id"] is None

    fetched_rule = await _api(env.bot, "GET", f"/guilds/{guild.id}/auto-moderation/rules/{rule['id']}")
    assert fetched_rule["exempt_channels"] == []
    assert all(a["type"] != 2 for a in fetched_rule["actions"])
    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )

    await env.restart_bot(_make_bot())
    g = env.bot.get_guild(guild.id)
    assert g.system_channel is None and g.afk_channel is None
    assert g.rules_channel is None and g.public_updates_channel is None


async def _row_thread_deleted(env: simcord.Env) -> None:
    guild = env.create_guild("ThreadDelGuild")
    ch = guild.create_text_channel("general")
    alice = guild.add_member(env.create_user("alice"))
    await env.settle()

    thread = await env.bot.get_channel(ch.id).create_thread(
        name="ephemeral-chat", type=discord.ChannelType.public_thread
    )
    env.backend.add_thread_member(thread.id, alice.id)
    await thread.send("hello")
    await env.settle()

    await thread.delete()
    await env.settle()

    assert thread.id not in env.backend.channels
    assert thread.id not in env.backend.messages
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_channel(thread.id)

    await env.restart_bot(_make_bot())
    assert env.bot.get_channel(thread.id) is None


async def _check_member_removal(
    env: simcord.Env,
    remove_fn: Callable[[simcord.Env, Any, Any], Awaitable[None]],
) -> None:
    guild = env.create_guild("MemberRemGuild")
    ch = guild.create_text_channel("general")
    vc = guild.create_voice_channel("voice")
    alice = guild.add_member(env.create_user("alice"))
    ev = guild.create_scheduled_event(
        "Meet",
        channel=vc,
        start_time=(env.now() + timedelta(hours=1)).isoformat(),
    )
    await env.settle()

    thread = await env.bot.get_channel(ch.id).create_thread(name="t", type=discord.ChannelType.public_thread)
    env.backend.add_thread_member(thread.id, alice.id)
    await alice.join_voice(vc)
    await alice.subscribe_event(ev)

    await remove_fn(env, guild, alice)
    await env.settle()

    assert alice.id not in guild.voice_states()
    assert alice.id not in env.backend.get_channel(thread.id).thread_members
    with pytest.raises(discord.HTTPException) as exc:
        await env.bot.http.get_voice_state(guild.id, alice.id)
    assert exc.value.code == 40032

    await env.restart_bot(_make_bot())
    assert env.bot.get_guild(guild.id).get_member(alice.id) is None
    assert alice.id not in {m.id for m in await env.bot.get_channel(thread.id).fetch_members()}


async def _row_member_kicked(env: simcord.Env) -> None:
    await _check_member_removal(
        env,
        lambda e, g, a: e.bot.get_guild(g.id).kick(discord.Object(a.id)),
    )


async def _row_member_banned(env: simcord.Env) -> None:
    await _check_member_removal(
        env,
        lambda e, g, a: e.bot.get_guild(g.id).ban(discord.Object(a.id)),
    )


async def _row_member_pruned(env: simcord.Env) -> None:
    await _check_member_removal(
        env,
        lambda e, g, _a: e.bot.get_guild(g.id).prune_members(days=7),
    )


async def _row_member_left(env: simcord.Env) -> None:
    async def _leave(_e: simcord.Env, g: Any, a: Any) -> None:
        g.remove_member(a)

    await _check_member_removal(env, _leave)


async def _row_role_deleted(env: simcord.Env) -> None:
    guild = env.create_guild("RoleDelGuild")
    role = guild.create_role("Mod")
    alice = guild.add_member(env.create_user("alice"), roles=[role])
    ch = guild.create_text_channel(
        "staff",
        overwrites={role: discord.PermissionOverwrite(send_messages=True)},
    )
    emoji = env.backend.create_emoji(guild.id, "badge", env.bot.user.id, role_ids=[role.id])
    rule = await _api(
        env.bot,
        "POST",
        f"/guilds/{guild.id}/auto-moderation/rules",
        json={
            "name": "Filter",
            "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"keyword_filter": ["bad"]},
            "actions": [{"type": 1}],
            "exempt_roles": [str(role.id)],
        },
    )
    cmd = env.backend.register_commands(guild.id, [{"name": "mod", "description": "Mod"}])[0]
    guild.set_command_permissions(int(cmd["id"]), {role: True})
    await env.settle()

    await env.bot.get_guild(guild.id).get_role(role.id).delete()
    await env.settle()

    assert role.id not in env.backend.get_member(guild.id, alice.id).role_ids
    fetched_ch = await env.bot.fetch_channel(ch.id)
    assert all(target.id != role.id for target in fetched_ch.overwrites)
    fetched_emoji = await env.bot.get_guild(guild.id).fetch_emoji(emoji.id)
    assert fetched_emoji.roles == []
    fetched_rule = await _api(env.bot, "GET", f"/guilds/{guild.id}/auto-moderation/rules/{rule['id']}")
    assert fetched_rule["exempt_roles"] == []
    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )

    await env.restart_bot(_make_bot())
    g = env.bot.get_guild(guild.id)
    assert g.get_role(role.id) is None
    assert all(target.id != role.id for target in g.get_channel(ch.id).overwrites)


async def _row_guild_left(env: simcord.Env) -> None:
    guild = env.create_guild("LeaveGuild")
    ch = guild.create_text_channel("general")
    vc = guild.create_voice_channel("voice")
    stage = guild.create_stage_channel("stage")
    alice = guild.add_member(env.create_user("alice"))
    hook = guild.create_webhook(ch, "Alerts")
    guild.create_scheduled_event(
        "Meet",
        channel=vc,
        start_time=(env.now() + timedelta(seconds=30)).isoformat(),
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
    cmd = env.backend.register_commands(guild.id, [{"name": "local", "description": "Local"}])[0]
    guild.set_command_permissions(int(cmd["id"]), {alice: True})
    await env.settle()

    await env.bot.get_guild(guild.id).leave()
    await env.settle()

    assert env.bot.get_guild(guild.id) is None
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_webhook(hook.id)
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_invite(inv.code)
    assert not env.backend.webhooks
    assert not env.backend.invites
    assert not env.backend.stage_instances
    assert guild.id not in env.backend.commands
    assert not any(gid == guild.id for gid, _ in env.backend.command_permissions)

    # Pending deadlines must not fire after leaving the guild.
    events_before = len([e for e in env.backend.transcript if e[0] == "GATEWAY"])
    await env.advance_time(120)
    events_after = len([e for e in env.backend.transcript if e[0] == "GATEWAY"])
    assert events_after == events_before

    await env.restart_bot(_make_bot())
    assert env.bot.get_guild(guild.id) is None


async def _row_guild_left_keeps_subscriptions(env: simcord.Env) -> None:
    guild = env.create_guild("Subscribed")
    buyer = env.create_user("Buyer")
    basic, plus = env.create_sku("Basic"), env.create_sku("Plus")
    sub = await env.create_subscription(basic, buyer, guild=guild)
    await sub.schedule_renewal_skus([plus])
    assert_no_dangling_ids(env.backend)
    await env.bot.get_guild(guild.id).leave()
    # Billing records belong to the application and outlive its place in the server.
    assert [item.id async for item in basic.snapshot().subscriptions(user=buyer)] == [sub.id]
    await sub.renew()
    await sub.delete()


async def _row_command_deleted(env: simcord.Env) -> None:
    guild = env.create_guild("CmdDelGuild")
    role = guild.create_role("Users")
    cmd = env.backend.register_commands(guild.id, [{"name": "ping", "description": "Ping"}])[0]
    cmd_id = int(cmd["id"])
    guild.set_command_permissions(cmd_id, {role: True})
    await env.settle()

    await _api(
        env.bot, "DELETE", f"/applications/{env.bot.application_id}/guilds/{guild.id}/commands/{cmd_id}"
    )
    await env.settle()

    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )
    with pytest.raises(discord.NotFound):
        await env.bot.http.get_application_command_permissions(env.bot.application_id, guild.id, cmd_id)
    assert (guild.id, cmd_id) not in env.backend.command_permissions

    await env.restart_bot(_make_bot())
    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )


async def _row_command_renamed_bulk_sync(env: simcord.Env) -> None:
    guild = env.create_guild("CmdRenameGuild")
    role = guild.create_role("Users")
    cmds = await _api(
        env.bot,
        "PUT",
        f"/applications/{env.bot.application_id}/commands",
        json=[{"name": "oldname", "description": "Old"}],
    )
    old_id = int(cmds[0]["id"])
    guild.set_command_permissions(old_id, {role: True})
    await env.settle()

    renamed = await _api(
        env.bot,
        "PUT",
        f"/applications/{env.bot.application_id}/commands",
        json=[{"name": "newname", "description": "New"}],
    )
    assert int(renamed[0]["id"]) != old_id
    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )
    assert (guild.id, old_id) not in env.backend.command_permissions

    await env.restart_bot(_make_bot())
    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )


async def _row_command_dropped_bulk_sync(env: simcord.Env) -> None:
    guild = env.create_guild("CmdDropGuild")
    role = guild.create_role("Users")
    cmds = await _api(
        env.bot,
        "PUT",
        f"/applications/{env.bot.application_id}/commands",
        json=[{"name": "temp", "description": "Temp"}],
    )
    cmd_id = int(cmds[0]["id"])
    guild.set_command_permissions(cmd_id, {role: True})
    await env.settle()

    await _api(env.bot, "PUT", f"/applications/{env.bot.application_id}/commands", json=[])
    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )
    assert (guild.id, cmd_id) not in env.backend.command_permissions

    await env.restart_bot(_make_bot())
    assert (
        await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, guild.id) == []
    )


async def _row_dm_closed_and_reopened(env: simcord.Env) -> None:
    user = env.create_user("alice")
    await env.settle()
    dpy_user = await env.bot.fetch_user(user.id)
    dm = await dpy_user.create_dm()

    await _api(env.bot, "DELETE", f"/channels/{dm.id}")
    await env.settle()
    reopened = await env.bot.http.start_private_message(user.id)
    assert int(reopened["id"]) == dm.id == env.backend.dm_channels[user.id]

    await env.restart_bot(_make_bot())
    restarted_dm = await (await env.bot.fetch_user(user.id)).create_dm()
    assert restarted_dm.id == dm.id


async def _row_invite_expires_by_time(env: simcord.Env) -> None:
    guild = env.create_guild("InvTimeGuild")
    ch = guild.create_text_channel("lobby")
    await env.settle()
    short = await env.bot.get_channel(ch.id).create_invite(max_age=60)
    permanent = await env.bot.get_channel(ch.id).create_invite(max_age=0)
    await env.settle()

    await env.advance_time(61)

    codes = [i.code for i in await env.bot.get_guild(guild.id).invites()]
    assert short.code not in codes
    assert permanent.code in codes
    with pytest.raises(discord.HTTPException):
        await env.bot.fetch_invite(short.code)
    assert (await env.bot.fetch_invite(permanent.code)).code == permanent.code
    assert short.code not in env.backend.invites

    await env.restart_bot(_make_bot())
    assert [i.code for i in await env.bot.get_guild(guild.id).invites()] == [permanent.code]


async def _row_scheduled_event_deleted_clears_stage_link(env: simcord.Env) -> None:
    guild = env.create_guild("StageEvGuild")
    stage = guild.create_stage_channel("stage")
    ev = guild.create_scheduled_event(
        "Panel",
        entity_type=1,
        channel=stage,
        start_time=(env.now() + timedelta(hours=1)).isoformat(),
    )
    await env.settle()
    await _api(
        env.bot,
        "POST",
        "/stage-instances",
        json={"channel_id": str(stage.id), "topic": "Panel", "guild_scheduled_event_id": str(ev.id)},
    )
    await env.settle()

    await env.bot.get_guild(guild.id).get_scheduled_event(ev.id).delete()
    await env.settle()

    si = await _api(env.bot, "GET", f"/stage-instances/{stage.id}")
    assert si["guild_scheduled_event_id"] is None
    assert env.backend.get_stage_instance(stage.id).scheduled_event_id is None

    await env.restart_bot(_make_bot())
    assert env.bot.get_guild(guild.id).get_scheduled_event(ev.id) is None


LIFECYCLE_ROWS = [
    pytest.param("category_deleted", _row_category_deleted),
    pytest.param("channel_deleted_threads", _row_channel_deleted_threads),
    pytest.param("channel_deleted_webhooks", _row_channel_deleted_webhooks),
    pytest.param("channel_deleted_invites", _row_channel_deleted_invites),
    pytest.param("channel_deleted_stage_instance", _row_channel_deleted_stage_instance),
    pytest.param("channel_deleted_scheduled_events", _row_channel_deleted_scheduled_events),
    pytest.param("channel_deleted_voice_occupants", _row_channel_deleted_voice_occupants),
    pytest.param("channel_deleted_messages_and_polls", _row_channel_deleted_messages_and_polls),
    pytest.param(
        "channel_deleted_guild_settings_and_automod", _row_channel_deleted_guild_settings_and_automod
    ),
    pytest.param("thread_deleted", _row_thread_deleted),
    pytest.param("member_kicked", _row_member_kicked),
    pytest.param("member_banned", _row_member_banned),
    pytest.param("member_pruned", _row_member_pruned),
    pytest.param("member_left", _row_member_left),
    pytest.param("role_deleted", _row_role_deleted),
    pytest.param("guild_left", _row_guild_left),
    pytest.param("guild_left_keeps_subscriptions", _row_guild_left_keeps_subscriptions),
    pytest.param("command_deleted", _row_command_deleted),
    pytest.param("command_renamed_bulk_sync", _row_command_renamed_bulk_sync),
    pytest.param("command_dropped_bulk_sync", _row_command_dropped_bulk_sync),
    pytest.param("dm_closed_and_reopened", _row_dm_closed_and_reopened),
    pytest.param("invite_expires_by_time", _row_invite_expires_by_time),
    pytest.param("scheduled_event_deleted_clears_stage_link", _row_scheduled_event_deleted_clears_stage_link),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "runner"), LIFECYCLE_ROWS, ids=[p.values[0] for p in LIFECYCLE_ROWS])
async def test_parent_child_lifecycle_cleanup(
    name: str,
    runner: Callable[[simcord.Env], Awaitable[None]],
) -> None:
    """Each parent removal cleans up dependents and leaves zero dangling backend IDs."""
    del name
    bot = _make_bot()
    async with simcord.run(bot) as env:
        await runner(env)
        assert_no_dangling_ids(env.backend)


#: Every model field holding another object's ID. Adding a field fails the test
#: below until ``assert_no_dangling_ids`` checks it or its docstring says why
#: Discord keeps the reference; then list it here.
REVIEWED_ID_FIELDS = {
    "AuditLogEntry.target_id",
    "AuditLogEntry.user_id",
    "AutoModRule.creator_id",
    "AutoModRule.guild_id",
    "Channel.guild_id",
    "Channel.last_message_id",
    "Channel.owner_id",
    "Channel.parent_id",
    "Channel.recipient_ids",
    "Entitlement.application_id",
    "Entitlement.guild_id",
    "Entitlement.sku_id",
    "Entitlement.user_id",
    "Guild.afk_channel_id",
    "Guild.channel_ids",
    "Guild.owner_id",
    "Guild.public_updates_channel_id",
    "Guild.rules_channel_id",
    "Guild.system_channel_id",
    "Guild.thread_ids",
    "GuildEmoji.role_ids",
    "GuildEmoji.user_id",
    "Interaction.channel_id",
    "Interaction.followup_ids",
    "Interaction.guild_id",
    "Interaction.message_id",
    "Interaction.source_message_id",
    "Interaction.target_id",
    "Interaction.user_id",
    "Invite.channel_id",
    "Invite.guild_id",
    "Invite.inviter_id",
    "Member.role_ids",
    "Member.user_id",
    "Message.application_id",
    "Message.author_id",
    "Message.channel_id",
    "Message.mention_role_ids",
    "Message.mention_user_ids",
    "Message.ping_role_ids",
    "Message.ping_user_ids",
    "Message.reply_author_id",
    "Message.webhook_id",
    "MessageSticker.guild_id",
    "Overwrite.target_id",
    "PollAnswer.answer_id",
    "Reaction.user_ids",
    "Role.bot_id",
    "SKU.application_id",
    "ScheduledEvent.channel_id",
    "ScheduledEvent.creator_id",
    "ScheduledEvent.guild_id",
    "ScheduledEvent.user_ids",
    "StageInstance.channel_id",
    "StageInstance.guild_id",
    "StageInstance.scheduled_event_id",
    "Sticker.guild_id",
    "Sticker.user_id",
    "Subscription.entitlement_ids",
    "Subscription.guild_id",
    "Subscription.renewal_sku_ids",
    "Subscription.sku_ids",
    "Subscription.user_id",
    "SystemMessageMetadata.channel_id",
    "SystemMessageMetadata.recipient_id",
    "SystemMessageMetadata.referenced_channel_id",
    "SystemMessageMetadata.referenced_message_id",
    "VoiceState.channel_id",
    "VoiceState.guild_id",
    "VoiceState.session_id",
    "VoiceState.user_id",
    "Webhook.application_id",
    "Webhook.channel_id",
    "Webhook.creator_id",
    "Webhook.guild_id",
    "Webhook.source_channel_id",
    "Webhook.webhook_user_id",
}
REVIEWED_STORES = {
    "_channel_order",
    "_entitlement_deadlines",
    "_entitlement_guilds",
    "_entitlement_ids",
    "_entitlement_order",
    "_entitlement_users",
    "_event_deadlines",
    "_event_order",
    "_guild_order",
    "_invite_deadlines",
    "_invite_order",
    "_message_ids",
    "_message_order",
    "_nonces",
    "_poll_deadlines",
    "_reserved_ids",
    "_sequences",
    "_subscription_users",
    "_thread_deadlines",
    "application_emojis",
    "awaiting_channel_update",  # empty except while delete_role() announces
    "channels",
    "command_permissions",
    "commands",
    "degradations",
    "dm_channels",
    "entitlements",
    "faults",
    "guilds",
    "http_requests",
    "interaction_tokens",
    "interactions",
    "invites",
    "messages",
    "permission_checks",
    "skus",
    "stage_instances",
    "subscribers",
    "subscriptions",
    "transcript",
    "users",
    "webhook_tokens",
    "webhooks",
}


def test_new_id_fields_and_stores_must_be_reviewed():
    fields = {
        f"{model.__name__}.{field.name}"
        for model in vars(models).values()
        if isinstance(model, type) and dataclasses.is_dataclass(model)
        for field in dataclasses.fields(model)
        if field.name.endswith(("_id", "_ids"))
    }
    assert fields == REVIEWED_ID_FIELDS
    stores = {
        name
        for name, value in vars(Backend()).items()
        if isinstance(value, (Mapping, list, set, SortedList, Deadlines))
    }
    assert stores == REVIEWED_STORES
