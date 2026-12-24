"""Guild routes: members, moderation (kick/ban/timeout), roles."""

from __future__ import annotations

from functools import partial
from typing import Any

from ...backend import errors, serializers
from ...backend.access import channel_accessible, channel_viewable
from ...enums import AuditLogAction, ChannelType
from .._inputs import (
    DELETE_MESSAGE_SECONDS,
    PRUNE_ROLES_REASON,
    array_of,
    boolean,
    int_choice,
    integer,
    length,
    nullable,
    object_value,
    snowflake,
    text,
    timestamp,
)
from .._limits import require_room
from .._paging import page
from ..router import RequestContext, UnsupportedField, route
from .channels import (
    CHANNEL_VALIDATORS,
    forum_tags,
    parse_overwrites,
    require_category,
    require_overwrite_authority,
    type_settings,
    validate_channel_fields,
)


@route("GET", "/guilds/{guild_id}")
def get_guild(ctx: RequestContext) -> Any:
    guild = ctx.backend.get_guild(ctx.int_arg("guild_id"))
    with_counts = ctx.query.get("with_counts", False)
    return dict(serializers.guild_payload(ctx.backend, guild, with_counts=with_counts))


_GUILD_CHANNEL_TYPES = (
    ChannelType.TEXT,
    ChannelType.VOICE,
    ChannelType.CATEGORY,
    ChannelType.NEWS,
    ChannelType.STAGE_VOICE,
    ChannelType.FORUM,
)


def _guild_name(value: Any, name: str) -> str:
    return length(2, 100, text)(text(value, name).strip(), name)


_GUILD_CHANNELS = ("afk_channel_id", "system_channel_id", "rules_channel_id", "public_updates_channel_id")
# Guild fields a bot can edit (`Guild.edit`), mapped 1:1 onto the backend model.
# Nullable fields may be set to None to clear them; channel ids are coerced to int.
_GUILD_EDITABLE = {
    "name": _guild_name,
    "description": nullable(text),
    "preferred_locale": nullable(text),
    "afk_timeout": int_choice(60, 300, 900, 1800, 3600),
    "verification_level": partial(integer, minimum=0, maximum=4),
    "default_message_notifications": partial(integer, minimum=0, maximum=1),
    "explicit_content_filter": partial(integer, minimum=0, maximum=2),
    **{name: nullable(snowflake) for name in _GUILD_CHANNELS},
}


