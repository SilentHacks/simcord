"""What each state-changing route tells a bot: gateway events, listeners, audit entry.

One row per route (more where a route behaves in more than one way). Each row is
performed by a running discord.py bot against the shared conformance world, then the
exact events delivered to it, the discord.py events dispatched, and the audit entry
(or its absence) are compared. The guard fails when a state-changing route has no row.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

import discord
import pytest
from _world import World, build_world, resolve
from discord.ext import commands
from discord.http import Route
from test_permissions_and_events import (
    ROUTE_PERMISSION_SPECS,
    RoutePermissionSpec,
    _seed_category_for_move,
    _seed_reaction,
    route_spec,
)

import simcord
from simcord import parity
from simcord.backend.models import AuditLogEntry, Overwrite, Poll, PollAnswer

AUDIT_EVENT = "GUILD_AUDIT_LOG_ENTRY_CREATE"
REASON = "why"
PNG = "data:image/png;base64,iVBORw0KGgo="


@dataclass(frozen=True)
class Audit:
    """The entry a route writes: its number, target, changed keys and options."""

    action: int
    #: ``World`` attribute naming the target, ``"bot"`` for the bot's user, ``"new"`` for a
    #: resource the request created, or None where Discord sends no target.
    target: str | None
    changes: str = ""
    options: str = ""
    #: False for a request made with a webhook token, which no user sent.
    by_bot: bool = True


@dataclass(frozen=True)
class Row:
    spec: str
    events: str
    listeners: str
    audit: Audit | tuple[Audit, ...] = ()

    @property
    def audits(self) -> tuple[Audit, ...]:
        return (self.audit,) if isinstance(self.audit, Audit) else self.audit


def _seed_poll(w: World) -> None:
    poll = Poll("Lunch?", [PollAnswer(1, "Soup")], w.backend.iso_after(3600))
    w.msg = w.backend.create_message(w.text, w.backend.bot_user.id, "", poll=poll).id


def _seed_followup(w: World) -> None:
    record = w.backend.interaction_by_token(w.interaction_token)
    w.msg = w.backend.create_message(w.text, w.backend.bot_user.id, "followup").id
    record.followup_ids.append(w.msg)


def _seed_owned_guild(w: World) -> None:
    w.backend.get_guild(w.gid).owner_id = w.backend.bot_user.id


def _seed_left_thread(w: World) -> None:
    w.backend.remove_thread_member(w.thread, w.backend.bot_user.id)


def _archive_thread(w: World) -> None:
    w.backend.edit_channel(w.thread, {}, thread_metadata={"archived": True})


def _seed_pinned_post(w: World) -> None:
    w.thread = w.backend.create_thread(w.forum, "post", w.backend.bot_user.id).id
    w.backend.edit_channel(w.thread, {"flags": 2})


def _seed_forum_webhook(w: World) -> None:
    webhook = w.backend.create_webhook(w.forum, "Alerts", w.member_uid)
    w.webhook, w.webhook_token = webhook.id, webhook.token


def _seed_thread_member(w: World) -> None:
    w.backend.add_thread_member(w.thread, w.member_uid)


def _seed_test_sku(w: World) -> None:
    w.subscription_sku = w.backend.create_sku("Test plan", type=5, flags=256).id


def _seed_test_entitlement(w: World) -> None:
    _seed_test_sku(w)
    w.entitlement = w.backend.create_test_entitlement(w.subscription_sku, w.dm_uid, 2).id


def _seed_role_overwrite(w: World) -> None:
    w.backend.set_overwrite(w.text, Overwrite(w.role, 0, 0, 2048))


def _thread_path(w: World) -> str:
    return f"/channels/{w.thread}"


#: Routes the permission table has no write row for, and extra behaviours of routes it has.
EXTRA_SPECS: tuple[RoutePermissionSpec, ...] = (
    route_spec("rename_channel", "PATCH", "/channels/{channel_id}", body=lambda w: {"name": "renamed"}),
    route_spec(
        "rename_thread",
        "PATCH",
        "/channels/{channel_id}",
        body=lambda w: {"name": "renamed"},
        path=_thread_path,
    ),
    route_spec(
        "archive_thread",
        "PATCH",
        "/channels/{channel_id}",
        body=lambda w: {"archived": True},
        path=_thread_path,
    ),
    route_spec(
        "unarchive_thread",
        "PATCH",
        "/channels/{channel_id}",
        setup=_archive_thread,
        body=lambda w: {"archived": False},
        path=_thread_path,
    ),
    route_spec(
        "archive_pinned_post",
        "PATCH",
        "/channels/{channel_id}",
        setup=_seed_pinned_post,
        body=lambda w: {"archived": True},
        path=_thread_path,
    ),
    route_spec("delete_thread", "DELETE", "/channels/{channel_id}", path=_thread_path),
    route_spec(
        "delete_archived_thread",
        "DELETE",
        "/channels/{channel_id}",
        setup=_archive_thread,
        path=_thread_path,
    ),
    route_spec(
        "update_overwrite",
        "PUT",
        "/channels/{channel_id}/permissions/{target_id}",
        setup=_seed_role_overwrite,
        body=lambda w: {"type": 0, "allow": "2048", "deny": "0"},
    ),
    route_spec(
        "delete_existing_overwrite",
        "DELETE",
        "/channels/{channel_id}/permissions/{target_id}",
        setup=_seed_role_overwrite,
    ),
    route_spec(
        "move_channel_to_new_position",
        "PATCH",
        "/guilds/{guild_id}/channels",
        body=lambda w: [{"id": str(w.text), "position": 9}],
    ),
    route_spec(
        "move_channel_and_position",
        "PATCH",
        "/guilds/{guild_id}/channels",
        setup=_seed_category_for_move,
        body=lambda w: [
            {"id": str(w.text), "position": 9, "parent_id": str(w.backend._test_cat_id)}  # type: ignore[attr-defined]
        ],
    ),
    route_spec(
        "move_role",
        "PATCH",
        "/guilds/{guild_id}/roles",
        setup=lambda w: w.backend.create_role(w.gid, "second") and None,
        body=lambda w: [{"id": str(w.role), "position": 1}],
    ),
    route_spec(
        "set_member_roles",
        "PATCH",
        "/guilds/{guild_id}/members/{user_id}",
        body=lambda w: {"roles": [str(w.role)]},
    ),
    route_spec(
        "move_member",
        "PATCH",
        "/guilds/{guild_id}/members/{user_id}",
        body=lambda w: {"channel_id": str(w.voice)},
    ),
    route_spec(
        "disconnect_member",
        "PATCH",
        "/guilds/{guild_id}/members/{user_id}",
        body=lambda w: {"channel_id": None},
    ),
    route_spec("typing", "POST", "/channels/{channel_id}/typing"),
    route_spec(
        "edit_message",
        "PATCH",
        "/channels/{channel_id}/messages/{message_id}",
        body=lambda w: {"content": "edited"},
    ),
    route_spec("delete_own_message", "DELETE", "/channels/{channel_id}/messages/{message_id}"),
    route_spec("crosspost", "POST", "/channels/{channel_id}/messages/{message_id}/crosspost"),
    route_spec("expire_poll", "POST", "/channels/{channel_id}/polls/{message_id}/expire", setup=_seed_poll),
    route_spec("add_reaction", "PUT", "/channels/{channel_id}/messages/{message_id}/reactions/{emoji}/@me"),
    route_spec(
        "remove_own_reaction",
        "DELETE",
        "/channels/{channel_id}/messages/{message_id}/reactions/{emoji}/@me",
        setup=lambda w: w.backend.add_reaction(w.text, w.msg, "👍", w.backend.bot_user.id),
    ),
    route_spec(
        "remove_other_reaction",
        "DELETE",
        "/channels/{channel_id}/messages/{message_id}/reactions/{emoji}/{user_id}",
        setup=_seed_reaction,
    ),
    route_spec(
        "clear_one_reaction",
        "DELETE",
        "/channels/{channel_id}/messages/{message_id}/reactions/{emoji}",
        setup=_seed_reaction,
    ),
    route_spec(
        "create_forum_post",
        "POST",
        "/channels/{channel_id}/threads",
        body=lambda w: {"name": "post", "message": {"content": "starter"}},
        path=lambda w: f"/channels/{w.forum}/threads",
    ),
    route_spec(
        "create_thread_from_message",
        "POST",
        "/channels/{channel_id}/messages/{message_id}/threads",
        body=lambda w: {"name": "topic"},
    ),
    route_spec("join_thread", "PUT", "/channels/{channel_id}/thread-members/@me", setup=_seed_left_thread),
    route_spec("leave_thread", "DELETE", "/channels/{channel_id}/thread-members/@me"),
    route_spec("add_thread_member", "PUT", "/channels/{channel_id}/thread-members/{user_id}"),
    route_spec(
        "remove_thread_member",
        "DELETE",
        "/channels/{channel_id}/thread-members/{user_id}",
        setup=_seed_thread_member,
    ),
    route_spec(
        "follow_channel",
        "POST",
        "/channels/{channel_id}/followers",
        body=lambda w: {"webhook_channel_id": str(w.text)},
    ),
    route_spec(
        "edit_webhook_with_token",
        "PATCH",
        "/webhooks/{webhook_id}/{token}",
        body=lambda w: {"name": "Renamed"},
    ),
    route_spec("delete_webhook_with_token", "DELETE", "/webhooks/{webhook_id}/{token}"),
    route_spec(
        "execute_webhook", "POST", "/webhooks/{webhook_id}/{token}", body=lambda w: {"content": "news"}
    ),
    route_spec(
        "execute_webhook_as_forum_post",
        "POST",
        "/webhooks/{webhook_id}/{token}",
        setup=_seed_forum_webhook,
        body=lambda w: {"content": "news", "thread_name": "post"},
    ),
    route_spec(
        "execute_webhook_in_archived_thread",
        "POST",
        "/webhooks/{webhook_id}/{token}",
        setup=_archive_thread,
        body=lambda w: {"content": "news"},
        path=lambda w: f"/webhooks/{w.webhook}/{w.webhook_token}?thread_id={w.thread}",
    ),
    route_spec(
        "edit_original_response",
        "PATCH",
        "/webhooks/{webhook_id}/{token}/messages/@original",
        body=lambda w: {"content": "edited"},
    ),
    route_spec("delete_original_response", "DELETE", "/webhooks/{webhook_id}/{token}/messages/@original"),
    route_spec(
        "edit_followup",
        "PATCH",
        "/webhooks/{webhook_id}/{token}/messages/{message_id}",
        setup=_seed_followup,
        body=lambda w: {"content": "edited"},
    ),
    route_spec(
        "delete_followup",
        "DELETE",
        "/webhooks/{webhook_id}/{token}/messages/{message_id}",
        setup=_seed_followup,
    ),
    route_spec(
        "interaction_callback",
        "POST",
        "/interactions/{interaction_id}/{token}/callback",
        body=lambda w: {"type": 4, "data": {"content": "hi"}},
    ),
    route_spec("create_guild", "POST", "/guilds", body=lambda w: {"name": "Second"}),
    route_spec("delete_guild", "DELETE", "/guilds/{guild_id}", setup=_seed_owned_guild),
    route_spec("leave_guild", "DELETE", "/users/@me/guilds/{guild_id}"),
    route_spec("edit_profile", "PATCH", "/users/@me", body=lambda w: {"username": "renamed"}),
    route_spec("open_dm", "POST", "/users/@me/channels", body=lambda w: {"recipient_id": str(w.dm_uid)}),
    route_spec("create_sticker", "POST", "/guilds/{guild_id}/stickers"),
    route_spec(
        "edit_own_voice_state",
        "PATCH",
        "/guilds/{guild_id}/voice-states/@me",
        body=lambda w: {"channel_id": str(w.stage), "suppress": True},
    ),
    route_spec(
        "create_application_emoji",
        "POST",
        "/applications/{application_id}/emojis",
        body=lambda w: {"name": "wave", "image": PNG},
    ),
    route_spec(
        "edit_application_emoji",
        "PATCH",
        "/applications/{application_id}/emojis/{emoji_id}",
        body=lambda w: {"name": "wave2"},
    ),
    route_spec("delete_application_emoji", "DELETE", "/applications/{application_id}/emojis/{emoji_id}"),
    route_spec(
        "replace_global_commands",
        "PUT",
        "/applications/{application_id}/commands",
        body=lambda w: [{"name": "one", "description": "One"}],
    ),
    route_spec(
        "replace_guild_commands",
        "PUT",
        "/applications/{application_id}/guilds/{guild_id}/commands",
        body=lambda w: [{"name": "one", "description": "One"}],
    ),
    route_spec(
        "create_guild_command",
        "POST",
        "/applications/{application_id}/guilds/{guild_id}/commands",
        body=lambda w: {"name": "one", "description": "One"},
    ),
    route_spec(
        "edit_guild_command",
        "PATCH",
        "/applications/{application_id}/guilds/{guild_id}/commands/{command_id}",
        body=lambda w: {"description": "Changed"},
    ),
    route_spec(
        "delete_guild_command",
        "DELETE",
        "/applications/{application_id}/guilds/{guild_id}/commands/{command_id}",
    ),
    route_spec(
        "create_test_entitlement",
        "POST",
        "/applications/{application_id}/entitlements",
        setup=_seed_test_sku,
        body=lambda w: {
            "sku_id": str(w.subscription_sku),
            "owner_id": str(w.dm_uid),
            "owner_type": 2,
        },
    ),
    route_spec(
        "delete_test_entitlement",
        "DELETE",
        "/applications/{application_id}/entitlements/{entitlement_id}",
        setup=_seed_test_entitlement,
    ),
    route_spec(
        "consume_entitlement",
        "POST",
        "/applications/{application_id}/entitlements/{entitlement_id}/consume",
    ),
)

SPECS = {spec.name: spec for spec in (*ROUTE_PERMISSION_SPECS, *EXTRA_SPECS)}


class _RecordingBot(commands.Bot):
    def __init__(self) -> None:
        super().__init__(command_prefix="!", intents=discord.Intents.all())
        self.dispatched: list[str] = []

    def dispatch(self, event: str, /, *args: Any, **kwargs: Any) -> None:
        self.dispatched.append(event)
        super().dispatch(event, *args, **kwargs)


@dataclass
class Observed:
    world: World
    events: list[str]
    listeners: list[str]
    #: The same entry from ``on_audit_log_entry_create`` and ``guild.audit_logs()``.
    entries: list[discord.AuditLogEntry]
    recorded: list[AuditLogEntry]


async def _perform(spec: RoutePermissionSpec) -> Observed:
    """Run one row's request through a live bot and record everything it received."""
    bot = _RecordingBot()
    async with simcord.run(bot) as env:
        w = build_world(env.backend)
        if spec.setup is not None:
            spec.setup(w)
        await env.settle()
        guild = bot.get_guild(w.gid)
        assert guild is not None
        delivered: list[str] = []
        parsers = bot._connection.parsers
        for name, parser in list(parsers.items()):

            def record(data: Any, name: str = name, parser: Any = parser) -> None:
                delivered.append(name)
                parser(data)

            parsers[name] = record
        entries: list[discord.AuditLogEntry] = []

        async def on_entry(entry: discord.AuditLogEntry) -> None:
            entries.append(entry)

        bot.add_listener(on_entry, "on_audit_log_entry_create")
        bot.dispatched.clear()

        path = spec.path(w) if spec.path is not None else resolve(spec.template, w)
        assert path is not None, f"unresolved path for {spec.name}: {spec.template}"
        kwargs: dict[str, Any] = {"reason": REASON}
        if spec.body is not None:
            kwargs["json"] = spec.body(w)
        if spec.name == "create_sticker":
            file = discord.File(io.BytesIO(b"\x89PNG\r\n\x1a\n"), "wave.png")
            await guild.create_sticker(name="wave", description="wave", emoji="👋", file=file, reason=REASON)
        else:
            await bot.http.request(Route(spec.method, path), **kwargs)
        await env.settle()
        listeners = [name for name in bot.dispatched if name != "audit_log_entry_create"]
        events = list(delivered)
        recorded: list[AuditLogEntry] = []
        if w.gid in w.backend.guilds:
            recorded = list(w.backend.get_guild(w.gid).audit_log_entries)
            entries += [entry async for entry in guild.audit_logs(limit=None)]
        return Observed(w, events, listeners, entries, recorded)


