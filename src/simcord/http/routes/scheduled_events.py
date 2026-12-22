"""Guild scheduled-event routes: CRUD plus the subscriber list."""

from __future__ import annotations

from typing import Any

from ...backend import errors, serializers
from ...enums import AuditLogAction
from .._inputs import int_choice, nullable, object_value, snowflake, text, timestamp
from ..router import RequestContext, route

_VOICE_ENTITY_TYPES = (1, 2)  # STAGE_INSTANCE, VOICE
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


@route("GET", "/guilds/{guild_id}/scheduled-events")
def list_scheduled_events(ctx: RequestContext) -> Any:
    guild = ctx.backend.get_guild(ctx.int_arg("guild_id"))
    return [_event_payload(ctx, e) for e in guild.scheduled_events.values()]


@route("POST", "/guilds/{guild_id}/scheduled-events")
def create_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_events")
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
    backend.record_audit_log(
        guild_id, AuditLogAction.SCHEDULED_EVENT_CREATE, target_id=event.id, reason=ctx.reason
    )
    return serializers.scheduled_event_payload(backend, event)


@route("GET", "/guilds/{guild_id}/scheduled-events/{event_id}")
def get_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    event = backend.get_scheduled_event(ctx.int_arg("guild_id"), ctx.int_arg("event_id"))
    return _event_payload(ctx, event)


@route("PATCH", "/guilds/{guild_id}/scheduled-events/{event_id}")
def edit_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    event_id = ctx.int_arg("event_id")
    ctx.require_guild_permissions(guild_id, "manage_events")
    backend.get_scheduled_event(guild_id, event_id)
    body = ctx.fields(_EVENT_EDIT_FIELDS)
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
    event = backend.edit_scheduled_event(guild_id, event_id, changes)
    backend.record_audit_log(
        guild_id, AuditLogAction.SCHEDULED_EVENT_UPDATE, target_id=event_id, reason=ctx.reason
    )
    return serializers.scheduled_event_payload(backend, event)


@route("DELETE", "/guilds/{guild_id}/scheduled-events/{event_id}")
def delete_scheduled_event(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    event_id = ctx.int_arg("event_id")
    ctx.require_guild_permissions(guild_id, "manage_events")
    backend.delete_scheduled_event(guild_id, event_id)
    backend.record_audit_log(
        guild_id, AuditLogAction.SCHEDULED_EVENT_DELETE, target_id=event_id, reason=ctx.reason
    )


@route("GET", "/guilds/{guild_id}/scheduled-events/{event_id}/users")
def get_scheduled_event_users(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    event = backend.get_scheduled_event(guild_id, ctx.int_arg("event_id"))
    guild = backend.get_guild(guild_id)
    before = ctx.query.get("before")
    after = ctx.query.get("after", 0)
    limit = ctx.query.get("limit", 100)
    users = sorted(
        uid
        for uid in event.user_ids
        if uid in backend.users and (uid < before if before is not None else uid > after)
    )
    page = users[-limit:] if before is not None else users[:limit]
    with_member = ctx.query.get("with_member", False)
    out = []
    for user_id in page:
        entry: dict[str, Any] = {
            "guild_scheduled_event_id": str(event.id),
            "user": serializers.user_payload(backend.users[user_id]),
        }
        if with_member and user_id in guild.members:
            entry["member"] = serializers.member_payload(backend, guild, guild.members[user_id])
        out.append(entry)
    return out
