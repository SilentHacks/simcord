"""Stage instance routes: open/fetch/edit/close a live stage."""

from __future__ import annotations

from typing import Any

from ...backend import errors, serializers
from .._inputs import integer, snowflake, text
from ..router import RequestContext, route


@route("POST", "/stage-instances")
def create_stage_instance(ctx: RequestContext) -> Any:
    backend = ctx.backend
    body = ctx.fields(
        "privacy_level",
        "guild_scheduled_event_id",
        required=("channel_id", "topic"),
        ignore=("send_start_notification",),
        validate={
            "channel_id": snowflake,
            "topic": text,
            "privacy_level": integer,
            "guild_scheduled_event_id": snowflake,
        },
    )
    channel = ctx.require_channel_permissions(body["channel_id"], "manage_channels")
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
    return serializers.stage_instance_payload(instance)


@route("GET", "/stage-instances/{channel_id}")
def get_stage_instance(ctx: RequestContext) -> Any:
    return serializers.stage_instance_payload(ctx.backend.get_stage_instance(ctx.int_arg("channel_id")))


@route("PATCH", "/stage-instances/{channel_id}")
def edit_stage_instance(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel_id = ctx.int_arg("channel_id")
    ctx.require_channel_permissions(channel_id, "manage_channels")
    body = ctx.fields("topic", "privacy_level", validate={"topic": text, "privacy_level": integer})
    changes: dict[str, Any] = {}
    if "topic" in body:
        changes["topic"] = body["topic"]
    if "privacy_level" in body:
        changes["privacy_level"] = int(body["privacy_level"])
    return serializers.stage_instance_payload(backend.edit_stage_instance(channel_id, changes))


@route("DELETE", "/stage-instances/{channel_id}")
def delete_stage_instance(ctx: RequestContext) -> Any:
    channel_id = ctx.int_arg("channel_id")
    ctx.require_channel_permissions(channel_id, "manage_channels")
    ctx.backend.delete_stage_instance(channel_id)
