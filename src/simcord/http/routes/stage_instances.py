"""Stage instance routes: open/fetch/edit/close a live stage."""

from __future__ import annotations

from typing import Any

from ...backend import errors, serializers
from ...enums import AuditLogAction
from .._inputs import boolean, int_choice, length, nullable, snowflake, text
from ..router import RequestContext, route

_TOPIC = length(1, 120, text)
_STAGE_PRIVACY = int_choice(1, 2)
_STAGE_MOD_PERMS = ("manage_channels", "mute_members", "move_members")


@route("POST", "/stage-instances")
def create_stage_instance(ctx: RequestContext) -> Any:
    backend = ctx.backend
    body = ctx.fields(
        {
            "channel_id": snowflake,
            "topic": _TOPIC,
            "privacy_level": _STAGE_PRIVACY,
            "guild_scheduled_event_id": nullable(snowflake),
        },
        required=("channel_id", "topic"),
        ignore={"send_start_notification": boolean},
    )
    channel = ctx.require_channel_permissions(body["channel_id"], *_STAGE_MOD_PERMS)
    event_id = body.get("guild_scheduled_event_id")
    if event_id is not None and channel.guild_id is not None:
        event = backend.get_scheduled_event(channel.guild_id, event_id)
        if event.channel_id != channel.id:
            raise errors.invalid_form_body("The scheduled event must use this stage channel")
    instance = backend.create_stage_instance(
        channel.id,
        body["topic"],
        privacy_level=body.get("privacy_level", 2),
        scheduled_event_id=event_id,
    )
    ctx.audit(
        instance.guild_id,
        AuditLogAction.STAGE_INSTANCE_CREATE,
        target_id=instance.id,
        after=backend.audit_fields(instance),
        options={"channel_id": str(channel.id)},
    )
    return serializers.stage_instance_payload(instance)


@route("GET", "/stage-instances/{channel_id}")
def get_stage_instance(ctx: RequestContext) -> Any:
    channel_id = ctx.int_arg("channel_id")
    ctx.require_channel_permissions(channel_id)
    return serializers.stage_instance_payload(ctx.backend.get_stage_instance(channel_id))


@route("PATCH", "/stage-instances/{channel_id}")
def edit_stage_instance(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel_id = ctx.int_arg("channel_id")
    ctx.require_channel_permissions(channel_id, *_STAGE_MOD_PERMS)
    body = ctx.fields({"topic": _TOPIC, "privacy_level": _STAGE_PRIVACY})
    changes: dict[str, Any] = {}
    if "topic" in body:
        changes["topic"] = body["topic"]
    if "privacy_level" in body:
        changes["privacy_level"] = int(body["privacy_level"])
    before = backend.audit_fields(backend.get_stage_instance(channel_id))
    instance = backend.edit_stage_instance(channel_id, changes)
    ctx.audit(
        instance.guild_id,
        AuditLogAction.STAGE_INSTANCE_UPDATE,
        target_id=instance.id,
        before=before,
        after=backend.audit_fields(instance),
        options={"channel_id": str(channel_id)},
    )
    return serializers.stage_instance_payload(instance)


@route("DELETE", "/stage-instances/{channel_id}")
def delete_stage_instance(ctx: RequestContext) -> Any:
    channel_id = ctx.int_arg("channel_id")
    ctx.require_channel_permissions(channel_id, *_STAGE_MOD_PERMS)
    instance = ctx.backend.get_stage_instance(channel_id)
    ctx.backend.delete_stage_instance(channel_id)
    ctx.audit(
        instance.guild_id,
        AuditLogAction.STAGE_INSTANCE_DELETE,
        target_id=instance.id,
        before=ctx.backend.audit_fields(instance),
        options={"channel_id": str(channel_id)},
    )
