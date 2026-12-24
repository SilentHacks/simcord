"""Guild scheduled-event routes: CRUD plus the subscriber list."""

from __future__ import annotations

from typing import Any

from ...backend import errors, serializers
from ...backend.access import channel_accessible
from ...enums import AuditLogAction
from .._inputs import int_choice, nullable, object_value, snowflake, text, timestamp
from .._limits import require_room
from .._paging import page
from ..router import RequestContext, route

_VOICE_ENTITY_TYPES = (1, 2)  # STAGE_INSTANCE, VOICE
_STAGE_MOD_PERMS = ("manage_channels", "mute_members", "move_members")
_EVENT_CREATE_FIELDS = {
    "name": text,
    "description": nullable(text),
    "entity_type": int_choice(1, 2, 3),
    "scheduled_start_time": timestamp,
    "scheduled_end_time": nullable(timestamp),
    "channel_id": nullable(snowflake),
    "entity_metadata": nullable(object_value),
    "privacy_level": int_choice(2),
}
_EVENT_EDIT_FIELDS = {**_EVENT_CREATE_FIELDS, "status": int_choice(1, 2, 3, 4)}
#: The statuses each status may change to; a completed or cancelled event is final.
_NEXT_STATUS = {1: (2, 4), 2: (3,)}
_ENTITY_METADATA_SCHEMA = {"location": nullable(text)}