@route("PATCH", "/guilds/{guild_id}")
def edit_guild(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_guild")
    changes = ctx.fields(_GUILD_EDITABLE)
    guild = backend.get_guild(guild_id)
    for name in changes.keys() & _GUILD_CHANNELS:
        if changes[name] is None:
            continue
        if changes[name] not in guild.channel_ids:
            raise errors.invalid_form_body(f"{name} must be a channel in this guild")
        if name == "afk_channel_id" and backend.channels[changes[name]].type != ChannelType.VOICE:
            raise errors.invalid_form_body("afk_channel_id must be a voice channel")
    before = backend.audit_fields(guild)
    backend.edit_guild(guild_id, changes)
    ctx.audit(
        guild_id,
        AuditLogAction.GUILD_UPDATE,
        target_id=guild_id,
        before=before,
        after=backend.audit_fields(guild),
    )
    return dict(serializers.guild_payload(backend, guild))


@route("GET", "/guilds/{guild_id}/threads/active")
def active_guild_threads(ctx: RequestContext) -> Any:
    backend = ctx.backend
    threads = [
        thread
        for thread in backend.active_threads(ctx.int_arg("guild_id"))
        if channel_accessible(backend, thread.id, backend.bot_user.id)
    ]
    threads.sort(key=lambda thread: thread.id, reverse=True)
    return serializers.thread_list_payload(backend, threads)


@route("POST", "/guilds/{guild_id}/channels")
def create_guild_channel(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_channels")
    normalized_body = {} if ctx.json is None else dict(object_value(ctx.json, "body"))
    if normalized_body.get("nsfw") is False:
        normalized_body.pop("nsfw")
    channel_type = integer(normalized_body.get("type", ChannelType.TEXT), "type")
    if channel_type in (14, 16):
        raise UnsupportedField(
            ctx.method, ctx.path, ["type"], note="Directory and media channels are not supported."
        )
    if channel_type not in _GUILD_CHANNEL_TYPES:
        raise errors.invalid_form_body("type must be a kind of server channel")
    # Scalar fields are mapped 1:1 onto the Channel model; the rest need parsing first.
    body = ctx.fields(
        {**CHANNEL_VALIDATORS, **type_settings(channel_type)},
        required=("name",),
        reject={"nsfw": "NSFW channel features are not supported."},
        body=normalized_body,
    )
    validate_channel_fields(body, channel_type)
    require_category(ctx, guild_id, channel_type, body.get("parent_id"))
    overwrites = parse_overwrites(ctx, body.get("permission_overwrites", []))
    if overwrites:
        require_overwrite_authority(ctx, guild_id, overwrites=overwrites)
    require_room("permission overwrites", 0, len(overwrites))
    require_room("channels", len(backend.get_guild(guild_id).channel_ids))
    if "available_tags" in body:
        body["available_tags"] = forum_tags(ctx, body["available_tags"])
    fields = {
        key: value
        for key, value in body.items()
        if value is not None and key not in ("name", "type", "permission_overwrites")
    }
    channel = backend.create_channel(
        guild_id,
        body["name"],
        type=channel_type,
        overwrites=overwrites,
        **fields,
    )
    ctx.audit(
        guild_id,
        AuditLogAction.CHANNEL_CREATE,
        target_id=channel.id,
        after=backend.audit_fields(channel),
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
    members, _ = page(
        guild.members.values(),
        ctx.query.get("limit", 1),
        key=lambda m: m.user_id,
        after=ctx.query.get("after"),
    )
    return [dict(serializers.member_payload(backend, guild, m)) for m in members]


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
    before, old_roles = backend.audit_fields(member), list(member.role_ids)
    voice = guild.voice_states.get(user_id)
    old_channel = voice.channel_id if voice is not None else None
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
    if target_channel != old_channel and "channel_id" in body:
        # Discord leaves the target of both actions null: one entry can cover many members.
        if target_channel is None:
            ctx.audit(guild_id, AuditLogAction.MEMBER_DISCONNECT, options={"count": "1"})
        else:
            ctx.audit(
                guild_id,
                AuditLogAction.MEMBER_MOVE,
                options={"channel_id": str(target_channel), "count": "1"},
            )
    ctx.audit(
        guild_id,
        AuditLogAction.MEMBER_UPDATE,
        target_id=user_id,
        before=before,
        after=backend.audit_fields(member),
    )
    _audit_roles(ctx, guild_id, user_id, old_roles, member.role_ids)
    return dict(serializers.member_payload(backend, guild, member))


def _audit_roles(ctx: RequestContext, guild_id: int, user_id: int, old: list[int], new: list[int]) -> None:
    """Log gained and lost roles, which take the place of a member's changed fields."""
    roles = ctx.backend.get_guild(guild_id).roles
    changes = [
        {"key": key, "new_value": [{"id": str(r), "name": roles[r].name} for r in changed]}
        for key, changed in (
            ("$add", [r for r in new if r not in old]),
            ("$remove", [r for r in old if r not in new]),
        )
        if changed
    ]
    if changes:
        ctx.audit(guild_id, AuditLogAction.MEMBER_ROLE_UPDATE, target_id=user_id, changes=changes)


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
        before = backend.audit_fields(backend.get_member(guild_id, bot_id))
        member = backend.edit_member(guild_id, bot_id, {"nick": body["nick"]})
        ctx.audit(
            guild_id,
            AuditLogAction.MEMBER_UPDATE,
            target_id=bot_id,
            before=before,
            after=backend.audit_fields(member),
        )
    else:
        member = backend.get_member(guild_id, bot_id)
    return dict(serializers.member_payload(backend, guild, member))


@route("PUT", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}")
def add_member_role(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "manage_roles")
    member = backend.get_member(guild_id, user_id)
    role = backend.get_role(guild_id, ctx.int_arg("role_id"))
    backend.require_role_assignable(guild_id, backend.bot_user.id, role.id)
    ctx.fields()
    old = list(member.role_ids)
    backend.add_member_role(guild_id, user_id, role.id)
    _audit_roles(ctx, guild_id, user_id, old, member.role_ids)


@route("DELETE", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}")
def remove_member_role(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    role_id = ctx.int_arg("role_id")
    ctx.require_guild_permissions(guild_id, "manage_roles")
    member = backend.get_member(guild_id, user_id)
    backend.require_role_assignable(guild_id, backend.bot_user.id, role_id)
    backend.get_role(guild_id, role_id)
    old = list(member.role_ids)
    backend.remove_member_role(guild_id, user_id, role_id)
    _audit_roles(ctx, guild_id, user_id, old, member.role_ids)


@route("DELETE", "/guilds/{guild_id}/members/{user_id}")
def kick(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "kick_members")
    backend.require_hierarchy(guild_id, backend.bot_user.id, user_id)
    backend.remove_member(guild_id, user_id)
    ctx.audit(guild_id, AuditLogAction.MEMBER_KICK, target_id=user_id)


@route("PUT", "/guilds/{guild_id}/bans/{user_id}")
def ban(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "ban_members")
    backend.require_hierarchy(guild_id, backend.bot_user.id, user_id)
    backend.get_user(user_id)
    body = ctx.fields({"delete_message_seconds": DELETE_MESSAGE_SECONDS})
    backend.apply_ban(
        guild_id,
        user_id,
        ctx.reason,
        delete_message_seconds=body.get("delete_message_seconds", ctx.query.get("delete_message_seconds", 0)),
    )
    ctx.audit(guild_id, AuditLogAction.MEMBER_BAN, target_id=user_id)


@route("DELETE", "/guilds/{guild_id}/bans/{user_id}")
def unban(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    user_id = ctx.int_arg("user_id")
    ctx.require_guild_permissions(guild_id, "ban_members")
    backend.remove_ban(guild_id, user_id)
    ctx.audit(guild_id, AuditLogAction.MEMBER_UNBAN, target_id=user_id)


@route("POST", "/guilds/{guild_id}/bulk-ban")
def bulk_ban(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "ban_members", "manage_guild")
    guild = backend.get_guild(guild_id)
    body = ctx.fields(
        {
            "user_ids": length(1, 200, array_of(snowflake)),
            "delete_message_seconds": DELETE_MESSAGE_SECONDS,
        },
        required=("user_ids",),
    )
    banned: list[int] = []
    failed: list[int] = []
    for user_id in dict.fromkeys(body["user_ids"]):
        try:
            backend.get_user(user_id)
            backend.require_hierarchy(guild_id, backend.bot_user.id, user_id)
        except errors.BackendError:
            failed.append(user_id)
        else:
            (failed if user_id in guild.bans else banned).append(user_id)
    if not banned:
        raise errors.failed_to_ban()
    for user_id in banned:
        backend.apply_ban(
            guild_id, user_id, ctx.reason, delete_message_seconds=body.get("delete_message_seconds", 0)
        )
        ctx.audit(guild_id, AuditLogAction.MEMBER_BAN, target_id=user_id)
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
    if targets:
        ctx.audit(
            guild_id,
            AuditLogAction.MEMBER_PRUNE,
            options={"delete_member_days": str(body.get("days", 7)), "members_removed": str(len(targets))},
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
    after = ctx.query.get("after")
    ids, _ = page(
        guild.bans,
        ctx.query.get("limit", 1000),
        key=int,
        before=before,
        after=after if before is None else None,
    )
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
    "name": nullable(length(0, 100, text)),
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
    new_permissions = body.get("permissions")
    if new_permissions is None:
        new_permissions = backend.get_guild(guild_id).everyone_role.permissions
    backend.require_can_grant(guild_id, bot_id, new_permissions)
    # Newer discord.py sends the gradient-colour object; we model a single colour,
    # so honour its primary (mirrors edit_role).
    color = _role_color(ctx, body)
    require_room("roles", len(backend.get_guild(guild_id).roles))
    role = backend.create_role(
        guild_id,
        body.get("name") or "new role",
        permissions=new_permissions,
        hoist=bool(body.get("hoist", False)),
        mentionable=bool(body.get("mentionable", False)),
        color=color if color is not None else 0,
    )
    ctx.audit(guild_id, AuditLogAction.ROLE_CREATE, target_id=role.id, after=backend.audit_fields(role))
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
    before = backend.audit_fields(backend.get_role(guild_id, role_id))
    role = backend.edit_role(guild_id, role_id, changes)
    ctx.audit(
        guild_id,
        AuditLogAction.ROLE_UPDATE,
        target_id=role_id,
        before=before,
        after=backend.audit_fields(role),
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
    before = ctx.backend.audit_fields(role)
    ctx.backend.delete_role(guild_id, role_id)
    ctx.audit(guild_id, AuditLogAction.ROLE_DELETE, target_id=role_id, before=before)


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
    old_positions = {role.id: role.position for role in guild.roles.values()}
    guild = backend.reorder_roles(guild_id, positions)
    if moved := sum(role.position != old_positions[role.id] for role in guild.roles.values()):
        ctx.audit(guild_id, AuditLogAction.ROLE_POSITION_UPDATE, options={"count": str(moved)})
    return [dict(r) for r in serializers.roles_payload(guild)]
