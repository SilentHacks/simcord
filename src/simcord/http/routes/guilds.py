"""Guild routes: members, moderation (kick/ban/timeout), roles."""

from __future__ import annotations

from functools import partial
from typing import Any

from ...backend import errors, serializers
from ...backend.access import channel_viewable
from ...enums import AuditLogAction, ChannelType
from .._inputs import (
    DELETE_MESSAGE_SECONDS,
    PRUNE_ROLES_REASON,
    array_of,
    boolean,
    integer,
    nullable,
    object_value,
    snowflake,
    text,
    timestamp,
)
from ..router import RequestContext, route
from .channels import (
    CHANNEL_VALIDATORS,
    forum_tags,
    parse_overwrites,
    require_overwrite_authority,
    validate_channel_fields,
)


@route("POST", "/guilds")
def create_guild(ctx: RequestContext) -> Any:
    # A bot that creates a guild becomes its owner, exactly as on real Discord.
    # ``icon`` is accepted and discarded: there is no image rendering offline.
    backend = ctx.backend
    body = ctx.fields({"name": text}, required=("name",), ignore={"icon": nullable(text)})
    guild = backend.create_guild(body["name"] or "Guild", owner_id=backend.bot_user.id)
    return dict(serializers.guild_payload(backend, guild))


@route("GET", "/guilds/{guild_id}")
def get_guild(ctx: RequestContext) -> Any:
    return dict(serializers.guild_payload(ctx.backend, ctx.backend.get_guild(ctx.int_arg("guild_id"))))


@route("DELETE", "/guilds/{guild_id}")
def delete_guild(ctx: RequestContext) -> Any:
    # Guild.delete() is owner-only on real Discord — there is no permission that
    # grants it. The bot is never an owner by default, so this 403s unless a test
    # has made the bot own the guild. discord.py marks the wrapper deprecated, but
    # the DELETE /guilds/{id} route still exists, so we keep it for parity.
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    guild = backend.get_guild(guild_id)
    if guild.owner_id != backend.bot_user.id:
        raise errors.missing_permissions()
    backend.remove_guild(guild_id)


# Guild fields a bot can edit (`Guild.edit`), mapped 1:1 onto the backend model.
# Nullable fields may be set to None to clear them; channel ids are coerced to int.
_GUILD_EDITABLE = {
    "name": text,
    "description": nullable(text),
    "preferred_locale": nullable(text),
    "afk_timeout": integer,
    "verification_level": partial(integer, minimum=0, maximum=4),
    "default_message_notifications": partial(integer, minimum=0, maximum=1),
    "explicit_content_filter": partial(integer, minimum=0, maximum=2),
    "afk_channel_id": nullable(snowflake),
    "system_channel_id": nullable(snowflake),
    "rules_channel_id": nullable(snowflake),
    "public_updates_channel_id": nullable(snowflake),
}


