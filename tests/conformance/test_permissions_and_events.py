"""Conformance tables for REST route permissions and gateway event delivery.

Every guarded REST route is dispatched through the real ``router.dispatch`` with:
- each minimal permission set that Discord documents must pass,
- each single-permission removal (which must fail with 403 and change nothing),
- ``administrator`` and guild-owner overrides (both must always pass).

A second table verifies gateway event delivery through ``FakeGateway`` with and
without the required intent, permission, or channel visibility.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import discord
import pytest
from _world import World, build_world, resolve, state

from simcord.backend.errors import BackendError
from simcord.backend.models import EPHEMERAL_FLAG, Overwrite
from simcord.enums import ChannelType, OverwriteType
from simcord.gateway import FakeGateway
from simcord.http import router
from simcord.http import routes as _routes  # noqa: F401


@dataclass(frozen=True)
class RoutePermissionSpec:
    name: str
    method: str
    template: str
    passing_sets: tuple[tuple[str, ...], ...]
    failing_sets: tuple[tuple[str, ...], ...]
    body: Callable[[World], Any] | None = None
    setup: Callable[[World], None] | None = None
    path: Callable[[World], str] | None = None


def _auto_failing_sets(passing_sets: tuple[tuple[str, ...], ...]) -> tuple[tuple[str, ...], ...]:
    """Derive single-permission removals that are not covered by any passing set."""
    passing = [set(s) for s in passing_sets]
    candidates: list[tuple[str, ...]] = []
    seen: set[frozenset[str]] = set()
    for pset in passing_sets:
        for removed in pset:
            reduced = tuple(p for p in pset if p != removed)
            key = frozenset(reduced)
            if key in seen:
                continue
            if any(req <= key for req in passing):
                continue
            seen.add(key)
            candidates.append(reduced)
    if not candidates and all(passing):
        candidates.append(())
    return tuple(candidates)


def route_spec(
    name: str,
    method: str,
    template: str,
    *passing_sets: tuple[str, ...],
    failing_sets: tuple[tuple[str, ...], ...] | None = None,
    body: Callable[[World], Any] | None = None,
    setup: Callable[[World], None] | None = None,
    path: Callable[[World], str] | None = None,
) -> RoutePermissionSpec:
    resolved_failing = _auto_failing_sets(passing_sets) if failing_sets is None else failing_sets
    return RoutePermissionSpec(
        name=name,
        method=method,
        template=template,
        passing_sets=passing_sets,
        failing_sets=resolved_failing,
        body=body,
        setup=setup,
        path=path,
    )


def _set_bot_perms(w: World, *perm_names: str) -> None:
    guild = w.backend.get_guild(w.gid)
    for role in guild.roles.values():
        role.permissions = 0
    value = 0
    for name in perm_names:
        value |= getattr(discord.Permissions, name).flag
    bot_roles = guild.members[w.backend.bot_user.id].role_ids
    guild.roles[bot_roles[0]].permissions = value


def _seed_ban(w: World) -> None:
    w.backend.apply_ban(w.gid, w.member_uid, "test")


def _seed_other_emoji(w: World) -> None:
    other = w.backend.create_emoji(w.gid, "other_emo", w.member_uid)
    w.emoji = other.id


def _seed_other_sticker(w: World) -> None:
    other = w.backend.create_sticker(w.gid, "other_stick", w.member_uid)
    w.sticker = other.id


def _seed_other_msg(w: World) -> None:
    other = w.backend.create_message(w.text, w.member_uid, "from member")
    w.msg = other.id


def _seed_second_msg(w: World) -> None:
    w.backend.create_message(w.text, w.member_uid, "extra")


def _seed_reaction(w: World) -> None:
    w.backend.add_reaction(w.text, w.msg, "👍", w.member_uid)


def _seed_pin(w: World) -> None:
    w.backend.set_pinned(w.text, w.msg, True)


def _seed_category_for_move(w: World) -> None:
    cat = w.backend.create_channel(
        w.gid,
        "cat",
        type=ChannelType.CATEGORY,
        overwrites=[Overwrite(w.gid, OverwriteType.ROLE, 0, discord.Permissions(send_messages=True).value)],
    )
    w.backend._test_cat_id = cat.id  # type: ignore[attr-defined]


def _seed_external_event(w: World, *, creator_is_bot: bool) -> None:
    creator = w.backend.bot_user.id if creator_is_bot else w.member_uid
    ev = w.backend.create_scheduled_event(
        w.gid,
        name="ext",
        entity_type=3,
        scheduled_start_time=w.backend.iso_after(3600),
        scheduled_end_time=w.backend.iso_after(7200),
        creator_id=creator,
        entity_metadata={"location": "Hall"},
    )
    w.event = ev.id


def _seed_stage_without_instance(w: World) -> None:
    w.backend.delete_stage_instance(w.stage)


def _seed_member_role(w: World) -> None:
    w.backend.add_member_role(w.gid, w.member_uid, w.role)


ROUTE_PERMISSION_SPECS: tuple[RoutePermissionSpec, ...] = (
    # --- Group 3: Channels & overwrites (S06, S07) ---
    route_spec(
        "create_channel",
        "POST",
        "/guilds/{guild_id}/channels",
        ("manage_channels",),
        body=lambda w: {"name": "room"},
    ),
    route_spec(
        "create_channel_with_overwrites",
        "POST",
        "/guilds/{guild_id}/channels",
        ("manage_channels", "send_messages"),
        body=lambda w: {
            "name": "room",
            "permission_overwrites": [
                {
                    "id": str(w.gid),
                    "type": 0,
                    "allow": "0",
                    "deny": str(discord.Permissions.send_messages.flag),
                }
            ],
        },
    ),
    route_spec(
        "edit_channel",
        "PATCH",
        "/channels/{channel_id}",
        ("view_channel", "manage_channels"),
        body=lambda w: {"topic": "updated"},
    ),
    route_spec(
        "edit_channel_overwrites",
        "PATCH",
        "/channels/{channel_id}",
        ("view_channel", "manage_channels", "manage_roles", "send_messages"),
        body=lambda w: {
            "permission_overwrites": [
                {
                    "id": str(w.gid),
                    "type": 0,
                    "allow": "0",
                    "deny": str(discord.Permissions.send_messages.flag),
                }
            ]
        },
    ),
    route_spec("delete_channel", "DELETE", "/channels/{channel_id}", ("view_channel", "manage_channels")),
    route_spec(
        "put_overwrite",
        "PUT",
        "/channels/{channel_id}/permissions/{target_id}",
        ("view_channel", "manage_roles", "send_messages"),
        body=lambda w: {"type": 0, "allow": "0", "deny": str(discord.Permissions.send_messages.flag)},
    ),
    route_spec(
        "delete_overwrite",
        "DELETE",
        "/channels/{channel_id}/permissions/{target_id}",
        ("view_channel", "manage_roles"),
    ),
    route_spec(
        "reorder_channels_position_only",
        "PATCH",
        "/guilds/{guild_id}/channels",
        ("manage_channels",),
        body=lambda w: [{"id": str(w.text), "position": 0}],
    ),
    route_spec(
        "move_channel_with_lock_permissions",
        "PATCH",
        "/guilds/{guild_id}/channels",
        ("view_channel", "manage_channels", "manage_roles"),
        setup=_seed_category_for_move,
        body=lambda w: [
            {
                "id": str(w.text),
                "parent_id": str(w.backend._test_cat_id),  # type: ignore[attr-defined]
                "lock_permissions": True,
            }
        ],
    ),
    # --- Group 4: Moderation, invites, emoji/stickers (S10, S47, S48) ---
    route_spec(
        "get_bans",
        "GET",
        "/guilds/{guild_id}/bans",
        ("ban_members",),
        ("view_audit_log",),
        setup=_seed_ban,
    ),
    route_spec(
        "get_ban",
        "GET",
        "/guilds/{guild_id}/bans/{user_id}",
        ("ban_members",),
        ("view_audit_log",),
        setup=_seed_ban,
    ),
    route_spec("estimate_prune", "GET", "/guilds/{guild_id}/prune", ("manage_guild", "kick_members")),
    route_spec(
        "begin_prune",
        "POST",
        "/guilds/{guild_id}/prune",
        ("manage_guild", "kick_members"),
        body=lambda w: {"days": 7, "compute_prune_count": True},
    ),
    route_spec(
        "list_guild_invites",
        "GET",
        "/guilds/{guild_id}/invites",
        ("manage_guild",),
        ("view_audit_log",),
    ),
    route_spec(
        "delete_invite",
        "DELETE",
        "/invites/{code}",
        ("manage_guild",),
        ("view_channel", "manage_channels"),
    ),
    route_spec(
        "create_emoji",
        "POST",
        "/guilds/{guild_id}/emojis",
        ("create_expressions",),
        body=lambda w: {"name": "wave"},
    ),
    route_spec(
        "edit_own_emoji",
        "PATCH",
        "/guilds/{guild_id}/emojis/{emoji_id}",
        ("create_expressions",),
        ("manage_expressions",),
        body=lambda w: {"name": "wave2"},
    ),
    route_spec(
        "edit_other_emoji",
        "PATCH",
        "/guilds/{guild_id}/emojis/{emoji_id}",
        ("manage_expressions",),
        failing_sets=((), ("create_expressions",)),
        setup=_seed_other_emoji,
        body=lambda w: {"name": "wave2"},
    ),
    route_spec(
        "delete_own_emoji",
        "DELETE",
        "/guilds/{guild_id}/emojis/{emoji_id}",
        ("create_expressions",),
        ("manage_expressions",),
    ),
    route_spec(
        "delete_other_emoji",
        "DELETE",
        "/guilds/{guild_id}/emojis/{emoji_id}",
        ("manage_expressions",),
        failing_sets=((), ("create_expressions",)),
        setup=_seed_other_emoji,
    ),
    route_spec(
        "edit_own_sticker",
        "PATCH",
        "/guilds/{guild_id}/stickers/{sticker_id}",
        ("create_expressions",),
        ("manage_expressions",),
        body=lambda w: {"name": "stick2"},
    ),
    route_spec(
        "edit_other_sticker",
        "PATCH",
        "/guilds/{guild_id}/stickers/{sticker_id}",
        ("manage_expressions",),
        failing_sets=((), ("create_expressions",)),
        setup=_seed_other_sticker,
        body=lambda w: {"name": "stick2"},
    ),
    route_spec(
        "delete_own_sticker",
        "DELETE",
        "/guilds/{guild_id}/stickers/{sticker_id}",
        ("create_expressions",),
        ("manage_expressions",),
    ),
    route_spec(
        "delete_other_sticker",
        "DELETE",
        "/guilds/{guild_id}/stickers/{sticker_id}",
        ("manage_expressions",),
        failing_sets=((), ("create_expressions",)),
        setup=_seed_other_sticker,
    ),
    # --- Group 5: Voice, stages, scheduled events (S50, S51, S52, S23) ---
    route_spec(
        "get_user_voice_state",
        "GET",
        "/guilds/{guild_id}/voice-states/{user_id}",
        ("view_channel", "connect"),
    ),
    route_spec(
        "edit_user_voice_state",
        "PATCH",
        "/guilds/{guild_id}/voice-states/{user_id}",
        ("view_channel", "mute_members"),
        body=lambda w: {"channel_id": str(w.stage), "suppress": True},
    ),
    route_spec(
        "create_stage_instance",
        "POST",
        "/stage-instances",
        ("view_channel", "manage_channels", "mute_members", "move_members"),
        setup=_seed_stage_without_instance,
        body=lambda w: {"channel_id": str(w.stage), "topic": "Agenda"},
    ),
    route_spec("get_stage_instance", "GET", "/stage-instances/{channel_id}", ("view_channel",)),
    route_spec(
        "edit_stage_instance",
        "PATCH",
        "/stage-instances/{channel_id}",
        ("view_channel", "manage_channels", "mute_members", "move_members"),
        body=lambda w: {"topic": "Updated"},
    ),
    route_spec(
        "delete_stage_instance",
        "DELETE",
        "/stage-instances/{channel_id}",
        ("view_channel", "manage_channels", "mute_members", "move_members"),
    ),
    route_spec(
        "create_external_event",
        "POST",
        "/guilds/{guild_id}/scheduled-events",
        ("create_events",),
        failing_sets=((), ("manage_events",)),
        body=lambda w: {
            "name": "Meetup",
            "entity_type": 3,
            "privacy_level": 2,
            "scheduled_start_time": w.backend.iso_after(3600),
            "scheduled_end_time": w.backend.iso_after(7200),
            "entity_metadata": {"location": "Hall"},
        },
    ),
    route_spec(
        "create_voice_event",
        "POST",
        "/guilds/{guild_id}/scheduled-events",
        ("view_channel", "create_events", "connect"),
        body=lambda w: {
            "name": "Voice Chat",
            "entity_type": 2,
            "privacy_level": 2,
            "channel_id": str(w.voice),
            "scheduled_start_time": w.backend.iso_after(3600),
        },
    ),
    route_spec(
        "create_stage_event",
        "POST",
        "/guilds/{guild_id}/scheduled-events",
        ("view_channel", "create_events", "manage_channels", "mute_members", "move_members"),
        body=lambda w: {
            "name": "Stage Talk",
            "entity_type": 1,
            "privacy_level": 2,
            "channel_id": str(w.stage),
            "scheduled_start_time": w.backend.iso_after(3600),
        },
    ),
    route_spec(
        "get_voice_event",
        "GET",
        "/guilds/{guild_id}/scheduled-events/{event_id}",
        ("view_channel",),
    ),
    route_spec(
        "get_voice_event_users",
        "GET",
        "/guilds/{guild_id}/scheduled-events/{event_id}/users",
        ("view_channel",),
    ),
    route_spec(
        "edit_own_external_event",
        "PATCH",
        "/guilds/{guild_id}/scheduled-events/{event_id}",
        ("create_events",),
        ("manage_events",),
        setup=lambda w: _seed_external_event(w, creator_is_bot=True),
        body=lambda w: {"name": "Renamed"},
    ),
    route_spec(
        "edit_other_external_event",
        "PATCH",
        "/guilds/{guild_id}/scheduled-events/{event_id}",
        ("manage_events",),
        failing_sets=((), ("create_events",)),
        setup=lambda w: _seed_external_event(w, creator_is_bot=False),
        body=lambda w: {"name": "Renamed"},
    ),
    route_spec(
        "delete_own_external_event",
        "DELETE",
        "/guilds/{guild_id}/scheduled-events/{event_id}",
        ("create_events",),
        ("manage_events",),
        setup=lambda w: _seed_external_event(w, creator_is_bot=True),
    ),
    route_spec(
        "delete_other_external_event",
        "DELETE",
        "/guilds/{guild_id}/scheduled-events/{event_id}",
        ("manage_events",),
        failing_sets=((), ("create_events",)),
        setup=lambda w: _seed_external_event(w, creator_is_bot=False),
    ),
    # --- Group 6: AutoMod (S55) ---
    route_spec("list_automod_rules", "GET", "/guilds/{guild_id}/auto-moderation/rules", ("manage_guild",)),
    route_spec(
        "get_automod_rule", "GET", "/guilds/{guild_id}/auto-moderation/rules/{rule_id}", ("manage_guild",)
    ),
    route_spec(
        "create_automod_block_rule",
        "POST",
        "/guilds/{guild_id}/auto-moderation/rules",
        ("manage_guild",),
        body=lambda w: {
            "name": "Block",
            "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"keyword_filter": ["spam"]},
            "actions": [{"type": 1}],
        },
    ),
    route_spec(
        "create_automod_timeout_rule",
        "POST",
        "/guilds/{guild_id}/auto-moderation/rules",
        ("manage_guild", "moderate_members"),
        body=lambda w: {
            "name": "Timeout",
            "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"keyword_filter": ["spam"]},
            "actions": [{"type": 3, "metadata": {"duration_seconds": 60}}],
        },
    ),
    route_spec(
        "edit_automod_timeout_rule",
        "PATCH",
        "/guilds/{guild_id}/auto-moderation/rules/{rule_id}",
        ("manage_guild", "moderate_members"),
        body=lambda w: {"actions": [{"type": 3, "metadata": {"duration_seconds": 60}}]},
    ),
    route_spec(
        "delete_automod_rule",
        "DELETE",
        "/guilds/{guild_id}/auto-moderation/rules/{rule_id}",
        ("manage_guild",),
    ),
    # --- Other documented guarded routes ---
    route_spec("edit_guild", "PATCH", "/guilds/{guild_id}", ("manage_guild",), body=lambda w: {"name": "G2"}),
    route_spec("get_audit_logs", "GET", "/guilds/{guild_id}/audit-logs", ("view_audit_log",)),
    route_spec("get_vanity_url", "GET", "/guilds/{guild_id}/vanity-url", ("manage_guild",)),
    route_spec(
        "create_role", "POST", "/guilds/{guild_id}/roles", ("manage_roles",), body=lambda w: {"name": "R"}
    ),
    route_spec(
        "edit_role",
        "PATCH",
        "/guilds/{guild_id}/roles/{role_id}",
        ("manage_roles",),
        body=lambda w: {"name": "R2"},
    ),
    route_spec("delete_role", "DELETE", "/guilds/{guild_id}/roles/{role_id}", ("manage_roles",)),
    route_spec(
        "reorder_roles",
        "PATCH",
        "/guilds/{guild_id}/roles",
        ("manage_roles",),
        body=lambda w: [{"id": str(w.role), "position": 1}],
    ),
    route_spec(
        "add_member_role", "PUT", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}", ("manage_roles",)
    ),
    route_spec(
        "remove_member_role",
        "DELETE",
        "/guilds/{guild_id}/members/{user_id}/roles/{role_id}",
        ("manage_roles",),
        setup=_seed_member_role,
    ),
    route_spec("kick_member", "DELETE", "/guilds/{guild_id}/members/{user_id}", ("kick_members",)),
    route_spec("ban_member", "PUT", "/guilds/{guild_id}/bans/{user_id}", ("ban_members",)),
    route_spec(
        "unban_member", "DELETE", "/guilds/{guild_id}/bans/{user_id}", ("ban_members",), setup=_seed_ban
    ),
    route_spec(
        "bulk_ban",
        "POST",
        "/guilds/{guild_id}/bulk-ban",
        ("ban_members", "manage_guild"),
        body=lambda w: {"user_ids": [str(w.member_uid)]},
    ),
    route_spec(
        "edit_own_nick",
        "PATCH",
        "/guilds/{guild_id}/members/@me",
        ("change_nickname",),
        body=lambda w: {"nick": "botnick"},
    ),
    route_spec(
        "edit_member_nick",
        "PATCH",
        "/guilds/{guild_id}/members/{user_id}",
        ("manage_nicknames",),
        body=lambda w: {"nick": "newnick"},
    ),
    route_spec(
        "timeout_member",
        "PATCH",
        "/guilds/{guild_id}/members/{user_id}",
        ("moderate_members",),
        body=lambda w: {"communication_disabled_until": w.backend.iso_after(60)},
    ),
    route_spec(
        "send_message",
        "POST",
        "/channels/{channel_id}/messages",
        ("view_channel", "send_messages"),
        body=lambda w: {"content": "hi"},
    ),
    route_spec(
        "fetch_message",
        "GET",
        "/channels/{channel_id}/messages/{message_id}",
        ("view_channel", "read_message_history"),
    ),
    route_spec(
        "delete_other_message",
        "DELETE",
        "/channels/{channel_id}/messages/{message_id}",
        ("view_channel", "manage_messages"),
        setup=_seed_other_msg,
    ),
    route_spec(
        "bulk_delete_messages",
        "POST",
        "/channels/{channel_id}/messages/bulk-delete",
        ("view_channel", "manage_messages"),
        setup=_seed_second_msg,
        body=lambda w: {"messages": [str(mid) for mid in list(w.backend.messages[w.text])[:2]]},
    ),
    route_spec(
        "pin_message",
        "PUT",
        "/channels/{channel_id}/messages/pins/{message_id}",
        ("view_channel", "read_message_history", "pin_messages"),
    ),
    route_spec(
        "unpin_message",
        "DELETE",
        "/channels/{channel_id}/messages/pins/{message_id}",
        ("view_channel", "read_message_history", "pin_messages"),
        setup=_seed_pin,
    ),
    route_spec(
        "create_invite",
        "POST",
        "/channels/{channel_id}/invites",
        ("view_channel", "create_instant_invite"),
        body=lambda w: {},
    ),
    route_spec(
        "list_channel_invites", "GET", "/channels/{channel_id}/invites", ("view_channel", "manage_channels")
    ),
    route_spec(
        "create_webhook",
        "POST",
        "/channels/{channel_id}/webhooks",
        ("view_channel", "manage_webhooks"),
        body=lambda w: {"name": "Alerts"},
    ),
    # Recorded: webhook reads need Manage Webhooks, not View Channel. Writes to a
    # hidden channel's webhooks are not recorded and keep requiring both.
    route_spec("list_channel_webhooks", "GET", "/channels/{channel_id}/webhooks", ("manage_webhooks",)),
    route_spec("fetch_webhook", "GET", "/webhooks/{webhook_id}", ("manage_webhooks",)),
    route_spec(
        "edit_webhook",
        "PATCH",
        "/webhooks/{webhook_id}",
        ("view_channel", "manage_webhooks"),
        body=lambda w: {"name": "Renamed"},
    ),
    route_spec("delete_webhook", "DELETE", "/webhooks/{webhook_id}", ("view_channel", "manage_webhooks")),
    route_spec("list_guild_webhooks", "GET", "/guilds/{guild_id}/webhooks", ("manage_webhooks",)),
    route_spec(
        "create_public_thread",
        "POST",
        "/channels/{channel_id}/threads",
        ("view_channel", "create_public_threads"),
        body=lambda w: {"name": "pub", "type": 11},
    ),
    route_spec(
        "create_private_thread",
        "POST",
        "/channels/{channel_id}/threads",
        ("view_channel", "create_private_threads"),
        body=lambda w: {"name": "priv", "type": 12},
    ),
    route_spec(
        "clear_reactions",
        "DELETE",
        "/channels/{channel_id}/messages/{message_id}/reactions",
        ("view_channel", "manage_messages"),
        setup=_seed_reaction,
    ),
    route_spec(
        "get_reaction_users",
        "GET",
        "/channels/{channel_id}/messages/{message_id}/reactions/{emoji}",
        ("view_channel", "read_message_history"),
        setup=_seed_reaction,
    ),
)


def _dispatch_spec(
    spec: RoutePermissionSpec, *, perms: tuple[str, ...] | None = None, owner: bool = False
) -> World:
    w = build_world()
    if spec.setup is not None:
        spec.setup(w)
    if owner:
        _set_bot_perms(w)
        w.backend.get_guild(w.gid).owner_id = w.backend.bot_user.id
    elif perms is not None:
        _set_bot_perms(w, *perms)
    path = spec.path(w) if spec.path is not None else resolve(spec.template, w)
    assert path is not None, f"unresolved path for {spec.name}: {spec.template}"
    body = spec.body(w) if spec.body is not None else None
    router.dispatch(w.backend, spec.method, path, json=body)
    return w


@pytest.mark.parametrize("spec", ROUTE_PERMISSION_SPECS, ids=lambda s: s.name)
def test_route_permission_table_passes_required_sets_admin_and_owner(spec: RoutePermissionSpec):
    for pset in spec.passing_sets:
        _dispatch_spec(spec, perms=pset)
    _dispatch_spec(spec, perms=("administrator",))
    _dispatch_spec(spec, owner=True)


@pytest.mark.parametrize("spec", ROUTE_PERMISSION_SPECS, ids=lambda s: s.name)
def test_route_permission_table_rejects_single_removals_without_mutation(spec: RoutePermissionSpec):
    assert spec.failing_sets, f"{spec.name} has no failing permission sets"
    for fset in spec.failing_sets:
        w = build_world()
        if spec.setup is not None:
            spec.setup(w)
        _set_bot_perms(w, *fset)
        before = state(w.backend)
        path = spec.path(w) if spec.path is not None else resolve(spec.template, w)
        assert path is not None
        body = spec.body(w) if spec.body is not None else None
        with pytest.raises(BackendError) as exc:
            router.dispatch(w.backend, spec.method, path, json=body)
        assert exc.value.status == 403, f"{spec.name} with {fset}: got {exc.value}"
        assert state(w.backend) == before, f"{spec.name} mutated state on refusal with {fset}"


# --------------------------------------------------------- gateway event table


@dataclass(frozen=True)
class EventDeliverySpec:
    name: str
    event: str
    payload: Callable[[World], dict[str, Any]]
    allowed_intents: discord.Intents
    allowed_perms: tuple[str, ...]
    denied_intents: discord.Intents
    denied_perms: tuple[str, ...]
    check_allowed: Callable[[World, list[dict[str, Any]]], None]
    check_denied: Callable[[World, list[dict[str, Any]]], None]
    setup: Callable[[World], None] | None = None


def _intents(**flags: bool) -> discord.Intents:
    i = discord.Intents.none()
    for name, value in flags.items():
        setattr(i, name, value)
    return i


def _feed_event(
    w: World, event: str, payload: dict[str, Any], *, intents: discord.Intents, perms: tuple[str, ...]
) -> list[dict[str, Any]]:
    _set_bot_perms(w, *perms)
    seen: list[dict[str, Any]] = []
    gateway = FakeGateway(
        w.backend,
        SimpleNamespace(intents=intents, parsers={event: seen.append}),
    )
    gateway.feed(event, payload)
    return seen


def _expect_delivered(w: World, seen: list[dict[str, Any]]) -> None:
    assert len(seen) == 1


def _expect_dropped(w: World, seen: list[dict[str, Any]]) -> None:
    assert seen == []


def _seed_ephemeral(w: World) -> None:
    msg = w.backend.create_message(
        w.text,
        w.backend.bot_user.id,
        "secret",
        flags=EPHEMERAL_FLAG,
        interaction_metadata={"id": "1", "type": 2, "user": {"id": str(w.member_uid)}},
        broadcast=False,
    )
    w.backend._test_ephemeral_id = msg.id  # type: ignore[attr-defined]


EVENT_DELIVERY_SPECS: tuple[EventDeliverySpec, ...] = (
    EventDeliverySpec(
        name="self_member_update_without_members_intent",
        event="GUILD_MEMBER_UPDATE",
        payload=lambda w: {"guild_id": str(w.gid), "user": {"id": str(w.backend.bot_user.id)}, "nick": "me"},
        allowed_intents=_intents(),
        allowed_perms=(),
        denied_intents=_intents(),
        denied_perms=(),
        check_allowed=_expect_delivered,
        check_denied=_expect_delivered,
    ),
    EventDeliverySpec(
        name="other_member_update_requires_members_intent",
        event="GUILD_MEMBER_UPDATE",
        payload=lambda w: {"guild_id": str(w.gid), "user": {"id": str(w.member_uid)}, "nick": "other"},
        allowed_intents=_intents(members=True),
        allowed_perms=(),
        denied_intents=_intents(),
        denied_perms=(),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="thread_members_update_other_requires_members_intent",
        event="THREAD_MEMBERS_UPDATE",
        payload=lambda w: {
            "id": str(w.thread),
            "guild_id": str(w.gid),
            "added_members": [{"id": str(w.thread), "user_id": str(w.member_uid)}],
        },
        allowed_intents=_intents(guilds=True, members=True),
        allowed_perms=("view_channel",),
        denied_intents=_intents(guilds=True),
        denied_perms=("view_channel",),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="thread_members_update_self_delivered_without_members_intent",
        event="THREAD_MEMBERS_UPDATE",
        payload=lambda w: {
            "id": str(w.thread),
            "guild_id": str(w.gid),
            "added_members": [
                {"id": str(w.thread), "user_id": str(w.member_uid)},
                {"id": str(w.thread), "user_id": str(w.backend.bot_user.id)},
            ],
        },
        allowed_intents=_intents(guilds=True),
        allowed_perms=("view_channel",),
        denied_intents=_intents(),
        denied_perms=("view_channel",),
        check_allowed=lambda w, seen: assert_eq(
            [m["user_id"] for m in seen[0]["added_members"]],
            [str(w.backend.bot_user.id)],
        ),
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="audit_log_entry_create_requires_view_audit_log",
        event="GUILD_AUDIT_LOG_ENTRY_CREATE",
        payload=lambda w: {"guild_id": str(w.gid), "id": "1", "action_type": 30},
        allowed_intents=_intents(moderation=True),
        allowed_perms=("view_audit_log",),
        denied_intents=_intents(moderation=True),
        denied_perms=(),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="guild_ban_add_with_ban_members",
        event="GUILD_BAN_ADD",
        payload=lambda w: {"guild_id": str(w.gid), "user": {"id": str(w.member_uid)}},
        allowed_intents=_intents(moderation=True),
        allowed_perms=("ban_members",),
        denied_intents=_intents(moderation=True),
        denied_perms=(),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="guild_ban_add_with_view_audit_log",
        event="GUILD_BAN_ADD",
        payload=lambda w: {"guild_id": str(w.gid), "user": {"id": str(w.member_uid)}},
        allowed_intents=_intents(moderation=True),
        allowed_perms=("view_audit_log",),
        denied_intents=_intents(moderation=True),
        denied_perms=(),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="invite_create_requires_manage_channels",
        event="INVITE_CREATE",
        payload=lambda w: {"guild_id": str(w.gid), "channel_id": str(w.text), "code": w.invite},
        allowed_intents=_intents(invites=True),
        allowed_perms=("view_channel", "manage_channels"),
        denied_intents=_intents(invites=True),
        denied_perms=("view_channel",),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="invite_delete_requires_manage_channels",
        event="INVITE_DELETE",
        payload=lambda w: {"guild_id": str(w.gid), "channel_id": str(w.text), "code": w.invite},
        allowed_intents=_intents(invites=True),
        allowed_perms=("view_channel", "manage_channels"),
        denied_intents=_intents(invites=True),
        denied_perms=("view_channel",),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="automod_rule_create_requires_manage_guild",
        event="AUTO_MODERATION_RULE_CREATE",
        payload=lambda w: {"guild_id": str(w.gid), "id": str(w.rule)},
        allowed_intents=_intents(auto_moderation_configuration=True),
        allowed_perms=("manage_guild",),
        denied_intents=_intents(auto_moderation_configuration=True),
        denied_perms=(),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="automod_execution_content_requires_message_content",
        event="AUTO_MODERATION_ACTION_EXECUTION",
        payload=lambda w: {
            "guild_id": str(w.gid),
            "channel_id": str(w.text),
            "rule_id": str(w.rule),
            "rule_trigger_type": 1,
            "user_id": str(w.member_uid),
            "action": {"type": 1},
            "content": "secret spam",
            "matched_keyword": "spam",
            "matched_content": "spam",
        },
        allowed_intents=_intents(auto_moderation_execution=True, message_content=True),
        allowed_perms=("view_channel", "manage_guild"),
        denied_intents=_intents(auto_moderation_execution=True, message_content=False),
        denied_perms=("view_channel", "manage_guild"),
        check_allowed=lambda w, seen: assert_eq(
            (seen[0]["content"], seen[0]["matched_content"], seen[0]["matched_keyword"]),
            ("secret spam", "spam", "spam"),
        ),
        check_denied=lambda w, seen: assert_eq(
            (seen[0]["content"], seen[0]["matched_content"], seen[0]["matched_keyword"]),
            ("", None, "spam"),
        ),
    ),
    EventDeliverySpec(
        name="automod_execution_requires_manage_guild",
        event="AUTO_MODERATION_ACTION_EXECUTION",
        payload=lambda w: {
            "guild_id": str(w.gid),
            "channel_id": str(w.text),
            "rule_id": str(w.rule),
            "rule_trigger_type": 1,
            "user_id": str(w.member_uid),
            "action": {"type": 1},
            "content": "spam",
            "matched_keyword": "spam",
            "matched_content": "spam",
        },
        allowed_intents=_intents(auto_moderation_execution=True),
        allowed_perms=("view_channel", "manage_guild"),
        denied_intents=_intents(auto_moderation_execution=True),
        denied_perms=("view_channel",),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="ephemeral_message_create_uses_dm_messages_and_strips_guild",
        event="MESSAGE_CREATE",
        payload=lambda w: {
            "id": "999",
            "channel_id": str(w.text),
            "guild_id": str(w.gid),
            "member": {"roles": []},
            "author": {"id": str(w.backend.bot_user.id)},
            "content": "private",
            "flags": EPHEMERAL_FLAG,
        },
        allowed_intents=_intents(dm_messages=True),
        allowed_perms=(),
        denied_intents=_intents(guild_messages=True, dm_messages=False),
        denied_perms=("view_channel",),
        check_allowed=lambda w, seen: assert_eq(
            (len(seen), "guild_id" in seen[0], "member" in seen[0]), (1, False, False)
        ),
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="message_delete_bulk_strips_ephemeral_ids",
        event="MESSAGE_DELETE_BULK",
        setup=_seed_ephemeral,
        payload=lambda w: {
            "guild_id": str(w.gid),
            "channel_id": str(w.text),
            "ids": [str(w.backend._test_ephemeral_id), str(w.msg)],  # type: ignore[attr-defined]
        },
        allowed_intents=_intents(guild_messages=True),
        allowed_perms=("view_channel",),
        denied_intents=_intents(),
        denied_perms=("view_channel",),
        check_allowed=lambda w, seen: assert_eq(seen[0]["ids"], [str(w.msg)]),
        check_denied=_expect_dropped,
    ),
    EventDeliverySpec(
        name="scheduled_event_user_add_respects_channel_visibility",
        event="GUILD_SCHEDULED_EVENT_USER_ADD",
        payload=lambda w: {
            "guild_id": str(w.gid),
            "guild_scheduled_event_id": str(w.event),
            "user_id": str(w.member_uid),
        },
        allowed_intents=_intents(guild_scheduled_events=True),
        allowed_perms=("view_channel",),
        denied_intents=_intents(guild_scheduled_events=True),
        denied_perms=(),
        check_allowed=_expect_delivered,
        check_denied=_expect_dropped,
    ),
)


def assert_eq(left: Any, right: Any) -> None:
    assert left == right


@pytest.mark.parametrize("spec", EVENT_DELIVERY_SPECS, ids=lambda s: s.name)
def test_event_delivery_table(spec: EventDeliverySpec):
    w_allowed = build_world()
    if spec.setup is not None:
        spec.setup(w_allowed)
    seen_allowed = _feed_event(
        w_allowed,
        spec.event,
        spec.payload(w_allowed),
        intents=spec.allowed_intents,
        perms=spec.allowed_perms,
    )
    spec.check_allowed(w_allowed, seen_allowed)

    w_denied = build_world()
    if spec.setup is not None:
        spec.setup(w_denied)
    seen_denied = _feed_event(
        w_denied,
        spec.event,
        spec.payload(w_denied),
        intents=spec.denied_intents,
        perms=spec.denied_perms,
    )
    spec.check_denied(w_denied, seen_denied)