def _entity_metadata(ctx: RequestContext, value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    return ctx.fields(_ENTITY_METADATA_SCHEMA, body=value)


def _event_payload(ctx: RequestContext, event: Any) -> dict[str, Any]:
    payload = serializers.scheduled_event_payload(ctx.backend, event)
    if not ctx.query.get("with_user_count", False):
        payload.pop("user_count")
    return payload


def _validate_entity(body: dict[str, Any]) -> None:
    entity_type = int(body["entity_type"])
    if entity_type in _VOICE_ENTITY_TYPES and not body.get("channel_id"):
        raise errors.invalid_form_body("channel_id is required for stage/voice events")
    if entity_type == 3:  # EXTERNAL
        location = (body.get("entity_metadata") or {}).get("location")
        if not isinstance(location, str) or not location:
            raise errors.invalid_form_body("entity_metadata.location is required for external events")
        if not body.get("scheduled_end_time"):
            raise errors.invalid_form_body("scheduled_end_time is required for external events")


def _require_event_view(ctx: RequestContext, event: Any) -> None:
    if event.channel_id is not None:
        ctx.require_channel_permissions(event.channel_id)


def _require_event_create_permissions(
    ctx: RequestContext, guild_id: int, entity_type: int, channel_id: int | None
) -> None:
    if entity_type == 3:
        ctx.require_guild_permissions(guild_id, "create_events")
        return
    if channel_id is None:
        raise errors.invalid_form_body("channel_id is required for stage/voice events")
    channel = ctx.backend.get_channel(channel_id)
    if channel.guild_id != guild_id:
        raise errors.unknown_channel()
    if entity_type == 1:
        ctx.require_channel_permissions(channel_id, "create_events", *_STAGE_MOD_PERMS)
    else:
        ctx.require_channel_permissions(channel_id, "create_events", "connect")


def _require_event_mutate_permissions(
    ctx: RequestContext, guild_id: int, entity_type: int, channel_id: int | None, creator_id: int | None
) -> None:
    own = creator_id == ctx.backend.bot_user.id
    if entity_type == 3:
        if own:
            ctx.require_guild_permissions(guild_id, "create_events", "manage_events", any_of=True)
        else:
            ctx.require_guild_permissions(guild_id, "manage_events")
        return
    if channel_id is None:
        raise errors.invalid_form_body("channel_id is required for stage/voice events")
    channel = ctx.backend.get_channel(channel_id)
    if channel.guild_id != guild_id:
        raise errors.unknown_channel()
    extra = _STAGE_MOD_PERMS if entity_type == 1 else ("connect",)
    ctx.require_channel_permissions(channel_id, *extra)
    if own:
        ctx.require_channel_permissions(channel_id, "create_events", "manage_events", any_of=True)
    else:
        ctx.require_channel_permissions(channel_id, "manage_events")


@route("GET", "/guilds/{guild_id}/scheduled-events")
def list_scheduled_events(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild = backend.get_guild(ctx.int_arg("guild_id"))
    bot_id = backend.bot_user.id
    return [
        _event_payload(ctx, e)
        for e in guild.scheduled_events.values()
        if e.channel_id is None or channel_accessible(backend, e.channel_id, bot_id)
    ]


@route("POST", "/guilds/{guild_id}/scheduled-events")
def create_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    backend.get_guild(guild_id)
    # Event cover images are not stored offline.
    body = ctx.fields(
        _EVENT_CREATE_FIELDS,
        ignore={"image": nullable(text)},
        required=("name", "entity_type", "scheduled_start_time"),
    )
    if body.get("privacy_level", 2) != 2:
        raise errors.invalid_form_body("privacy_level must be GUILD_ONLY")
    if "entity_metadata" in body:
        body["entity_metadata"] = _entity_metadata(ctx, body["entity_metadata"])
    _validate_entity(body)
    _require_event_create_permissions(ctx, guild_id, body["entity_type"], body.get("channel_id"))
    events = backend.get_guild(guild_id).scheduled_events.values()
    require_room("unfinished scheduled events", sum(event.status in _NEXT_STATUS for event in events))
    event = backend.create_scheduled_event(
        guild_id,
        name=body["name"],
        entity_type=body["entity_type"],
        scheduled_start_time=body["scheduled_start_time"],
        creator_id=backend.bot_user.id,
        channel_id=body.get("channel_id"),
        description=body.get("description"),
        scheduled_end_time=body.get("scheduled_end_time"),
        entity_metadata=body.get("entity_metadata"),
    )
    ctx.audit(
        guild_id,
        AuditLogAction.SCHEDULED_EVENT_CREATE,
        target_id=event.id,
        after=backend.audit_fields(event),
    )
    return serializers.scheduled_event_payload(backend, event)


@route("GET", "/guilds/{guild_id}/scheduled-events/{event_id}")
def get_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    event = backend.get_scheduled_event(ctx.int_arg("guild_id"), ctx.int_arg("event_id"))
    _require_event_view(ctx, event)
    return _event_payload(ctx, event)


@route("PATCH", "/guilds/{guild_id}/scheduled-events/{event_id}")
def edit_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    event_id = ctx.int_arg("event_id")
    existing = backend.get_guild(guild_id).scheduled_events.get(event_id)
    if existing is None:
        ctx.require_guild_permissions(guild_id, "create_events", "manage_events", any_of=True)
        raise errors.unknown_scheduled_event()
    _require_event_mutate_permissions(
        ctx, guild_id, existing.entity_type, existing.channel_id, existing.creator_id
    )
    body = ctx.fields(_EVENT_EDIT_FIELDS)
    if existing.status not in _NEXT_STATUS:
        raise errors.BackendError(400, 180000, "Cannot update a finished event")
    if body.get("status", existing.status) not in (existing.status, *_NEXT_STATUS[existing.status]):
        raise errors.invalid_form_body("status: This event cannot change to that status")
    field_map = {
        "name": "name",
        "description": "description",
        "scheduled_start_time": "scheduled_start_time",
        "scheduled_end_time": "scheduled_end_time",
        "status": "status",
        "entity_type": "entity_type",
        "privacy_level": "privacy_level",
    }
    changes: dict[str, Any] = {attr: body[key] for key, attr in field_map.items() if key in body}
    if "channel_id" in body:
        changes["channel_id"] = body["channel_id"]
    if "entity_metadata" in body:
        changes["entity_metadata"] = _entity_metadata(ctx, body["entity_metadata"])
    new_type = changes.get("entity_type", existing.entity_type)
    new_channel = changes.get("channel_id", existing.channel_id)
    if new_type != existing.entity_type or new_channel != existing.channel_id:
        _require_event_mutate_permissions(ctx, guild_id, new_type, new_channel, existing.creator_id)
    before = backend.audit_fields(existing)
    event = backend.edit_scheduled_event(guild_id, event_id, changes)
    ctx.audit(
        guild_id,
        AuditLogAction.SCHEDULED_EVENT_UPDATE,
        target_id=event_id,
        before=before,
        after=backend.audit_fields(event),
    )
    return serializers.scheduled_event_payload(backend, event)


@route("DELETE", "/guilds/{guild_id}/scheduled-events/{event_id}")
def delete_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    event_id = ctx.int_arg("event_id")
    existing = backend.get_guild(guild_id).scheduled_events.get(event_id)
    if existing is None:
        ctx.require_guild_permissions(guild_id, "create_events", "manage_events", any_of=True)
        raise errors.unknown_scheduled_event()
    _require_event_mutate_permissions(
        ctx, guild_id, existing.entity_type, existing.channel_id, existing.creator_id
    )
    backend.delete_scheduled_event(guild_id, event_id)
    ctx.audit(
        guild_id,
        AuditLogAction.SCHEDULED_EVENT_DELETE,
        target_id=event_id,
        before=backend.audit_fields(existing),
    )


@route("GET", "/guilds/{guild_id}/scheduled-events/{event_id}/users")
def get_scheduled_event_users(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    event = backend.get_scheduled_event(guild_id, ctx.int_arg("event_id"))
    _require_event_view(ctx, event)
    guild = backend.get_guild(guild_id)
    before = ctx.query.get("before")
    after = ctx.query.get("after")
    users, _ = page(
        event.user_ids,
        ctx.query.get("limit", 100),
        key=int,
        before=before,
        after=after if before is None else None,
    )
    with_member = ctx.query.get("with_member", False)
    out = []
    for user_id in users:
        entry: dict[str, Any] = {
            "guild_scheduled_event_id": str(event.id),
            "user": serializers.user_payload(backend.users[user_id]),
        }
        if with_member and user_id in guild.members:
            entry["member"] = serializers.member_payload(backend, guild, guild.members[user_id])
        out.append(entry)
    return out