@route("PATCH", "/guilds/{guild_id}")
def edit_guild(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_guild")
    changes = ctx.fields(_GUILD_EDITABLE)
    old = {key: getattr(backend.get_guild(guild_id), key) for key in changes}
    guild = backend.edit_guild(guild_id, changes)
    audit_changes = [
        {"key": key, "old_value": old[key], "new_value": getattr(guild, key)}
        for key in changes
        if old[key] != getattr(guild, key)
    ]
    if audit_changes:
        backend.record_audit_log(
            guild_id,
            AuditLogAction.GUILD_UPDATE,
            target_id=guild_id,
            changes=audit_changes,
            reason=ctx.reason,
        )
    return dict(serializers.guild_payload(backend, guild))


@route("GET", "/guilds/{guild_id}/threads/active")
def active_guild_threads(ctx: RequestContext) -> Any:
    backend = ctx.backend
    threads = backend.active_threads(ctx.int_arg("guild_id"))
    return serializers.thread_list_payload(backend, threads)


@route("POST", "/guilds/{guild_id}/channels")
def create_guild_channel(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_channels")
    normalized_body = {} if ctx.json is None else dict(object_value(ctx.json, "body"))
    if normalized_body.get("nsfw") is False:
        normalized_body.pop("nsfw")
    # Scalar fields mapped 1:1 onto the Channel model; overwrites are applied
    # separately. Anything else discord.py can send on create (video_quality_mode,
    # default_* forum settings, ...) is unmodelled and so fails loudly rather than
    # being silently dropped.
    body = ctx.fields(
        CHANNEL_VALIDATORS,
        required=("name",),
        reject={"nsfw": "NSFW channel features are not supported."},
        body=normalized_body,
    )
    validate_channel_fields(body, body.get("type", ChannelType.TEXT))
    overwrites = parse_overwrites(ctx, body.get("permission_overwrites", []))
    if overwrites:
        require_overwrite_authority(
            ctx,
            guild_id,
            parent_id=body.get("parent_id"),
            overwrites=overwrites,
        )
    fields: dict[str, Any] = {}
    for key in ("topic", "rate_limit_per_user", "bitrate", "user_limit", "rtc_region"):
        if body.get(key) is not None:
            fields[key] = body[key]
    if "flags" in body:
        fields["flags"] = body["flags"]
    if "available_tags" in body:
        fields["available_tags"] = forum_tags(ctx, body["available_tags"])
    if body.get("parent_id") is not None:
        fields["parent_id"] = body["parent_id"]
    if body.get("position") is not None:
        fields["position"] = body["position"]
    channel = backend.create_channel(
        guild_id,
        body.get("name"),
        type=body.get("type", ChannelType.TEXT),
        overwrites=overwrites,
        **fields,
    )
    backend.record_audit_log(
        guild_id,
        AuditLogAction.CHANNEL_CREATE,
        target_id=channel.id,
        changes=[{"key": "name", "new_value": channel.name}],
        reason=ctx.reason,
    )
    return dict(serializers.channel_payload(backend, channel))


@route("GET", "/guilds/{guild_id}/channels")
def get_guild_channels(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild = backend.get_guild(ctx.int_arg("guild_id"))
    ctx.require_guild_permissions(guild.id)
    return [
        dict(serializers.channel_payload(backend, backend.channels[cid]))
        for cid in guild.channel_ids
        if channel_viewable(backend, cid, backend.bot_user.id)
    ]


@route("GET", "/guilds/{guild_id}/members")
def list_members(ctx: RequestContext) -> Any:
    # The list-members endpoint discord.py's Guild.fetch_members pages through;
    # member *search* by name is the gateway's REQUEST_GUILD_MEMBERS path
    # (Guild.query_members), already served by the fake websocket.
    backend = ctx.backend
    guild = backend.get_guild(ctx.int_arg("guild_id"))
    if not ctx.members_access:
        raise errors.missing_access()
    limit = ctx.query.get("limit", 1)
    after = ctx.query.get("after", 0)
    members = [m for m in sorted(guild.members.values(), key=lambda m: m.user_id) if m.user_id > after]
    return [dict(serializers.member_payload(backend, guild, m)) for m in members[:limit]]


@route("GET", "/guilds/{guild_id}/members/{user_id}")
def get_member(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild = backend.get_guild(ctx.int_arg("guild_id"))
    member = backend.get_member(guild.id, ctx.int_arg("user_id"))
    return dict(serializers.member_payload(backend, guild, member))


@route("PATCH", "/guilds/{guild_id}/members/{user_id}")
def edit_member(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    guild = backend.get_guild(guild_id)
    member = backend.get_member(guild_id, user_id)
    body = ctx.fields(
        {
            "nick": nullable(text),
            "roles": array_of(snowflake),
            "channel_id": nullable(snowflake),
            "communication_disabled_until": nullable(timestamp),
            "mute": boolean,
            "deaf": boolean,
        }
    )
    bot_id = backend.bot_user.id

    # Validate every change before applying any of them, then hand the whole set
    # to the backend so the write and its GUILD_MEMBER_UPDATE stay atomic — a
    # partial edit that 403s halfway would desync the bot's cache.
    changes: dict[str, Any] = {}
    log: list[tuple[int, dict[str, Any], dict[str, Any]]] = []  # (action_type, changes, options)
    old_nick, old_timeout, old_roles = member.nick, member.timed_out_until, list(member.role_ids)
    old_mute, old_deaf = member.mute, member.deaf
    if "nick" in body:
        perm = "change_nickname" if user_id == bot_id else "manage_nicknames"
        ctx.require_guild_permissions(guild_id, perm)
        if user_id != bot_id:
            backend.require_hierarchy(guild_id, bot_id, user_id)
        changes["nick"] = body["nick"]
    if "roles" in body:
        ctx.require_guild_permissions(guild_id, "manage_roles")
        new_roles = body["roles"]
        for role_id in set(new_roles) ^ set(member.role_ids):  # only the added/removed roles
            backend.require_role_assignable(guild_id, bot_id, role_id)
        changes["role_ids"] = new_roles
    if "communication_disabled_until" in body:
        ctx.require_guild_permissions(guild_id, "moderate_members")
        backend.require_hierarchy(guild_id, bot_id, user_id)
        changes["timed_out_until"] = body["communication_disabled_until"]
    for key in ("mute", "deaf"):
        if key in body:
            ctx.require_guild_permissions(guild_id, "deafen_members" if key == "deaf" else "mute_members")
            backend.require_hierarchy(guild_id, bot_id, user_id)
            changes[key] = body[key]

    target_channel = None
    if "channel_id" in body:
        ctx.require_guild_permissions(guild_id, "move_members")
        backend.require_hierarchy(guild_id, bot_id, user_id)
        target_channel = body["channel_id"]
        if target_channel is not None:
            destination = backend.get_channel(target_channel)
            if destination.guild_id != guild_id:
                raise errors.unknown_channel()
            if destination.type not in (ChannelType.VOICE, ChannelType.STAGE_VOICE):
                raise errors.cannot_execute_on_channel_type()
            ctx.require_channel_permissions(target_channel, "connect")
    member = backend.edit_member(
        guild_id, user_id, changes, move_voice="channel_id" in body, channel_id=target_channel
    )
    if "channel_id" in body:
        if target_channel is None:
            log.append((AuditLogAction.MEMBER_DISCONNECT, {}, {}))
        else:
            log.append((AuditLogAction.MEMBER_MOVE, {}, {"channel_id": str(target_channel), "count": "1"}))

    member_changes: list[dict[str, Any]] = []
    if "nick" in changes and old_nick != member.nick:
        member_changes.append({"key": "nick", "old_value": old_nick, "new_value": member.nick})
    if "timed_out_until" in changes and old_timeout != member.timed_out_until:
        member_changes.append(
            {
                "key": "communication_disabled_until",
                "old_value": old_timeout,
                "new_value": member.timed_out_until,
            }
        )
    if "mute" in changes and old_mute != member.mute:
        member_changes.append({"key": "mute", "old_value": old_mute, "new_value": member.mute})
    if "deaf" in changes and old_deaf != member.deaf:
        member_changes.append({"key": "deaf", "old_value": old_deaf, "new_value": member.deaf})
    if member_changes:
        log.append((AuditLogAction.MEMBER_UPDATE, {"_changes": member_changes}, {}))
    if "role_ids" in changes:
        added = [r for r in member.role_ids if r not in old_roles]
        removed = [r for r in old_roles if r not in member.role_ids]
        options: dict[str, Any] = {}
        if added:
            options["$add"] = [{"id": str(r), "name": backend.get_role(guild_id, r).name} for r in added]
        if removed:
            options["$remove"] = [{"id": str(r), "name": backend.get_role(guild_id, r).name} for r in removed]
        if options:
            log.append((AuditLogAction.MEMBER_ROLE_UPDATE, {}, options))

    for action_type, extra, options in log:
        backend.record_audit_log(
            guild_id,
            action_type,
            target_id=user_id,
            changes=extra.get("_changes", []),
            options=options,
            reason=ctx.reason,
        )
    return dict(serializers.member_payload(backend, guild, member))


@route("PATCH", "/guilds/{guild_id}/members/@me")
def edit_my_member(ctx: RequestContext) -> Any:
    # The bot editing its own member — in practice its nickname (``guild.me.edit``).
    # avatar/banner/bio are bot-self-only fields simcord does not model, so they
    # fail loudly via ctx.fields rather than being silently dropped.
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    guild = backend.get_guild(guild_id)
    bot_id = backend.bot_user.id
    body = ctx.fields({"nick": nullable(text)})
    if "nick" in body:
        ctx.require_guild_permissions(guild_id, "change_nickname")
        member = backend.edit_member(guild_id, bot_id, {"nick": body["nick"]})
    else:
        member = backend.get_member(guild_id, bot_id)
    return dict(serializers.member_payload(backend, guild, member))


@route("PUT", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}")
def add_member_role(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "manage_roles")
    backend.get_member(guild_id, user_id)
    role = backend.get_role(guild_id, ctx.int_arg("role_id"))
    backend.require_role_assignable(guild_id, backend.bot_user.id, role.id)
    ctx.fields()
    backend.add_member_role(guild_id, user_id, role.id)
    backend.record_audit_log(
        guild_id,
        AuditLogAction.MEMBER_ROLE_UPDATE,
        target_id=user_id,
        options={"$add": [{"id": str(role.id), "name": role.name}]},
        reason=ctx.reason,
    )


@route("DELETE", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}")
def remove_member_role(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    role_id = ctx.int_arg("role_id")
    ctx.require_guild_permissions(guild_id, "manage_roles")
    backend.get_member(guild_id, user_id)
    backend.require_role_assignable(guild_id, backend.bot_user.id, role_id)
    role = backend.get_role(guild_id, role_id)
    backend.remove_member_role(guild_id, user_id, role_id)
    backend.record_audit_log(
        guild_id,
        AuditLogAction.MEMBER_ROLE_UPDATE,
        target_id=user_id,
        options={"$remove": [{"id": str(role.id), "name": role.name}]},
        reason=ctx.reason,
    )


@route("DELETE", "/guilds/{guild_id}/members/{user_id}")
def kick(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "kick_members")
    backend.require_hierarchy(guild_id, backend.bot_user.id, user_id)
    backend.remove_member(guild_id, user_id)
    backend.record_audit_log(guild_id, AuditLogAction.MEMBER_KICK, target_id=user_id, reason=ctx.reason)


@route("PUT", "/guilds/{guild_id}/bans/{user_id}")
def ban(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "ban_members")
    backend.require_hierarchy(guild_id, backend.bot_user.id, user_id)
    backend.get_user(user_id)
    ctx.fields(ignore={"delete_message_seconds": DELETE_MESSAGE_SECONDS})
    backend.apply_ban(guild_id, user_id, ctx.reason)
    backend.record_audit_log(guild_id, AuditLogAction.MEMBER_BAN, target_id=user_id, reason=ctx.reason)


@route("DELETE", "/guilds/{guild_id}/bans/{user_id}")
def unban(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "ban_members")
    backend.remove_ban(guild_id, user_id)
    backend.record_audit_log(guild_id, AuditLogAction.MEMBER_UNBAN, target_id=user_id, reason=ctx.reason)


@route("POST", "/guilds/{guild_id}/bulk-ban")
def bulk_ban(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "ban_members", "manage_guild")
    guild = backend.get_guild(guild_id)
    body = ctx.fields(
        {"user_ids": array_of(snowflake)},
        required=("user_ids",),
        ignore={"delete_message_seconds": DELETE_MESSAGE_SECONDS},
    )
    user_ids = body["user_ids"]
    if not user_ids:
        # Real Discord 400s a bulk ban with no users; the per-user failed list is
        # how it reports users that simply could not be banned (a 200 response).
        raise errors.invalid_form_body("user_ids: This field is required")
    banned: list[int] = []
    failed: list[int] = []
    for user_id in user_ids:
        if user_id in guild.bans:
            failed.append(user_id)
            continue
        try:
            backend.require_hierarchy(guild_id, backend.bot_user.id, user_id)
        except errors.BackendError:
            failed.append(user_id)
            continue
        backend.apply_ban(guild_id, user_id, ctx.reason)
        backend.record_audit_log(guild_id, AuditLogAction.MEMBER_BAN, target_id=user_id, reason=ctx.reason)
        banned.append(user_id)
    return {
        "banned_users": [str(u) for u in banned],
        "failed_users": [str(u) for u in failed],
    }


def _prunable(backend: Any, guild: Any) -> list[int]:
    """Members eligible for prune: no roles beyond @everyone, never the bot or owner.

    SimCord has no presence/last-activity history, so "inactive" is modelled as
    "roleless" — documented in the moderation guide as a deliberate simplification.
    """
    return [
        uid
        for uid, member in guild.members.items()
        if uid != backend.bot_user.id and uid != guild.owner_id and not member.role_ids
    ]


@route("GET", "/guilds/{guild_id}/prune")
def estimate_prune(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_guild", "kick_members")
    return {"pruned": len(_prunable(ctx.backend, ctx.backend.get_guild(guild_id)))}


@route("POST", "/guilds/{guild_id}/prune")
def prune_members(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_guild", "kick_members")
    guild = backend.get_guild(guild_id)
    body = ctx.fields(
        {"compute_prune_count": boolean, "days": partial(integer, minimum=1, maximum=30)},
        reject={"include_roles": PRUNE_ROLES_REASON},
    )
    targets = _prunable(backend, guild)
    for user_id in targets:
        backend.remove_member(guild_id, user_id)
    backend.record_audit_log(
        guild_id,
        AuditLogAction.MEMBER_PRUNE,
        target_id=guild_id,
        options={"delete_member_days": str(body.get("days", 7)), "members_removed": str(len(targets))},
        reason=ctx.reason,
    )
    # discord.py serialises compute_prune_count as the string "true"/"false".
    compute = body.get("compute_prune_count", True)
    return {"pruned": len(targets) if compute else None}


def _ban_payload(ctx: RequestContext, user_id: int, reason: Any) -> dict[str, Any]:
    return {"user": dict(serializers.user_payload(ctx.backend.get_user(user_id))), "reason": reason}


@route("GET", "/guilds/{guild_id}/bans")
def get_bans(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "ban_members", "view_audit_log", any_of=True)
    guild = ctx.backend.get_guild(guild_id)
    before = ctx.query.get("before")
    after = ctx.query.get("after", 0)
    limit = ctx.query.get("limit", 1000)
    if before is not None:
        ids = sorted(uid for uid in guild.bans if uid < before)[-limit:]
    else:
        ids = sorted(uid for uid in guild.bans if uid > after)[:limit]
    return [_ban_payload(ctx, uid, guild.bans[uid]) for uid in ids]


@route("GET", "/guilds/{guild_id}/bans/{user_id}")
def get_ban(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "ban_members", "view_audit_log", any_of=True)
    guild = ctx.backend.get_guild(guild_id)
    user_id = ctx.int_arg("user_id")
    if user_id not in guild.bans:
        raise errors.unknown_ban()
    return _ban_payload(ctx, user_id, guild.bans[user_id])


def _edit_voice_state(ctx: RequestContext, guild_id: int, user_id: int, *, self_update: bool) -> None:
    backend = ctx.backend
    body = ctx.fields(
        {
            "channel_id": snowflake,
            "request_to_speak_timestamp": nullable(timestamp),
            "suppress": boolean,
        }
    )
    state = backend.get_guild(guild_id).voice_states.get(user_id)
    if state is None or state.channel_id is None:
        if not self_update:
            ctx.require_guild_permissions(guild_id, "mute_members")
        raise errors.target_not_connected_to_voice()
    channel = backend.get_channel(state.channel_id)
    if channel.type != ChannelType.STAGE_VOICE:
        raise errors.cannot_execute_on_channel_type()
    if "channel_id" in body and body["channel_id"] != state.channel_id:
        raise errors.invalid_form_body("channel_id must match the user's connected channel")
    if self_update:
        if body.get("suppress") is False:
            ctx.require_channel_permissions(channel.id, "mute_members")
        if body.get("request_to_speak_timestamp") is not None:
            ctx.require_channel_permissions(channel.id, "request_to_speak")
    else:
        ctx.require_channel_permissions(channel.id, "mute_members")
    flags: dict[str, Any] = {}
    if "suppress" in body:
        suppress = bool(body["suppress"])
        flags["suppress"] = suppress
        if not self_update:
            if suppress:
                flags["request_to_speak_timestamp"] = None
            elif not backend.get_user(user_id).bot:
                flags["request_to_speak_timestamp"] = backend.now_iso()
    if "request_to_speak_timestamp" in body:
        flags["request_to_speak_timestamp"] = body["request_to_speak_timestamp"]
    backend.set_voice_state(guild_id, user_id, state.channel_id, **flags)


@route("PATCH", "/guilds/{guild_id}/voice-states/@me")
def edit_my_voice_state(ctx: RequestContext) -> Any:
    # The bot's own stage voice state (request-to-speak / un-suppress).
    _edit_voice_state(ctx, ctx.int_arg("guild_id"), ctx.backend.bot_user.id, self_update=True)


@route("PATCH", "/guilds/{guild_id}/voice-states/{user_id}")
def edit_voice_state(ctx: RequestContext) -> Any:
    # Inviting another member to speak / suppressing them needs mute_members on the stage channel.
    _edit_voice_state(ctx, ctx.int_arg("guild_id"), ctx.int_arg("user_id"), self_update=False)


def _voice_state(ctx: RequestContext, guild_id: int, user_id: int, *, require_connect: bool) -> Any:
    state = ctx.backend.get_guild(guild_id).voice_states.get(user_id)
    if state is None:
        raise errors.target_not_connected_to_voice()
    if require_connect and state.channel_id is not None:
        ctx.require_channel_permissions(state.channel_id, "connect")
    return serializers.voice_state_payload(ctx.backend, state)


@route("GET", "/guilds/{guild_id}/voice-states/@me")
def get_my_voice_state(ctx: RequestContext) -> Any:
    return _voice_state(ctx, ctx.int_arg("guild_id"), ctx.backend.bot_user.id, require_connect=False)


@route("GET", "/guilds/{guild_id}/voice-states/{user_id}")
def get_voice_state(ctx: RequestContext) -> Any:
    return _voice_state(ctx, ctx.int_arg("guild_id"), ctx.int_arg("user_id"), require_connect=True)


@route("GET", "/guilds/{guild_id}/vanity-url")
def get_vanity_url(ctx: RequestContext) -> Any:
    # Guild.vanity_invite() reads {code} here, then (if a code is set) fetches the
    # invite itself. A guild with no vanity code reports None, which discord.py
    # surfaces as ``vanity_invite() -> None``. The code is settable in the world
    # builder (GuildHandle.set_vanity_url) so the populated path is real, not faked.
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_guild")
    guild = ctx.backend.get_guild(guild_id)
    if guild.vanity_url_code is None:
        return {"code": None}
    invite = ctx.backend.invites.get(guild.vanity_url_code)
    return {"code": guild.vanity_url_code, "uses": invite.uses if invite else 0}


_ROLE_SCHEMA = {
    "name": nullable(text),
    "permissions": nullable(snowflake),
    "hoist": nullable(boolean),
    "mentionable": nullable(boolean),
    "color": nullable(integer),
    "colors": nullable(object_value),
}


def _role_color(ctx: RequestContext, body: dict[str, Any]) -> int | None:
    colors = body.get("colors") or {}
    refused = {
        name: "Gradient role colors are not modeled."
        for name in ("secondary_color", "tertiary_color")
        if colors.get(name) is not None
    }
    schema = {
        "primary_color": nullable(integer),
        **{name: nullable(integer) for name in ("secondary_color", "tertiary_color") if name not in refused},
    }
    fields = ctx.fields(schema, reject=refused, body=colors)
    return fields.get("primary_color", body.get("color"))


@route("POST", "/guilds/{guild_id}/roles")
def create_role(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    bot_id = backend.bot_user.id
    ctx.require_guild_permissions(guild_id, "manage_roles")
    body = ctx.fields(_ROLE_SCHEMA)
    new_permissions = body.get("permissions") or 0
    backend.require_can_grant(guild_id, bot_id, new_permissions)
    # Newer discord.py sends the gradient-colour object; we model a single colour,
    # so honour its primary (mirrors edit_role).
    color = _role_color(ctx, body)
    role = backend.create_role(
        guild_id,
        body.get("name") or "new role",
        permissions=new_permissions,
        hoist=bool(body.get("hoist", False)),
        mentionable=bool(body.get("mentionable", False)),
        color=color if color is not None else 0,
    )
    backend.record_audit_log(
        guild_id,
        AuditLogAction.ROLE_CREATE,
        target_id=role.id,
        changes=[{"key": "name", "new_value": role.name}],
        reason=ctx.reason,
    )
    return dict(serializers.role_payload(role))


@route("PATCH", "/guilds/{guild_id}/roles/{role_id}")
def edit_role(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    role_id = ctx.int_arg("role_id")
    bot_id = backend.bot_user.id
    ctx.require_guild_permissions(guild_id, "manage_roles")
    backend.get_role(guild_id, role_id)
    body = ctx.fields(_ROLE_SCHEMA)

    # Validate before mutating: a role above the bot can't be edited, and the
    # bot can't grant permissions it lacks.
    backend.require_role_assignable(guild_id, bot_id, role_id)
    if "permissions" in body and body["permissions"] is not None:
        backend.require_can_grant(guild_id, bot_id, body["permissions"])

    changes: dict[str, Any] = {
        key: body[key] for key in ("name", "hoist", "mentionable", "color") if body.get(key) is not None
    }
    if "colors" in body:
        color = _role_color(ctx, body)
        if color is not None:
            changes["color"] = color
    if body.get("permissions") is not None:
        changes["permissions"] = body["permissions"]
    old = {key: getattr(backend.get_role(guild_id, role_id), key) for key in changes}
    role = backend.edit_role(guild_id, role_id, changes)
    audit_changes = [
        {"key": key, "old_value": old[key], "new_value": getattr(role, key)}
        for key in changes
        if old[key] != getattr(role, key)
    ]
    if audit_changes:
        backend.record_audit_log(
            guild_id, AuditLogAction.ROLE_UPDATE, target_id=role_id, changes=audit_changes, reason=ctx.reason
        )
    return dict(serializers.role_payload(role))


@route("DELETE", "/guilds/{guild_id}/roles/{role_id}")
def delete_role(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    role_id = ctx.int_arg("role_id")
    ctx.require_guild_permissions(guild_id, "manage_roles")
    role = ctx.backend.get_role(guild_id, role_id)
    ctx.backend.require_role_assignable(guild_id, ctx.backend.bot_user.id, role_id)
    if role.managed or role_id == guild_id:
        raise errors.missing_permissions()
    ctx.backend.delete_role(guild_id, role_id)
    ctx.backend.record_audit_log(
        guild_id,
        AuditLogAction.ROLE_DELETE,
        target_id=role_id,
        changes=[{"key": "name", "old_value": role.name}],
        reason=ctx.reason,
    )


@route("GET", "/guilds/{guild_id}/roles")
def get_roles(ctx: RequestContext) -> Any:
    guild = ctx.backend.get_guild(ctx.int_arg("guild_id"))
    return [dict(r) for r in serializers.roles_payload(guild)]


@route("GET", "/guilds/{guild_id}/roles/{role_id}")
def get_role(ctx: RequestContext) -> Any:
    role = ctx.backend.get_role(ctx.int_arg("guild_id"), ctx.int_arg("role_id"))
    return dict(serializers.role_payload(role))


@route("PATCH", "/guilds/{guild_id}/roles")
def move_role_positions(ctx: RequestContext) -> Any:
    # discord.py's Guild.edit_role_positions PATCHes the whole ordering as a JSON
    # list (not an object), vetted item-by-item by list_fields.
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    bot_id = backend.bot_user.id
    ctx.require_guild_permissions(guild_id, "manage_roles")
    positions = ctx.list_fields({"id": snowflake, "position": nullable(integer)}, required=("id",))
    # Validate the whole batch before moving anything: the bot can neither touch a
    # role at/above its own top role nor lift one to/above it. Rejecting up front
    # keeps the move atomic, as on real Discord, rather than half-applying it.
    guild = backend.get_guild(guild_id)
    for item in positions:
        if item.get("position") is None or int(item["id"]) not in guild.roles:
            continue
        backend.require_role_assignable(guild_id, bot_id, int(item["id"]))
        backend.require_position_assignable(guild_id, bot_id, int(item["position"]))
    guild = backend.reorder_roles(guild_id, positions)
    return [dict(r) for r in serializers.roles_payload(guild)]