ROWS: tuple[Row, ...] = (
    Row(
        "create_channel",
        "CHANNEL_CREATE",
        "guild_channel_create",
        Audit(10, "new", "flags name permission_overwrites rate_limit_per_user type"),
    ),
    Row(
        "create_channel_with_overwrites",
        "CHANNEL_CREATE",
        "guild_channel_create",
        Audit(10, "new", "flags name permission_overwrites rate_limit_per_user type"),
    ),
    Row("edit_channel", "CHANNEL_UPDATE", "guild_channel_update", Audit(11, "text", "topic")),
    Row(
        "edit_channel_overwrites",
        "CHANNEL_UPDATE",
        "guild_channel_update",
        Audit(11, "text", "permission_overwrites"),
    ),
    Row(
        "delete_channel",
        "CHANNEL_DELETE",
        "guild_channel_delete thread_delete raw_thread_delete",
        Audit(12, "text", "flags name permission_overwrites rate_limit_per_user type"),
    ),
    Row(
        "put_overwrite",
        "CHANNEL_UPDATE",
        "guild_channel_update",
        Audit(13, "text", "allow deny id type", options="id role_name type"),
    ),
    Row("delete_overwrite", "CHANNEL_UPDATE", "guild_channel_update"),
    Row("reorder_channels_position_only", "", ""),
    Row(
        "move_channel_with_lock_permissions",
        "CHANNEL_UPDATE",
        "guild_channel_update",
        Audit(11, "text", "parent_id permission_overwrites"),
    ),
    Row(
        "begin_prune",
        "VOICE_STATE_UPDATE GUILD_MEMBER_REMOVE",
        "voice_state_update member_remove raw_member_remove",
        Audit(21, None, options="delete_member_days members_removed"),
    ),
    Row(
        "delete_invite",
        "INVITE_DELETE",
        "invite_delete",
        Audit(42, None, "channel_id code inviter_id max_age max_uses temporary uses"),
    ),
    Row("create_emoji", "GUILD_EMOJIS_UPDATE", "guild_emojis_update", Audit(60, "new", "name roles")),
    Row("edit_own_emoji", "GUILD_EMOJIS_UPDATE", "guild_emojis_update", Audit(61, "emoji", "name")),
    Row("edit_other_emoji", "GUILD_EMOJIS_UPDATE", "guild_emojis_update", Audit(61, "emoji", "name")),
    Row("delete_own_emoji", "GUILD_EMOJIS_UPDATE", "guild_emojis_update", Audit(62, "emoji", "name roles")),
    Row("delete_other_emoji", "GUILD_EMOJIS_UPDATE", "guild_emojis_update", Audit(62, "emoji", "name roles")),
    Row("edit_own_sticker", "GUILD_STICKERS_UPDATE", "guild_stickers_update", Audit(91, "sticker", "name")),
    Row("edit_other_sticker", "GUILD_STICKERS_UPDATE", "guild_stickers_update", Audit(91, "sticker", "name")),
    Row(
        "delete_own_sticker",
        "GUILD_STICKERS_UPDATE",
        "guild_stickers_update",
        Audit(92, "sticker", "available format_type name tags type"),
    ),
    Row(
        "delete_other_sticker",
        "GUILD_STICKERS_UPDATE",
        "guild_stickers_update",
        Audit(92, "sticker", "available format_type name tags type"),
    ),
    Row("edit_user_voice_state", "VOICE_STATE_UPDATE", "voice_state_update"),
    Row(
        "create_stage_instance",
        "STAGE_INSTANCE_CREATE",
        "stage_instance_create",
        Audit(83, "new", "privacy_level topic", options="channel_id"),
    ),
    Row(
        "edit_stage_instance",
        "STAGE_INSTANCE_UPDATE",
        "stage_instance_update",
        Audit(84, "new", "topic", options="channel_id"),
    ),
    Row(
        "delete_stage_instance",
        "STAGE_INSTANCE_DELETE",
        "stage_instance_delete",
        Audit(85, "new", "privacy_level topic", options="channel_id"),
    ),
    Row(
        "create_external_event",
        "GUILD_SCHEDULED_EVENT_CREATE",
        "scheduled_event_create",
        Audit(
            100,
            "new",
            "entity_metadata entity_type name privacy_level scheduled_end_time scheduled_start_time status",
        ),
    ),
    Row(
        "create_voice_event",
        "GUILD_SCHEDULED_EVENT_CREATE",
        "scheduled_event_create",
        Audit(100, "new", "channel_id entity_type name privacy_level scheduled_start_time status"),
    ),
    Row(
        "create_stage_event",
        "GUILD_SCHEDULED_EVENT_CREATE",
        "scheduled_event_create",
        Audit(100, "new", "channel_id entity_type name privacy_level scheduled_start_time status"),
    ),
    Row(
        "edit_own_external_event",
        "GUILD_SCHEDULED_EVENT_UPDATE",
        "scheduled_event_update",
        Audit(101, "event", "name"),
    ),
    Row(
        "edit_other_external_event",
        "GUILD_SCHEDULED_EVENT_UPDATE",
        "scheduled_event_update",
        Audit(101, "event", "name"),
    ),
    Row(
        "delete_own_external_event",
        "GUILD_SCHEDULED_EVENT_DELETE",
        "scheduled_event_delete",
        Audit(
            102,
            "event",
            "entity_metadata entity_type name privacy_level scheduled_end_time scheduled_start_time status",
        ),
    ),
    Row(
        "delete_other_external_event",
        "GUILD_SCHEDULED_EVENT_DELETE",
        "scheduled_event_delete",
        Audit(
            102,
            "event",
            "entity_metadata entity_type name privacy_level scheduled_end_time scheduled_start_time status",
        ),
    ),
    Row(
        "create_automod_block_rule",
        "AUTO_MODERATION_RULE_CREATE",
        "automod_rule_create",
        Audit(
            140,
            "new",
            "actions enabled event_type exempt_channels exempt_roles name trigger_metadata trigger_type",
        ),
    ),
    Row(
        "create_automod_timeout_rule",
        "AUTO_MODERATION_RULE_CREATE",
        "automod_rule_create",
        Audit(
            140,
            "new",
            "actions enabled event_type exempt_channels exempt_roles name trigger_metadata trigger_type",
        ),
    ),
    Row(
        "edit_automod_timeout_rule",
        "AUTO_MODERATION_RULE_UPDATE",
        "automod_rule_update",
        Audit(141, "rule", "actions"),
    ),
    Row(
        "delete_automod_rule",
        "AUTO_MODERATION_RULE_DELETE",
        "automod_rule_delete",
        Audit(
            142,
            "rule",
            "actions enabled event_type exempt_channels exempt_roles name trigger_metadata trigger_type",
        ),
    ),
    Row("edit_guild", "GUILD_UPDATE", "guild_update", Audit(1, "gid", "name")),
    Row(
        "create_role",
        "GUILD_ROLE_CREATE GUILD_ROLE_UPDATE GUILD_ROLE_UPDATE",
        "guild_role_create guild_role_update guild_role_update",
        Audit(30, "new", "color colors hoist mentionable name permissions"),
    ),
    Row("edit_role", "GUILD_ROLE_UPDATE", "guild_role_update", Audit(31, "role", "name")),
    Row(
        "delete_role",
        "GUILD_ROLE_DELETE",
        "guild_role_delete",
        Audit(32, "role", "color colors hoist mentionable name permissions"),
    ),
    Row("reorder_roles", "", ""),
    Row("add_member_role", "GUILD_MEMBER_UPDATE", "member_update", Audit(25, "member_uid", "$add")),
    Row("remove_member_role", "GUILD_MEMBER_UPDATE", "member_update", Audit(25, "member_uid", "$remove")),
    Row(
        "kick_member",
        "VOICE_STATE_UPDATE GUILD_MEMBER_REMOVE",
        "voice_state_update member_remove raw_member_remove",
        Audit(20, "member_uid"),
    ),
    Row(
        "ban_member",
        "VOICE_STATE_UPDATE GUILD_MEMBER_REMOVE GUILD_BAN_ADD",
        "voice_state_update member_remove raw_member_remove member_ban",
        Audit(22, "member_uid"),
    ),
    Row("unban_member", "GUILD_BAN_REMOVE", "member_unban", Audit(23, "member_uid")),
    Row(
        "bulk_ban",
        "VOICE_STATE_UPDATE GUILD_MEMBER_REMOVE GUILD_BAN_ADD",
        "voice_state_update member_remove raw_member_remove member_ban",
        Audit(22, "member_uid"),
    ),
    Row("edit_own_nick", "GUILD_MEMBER_UPDATE", "member_update", Audit(24, "bot", "nick")),
    Row("edit_member_nick", "GUILD_MEMBER_UPDATE", "member_update", Audit(24, "member_uid", "nick")),
    Row(
        "timeout_member",
        "GUILD_MEMBER_UPDATE",
        "member_update",
        Audit(24, "member_uid", "communication_disabled_until"),
    ),
    Row("send_message", "MESSAGE_CREATE", "message"),
    Row("delete_other_message", "MESSAGE_DELETE", "raw_message_delete message_delete"),
    Row(
        "bulk_delete_messages",
        "MESSAGE_DELETE_BULK",
        "raw_bulk_message_delete bulk_message_delete",
        Audit(73, "text", options="count"),
    ),
    Row(
        "pin_message",
        "MESSAGE_UPDATE CHANNEL_PINS_UPDATE MESSAGE_CREATE",
        "raw_message_edit message_edit guild_channel_pins_update message",
        Audit(74, "bot", options="channel_id message_id"),
    ),
    Row(
        "unpin_message",
        "MESSAGE_UPDATE CHANNEL_PINS_UPDATE",
        "raw_message_edit message_edit guild_channel_pins_update",
        Audit(75, "bot", options="channel_id message_id"),
    ),
    Row(
        "create_invite",
        "INVITE_CREATE",
        "invite_create",
        Audit(40, None, "channel_id code inviter_id max_age max_uses temporary uses"),
    ),
    Row(
        "create_webhook",
        "WEBHOOKS_UPDATE",
        "webhooks_update",
        Audit(50, "new", "application_id channel_id name type"),
    ),
    Row("edit_webhook", "WEBHOOKS_UPDATE", "webhooks_update", Audit(51, "webhook", "name")),
    Row("delete_webhook", "WEBHOOKS_UPDATE", "webhooks_update", Audit(52, "webhook", "channel_id name type")),
    Row(
        "create_public_thread",
        "THREAD_CREATE MESSAGE_CREATE",
        "thread_create message",
        Audit(
            110,
            "new",
            "applied_tags archived auto_archive_duration flags locked name parent_id rate_limit_per_user type",
        ),
    ),
    Row(
        "create_private_thread",
        "THREAD_CREATE",
        "thread_create",
        Audit(
            110,
            "new",
            "applied_tags archived auto_archive_duration flags invitable locked name parent_id rate_limit_per_user type",
        ),
    ),
    Row("clear_reactions", "MESSAGE_REACTION_REMOVE_ALL", "raw_reaction_clear reaction_clear"),
    Row("rename_channel", "CHANNEL_UPDATE", "guild_channel_update", Audit(11, "text", "name")),
    Row(
        "rename_thread",
        "THREAD_UPDATE MESSAGE_CREATE",
        "raw_thread_update thread_update message",
        Audit(111, "thread", "name"),
    ),
    Row(
        "archive_thread", "THREAD_UPDATE", "raw_thread_update thread_update", Audit(111, "thread", "archived")
    ),
    Row(
        "archive_pinned_post",
        "THREAD_UPDATE",
        "raw_thread_update thread_update",
        Audit(111, "thread", "archived flags"),
    ),
    Row(
        "unarchive_thread",
        "THREAD_UPDATE THREAD_MEMBER_UPDATE",
        "raw_thread_update thread_join",
        Audit(111, "thread", "archived"),
    ),
    Row(
        "delete_archived_thread",
        "THREAD_DELETE",
        "raw_thread_delete",
        Audit(
            112,
            "thread",
            "applied_tags archived auto_archive_duration flags locked name parent_id rate_limit_per_user type",
        ),
    ),
    Row(
        "delete_thread",
        "THREAD_DELETE",
        "raw_thread_delete thread_delete",
        Audit(
            112,
            "thread",
            "applied_tags archived auto_archive_duration flags locked name parent_id rate_limit_per_user type",
        ),
    ),
    Row(
        "update_overwrite",
        "CHANNEL_UPDATE",
        "guild_channel_update",
        Audit(14, "text", "allow deny", options="id role_name type"),
    ),
    Row(
        "delete_existing_overwrite",
        "CHANNEL_UPDATE",
        "guild_channel_update",
        Audit(15, "text", "allow deny id type", options="id role_name type"),
    ),
    Row(
        "move_channel_to_new_position",
        "CHANNEL_UPDATE",
        "guild_channel_update",
        Audit(16, None, options="count"),
    ),
    Row(
        "move_channel_and_position",
        "CHANNEL_UPDATE",
        "guild_channel_update",
        (Audit(11, "text", "parent_id"), Audit(16, None, options="count")),
    ),
    Row("move_role", "GUILD_ROLE_UPDATE", "guild_role_update", Audit(33, None, options="count")),
    Row("set_member_roles", "GUILD_MEMBER_UPDATE", "member_update", Audit(25, "member_uid", "$add")),
    Row(
        "move_member",
        "GUILD_MEMBER_UPDATE VOICE_STATE_UPDATE",
        "member_update voice_state_update",
        Audit(26, None, options="channel_id count"),
    ),
    Row(
        "disconnect_member",
        "GUILD_MEMBER_UPDATE VOICE_STATE_UPDATE",
        "member_update voice_state_update",
        Audit(27, None, options="count"),
    ),
    Row("typing", "TYPING_START", "typing raw_typing"),
    Row("edit_message", "MESSAGE_UPDATE", "raw_message_edit message_edit"),
    Row("delete_own_message", "MESSAGE_DELETE", "raw_message_delete message_delete"),
    Row("crosspost", "MESSAGE_UPDATE", "raw_message_edit message_edit"),
    Row("expire_poll", "MESSAGE_UPDATE", "raw_message_edit message_edit"),
    Row("add_reaction", "MESSAGE_REACTION_ADD", "raw_reaction_add reaction_add"),
    Row("remove_own_reaction", "MESSAGE_REACTION_REMOVE", "raw_reaction_remove reaction_remove"),
    Row("remove_other_reaction", "MESSAGE_REACTION_REMOVE", "raw_reaction_remove reaction_remove"),
    Row(
        "clear_one_reaction", "MESSAGE_REACTION_REMOVE_EMOJI", "raw_reaction_clear_emoji reaction_clear_emoji"
    ),
    Row(
        "create_forum_post",
        "THREAD_CREATE MESSAGE_CREATE",
        "thread_create message",
        Audit(
            110,
            "new",
            "applied_tags archived auto_archive_duration flags locked name parent_id rate_limit_per_user type",
        ),
    ),
    Row(
        "create_thread_from_message",
        "THREAD_CREATE MESSAGE_UPDATE MESSAGE_CREATE",
        "thread_create raw_message_edit message_edit message",
        Audit(
            110,
            "msg",
            "applied_tags archived auto_archive_duration flags locked name parent_id rate_limit_per_user type",
        ),
    ),
    Row("join_thread", "THREAD_MEMBERS_UPDATE THREAD_CREATE", "thread_join"),
    Row("leave_thread", "THREAD_MEMBERS_UPDATE", "thread_remove"),
    Row("add_thread_member", "THREAD_MEMBERS_UPDATE MESSAGE_CREATE", "thread_member_join message"),
    Row(
        "remove_thread_member",
        "THREAD_MEMBERS_UPDATE MESSAGE_CREATE",
        "raw_thread_member_remove thread_member_remove message",
    ),
    Row("follow_channel", "WEBHOOKS_UPDATE", "webhooks_update", Audit(50, "new", "channel_id name type")),
    Row(
        "edit_webhook_with_token",
        "WEBHOOKS_UPDATE",
        "webhooks_update",
        Audit(51, "webhook", "name", by_bot=False),
    ),
    Row(
        "delete_webhook_with_token",
        "WEBHOOKS_UPDATE",
        "webhooks_update",
        Audit(52, "webhook", "channel_id name type", by_bot=False),
    ),
    Row("execute_webhook", "MESSAGE_CREATE", "message"),
    Row(
        "execute_webhook_as_forum_post",
        "THREAD_CREATE MESSAGE_CREATE",
        "thread_create message",
        Audit(
            110,
            "new",
            "applied_tags archived auto_archive_duration flags locked name parent_id rate_limit_per_user type",
            by_bot=False,
        ),
    ),
    Row(
        "execute_webhook_in_archived_thread",
        "THREAD_UPDATE THREAD_MEMBER_UPDATE MESSAGE_CREATE",
        "raw_thread_update thread_join message",
    ),
    Row("edit_original_response", "MESSAGE_UPDATE", "raw_message_edit message_edit"),
    Row("delete_original_response", "MESSAGE_DELETE", "raw_message_delete message_delete"),
    Row("edit_followup", "MESSAGE_UPDATE", "raw_message_edit message_edit"),
    Row("delete_followup", "MESSAGE_DELETE", "raw_message_delete message_delete"),
    Row("interaction_callback", "MESSAGE_CREATE", "message"),
    Row("create_guild", "GUILD_CREATE", "guild_join"),
    Row("delete_guild", "GUILD_DELETE", "guild_remove"),
    Row("leave_guild", "GUILD_DELETE", "guild_remove"),
    Row("edit_profile", "USER_UPDATE", ""),
    Row("open_dm", "", ""),
    Row(
        "create_sticker",
        "GUILD_STICKERS_UPDATE",
        "guild_stickers_update",
        Audit(90, "new", "available description format_type name tags type"),
    ),
    Row("edit_own_voice_state", "VOICE_STATE_UPDATE", "voice_state_update"),
    Row("create_application_emoji", "", ""),
    Row("edit_application_emoji", "", ""),
    Row("delete_application_emoji", "", ""),
    Row("replace_global_commands", "", ""),
    Row("replace_guild_commands", "", ""),
    Row("create_guild_command", "", ""),
    Row("edit_guild_command", "", ""),
    Row("delete_guild_command", "", ""),
    Row("create_test_entitlement", "ENTITLEMENT_CREATE", "entitlement_create"),
    Row("delete_test_entitlement", "ENTITLEMENT_DELETE", "entitlement_delete"),
    Row("consume_entitlement", "ENTITLEMENT_UPDATE", "entitlement_update"),
)


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r.spec)
async def test_route_sends_exactly_its_events_and_audit_entry(row: Row):
    seen = await _perform(SPECS[row.spec])
    # Policy where Discord documents no order: the change first, the audit entry last.
    assert seen.events == [*row.events.split(), *([AUDIT_EVENT] * len(row.audits))]
    assert seen.listeners == row.listeners.split()
    assert len(seen.recorded) == len(row.audits)
    for audit, entry in zip(row.audits, seen.recorded, strict=True):
        _check_entry(seen, audit, entry)


def _check_entry(seen: Observed, audit: Audit, entry: AuditLogEntry) -> None:
    known = {**vars(seen.world), "bot": seen.world.backend.bot_user.id}
    if audit.target == "new":
        assert entry.target_id is not None and entry.target_id not in known.values()
    else:
        assert entry.target_id == (known[audit.target] if audit.target else None)
    assert (entry.action_type, entry.reason) == (audit.action, REASON)
    assert entry.user_id == (seen.world.backend.bot_user.id if audit.by_bot else None)
    assert {change["key"] for change in entry.changes} == set(audit.changes.split())
    assert set(entry.options) == set(audit.options.split())

    # discord.py reads the same entry from the live event and from guild.audit_logs().
    items = [item for item in seen.entries if item.id == entry.id]
    assert len(items) == 2
    for item in items:
        assert (item.action.value, item.reason, item.user_id) == (audit.action, REASON, entry.user_id)
        assert (item.user is not None) == audit.by_bot
        assert len(item.before) == len(item.after)
        assert (len(item.after) > 0) == bool(entry.changes)
        # discord.py 2.7.1 does not know actions 16 and 33, so gives them no extra or target.
        if audit.options and audit.action not in (16, 33):
            assert item.extra is not None
        if audit.target is not None:
            assert item.target.id == entry.target_id


def test_every_state_changing_route_has_a_row():
    """A new route that changes state must say what it sends and logs."""
    routes = {(method, path) for method, path in parity.implemented_routes() if method != "GET"}
    covered = {(SPECS[row.spec].method, SPECS[row.spec].template) for row in ROWS}
    assert routes - covered == set(), "state-changing routes with no row in ROWS"
    assert covered - routes == set(), "rows for routes that no longer exist"
    writes = {name for name, spec in SPECS.items() if spec.method != "GET"}
    assert writes == {row.spec for row in ROWS}, "specs with no row in ROWS"
