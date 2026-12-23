"""Interaction lifecycle routes: callback, followups, original-response ops.

The webhook execute route is shared with standalone channel webhooks: tokens
are looked up first as interaction tokens, then as webhook tokens.
"""

from __future__ import annotations

import math
from typing import Any

from ...backend import errors
from ...backend.models import EPHEMERAL_FLAG, Channel, Interaction, Webhook
from ...components import ComponentValidationError, validate_modal, walk_components
from ...enums import CallbackType, ChannelType, InteractionType
from .._helpers import (
    bot_message,
    commit_bot_message,
    edit_bot_message,
    message_response,
    prepare_bot_message,
    vet_modal,
)
from .._inputs import array_of, integer, length, nullable, object_value, snowflake, string_map, text
from ..router import RequestContext, UnsupportedField, route
from .channels import commit_forum_post, post_name


def _choice_value(value: Any, name: str) -> str | int | float:
    if isinstance(value, str):
        return length(0, 100, text)(value, name)
    if not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value):
        return value
    raise errors.invalid_form_body(f"{name} must be a string or number")


_AUTOCOMPLETE_CHOICE_SCHEMA = {
    "name": length(1, 100, text),
    "value": _choice_value,
    "name_localizations": nullable(string_map),
}
#: Which callbacks answer each interaction type.
_CALLBACK_TYPES = {
    InteractionType.PING: {CallbackType.PONG},
    InteractionType.APPLICATION_COMMAND: {
        CallbackType.CHANNEL_MESSAGE_WITH_SOURCE,
        CallbackType.DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE,
        CallbackType.MODAL,
    },
    InteractionType.MESSAGE_COMPONENT: {
        CallbackType.CHANNEL_MESSAGE_WITH_SOURCE,
        CallbackType.DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE,
        CallbackType.DEFERRED_UPDATE_MESSAGE,
        CallbackType.UPDATE_MESSAGE,
        CallbackType.MODAL,
    },
    InteractionType.APPLICATION_COMMAND_AUTOCOMPLETE: {CallbackType.APPLICATION_COMMAND_AUTOCOMPLETE_RESULT},
    InteractionType.MODAL_SUBMIT: {
        CallbackType.CHANNEL_MESSAGE_WITH_SOURCE,
        CallbackType.DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE,
        CallbackType.DEFERRED_UPDATE_MESSAGE,
        CallbackType.UPDATE_MESSAGE,
    },
}
_UNIMPLEMENTED_CALLBACK_TYPES = {
    10: "Premium required interaction callbacks are not supported.",
    12: "Activity launch interaction callbacks are not supported.",
}


@route("POST", "/interactions/{interaction_id}/{token}/callback")
def interaction_callback(ctx: RequestContext) -> Any:
    backend = ctx.backend
    record = backend.interactions.get(ctx.int_arg("interaction_id"))
    if record is None or record.token != ctx.args["token"]:
        raise errors.unknown_interaction()
    now = backend.now_iso()
    if (record.expires_at is not None and now >= record.expires_at) or (
        not record.responded
        and record.initial_response_deadline is not None
        and now >= record.initial_response_deadline
    ):
        raise errors.unknown_interaction()
    if record.responded:
        raise errors.already_acknowledged()
    body = ctx.fields({"type": integer, "data": object_value}, required=("type",))
    callback_type = body["type"]
    data = body.get("data", {})
    message = None
    if callback_type in _UNIMPLEMENTED_CALLBACK_TYPES:
        raise UnsupportedField(
            ctx.method,
            ctx.path,
            ["type"],
            note=_UNIMPLEMENTED_CALLBACK_TYPES[callback_type],
        )
    if callback_type not in _CALLBACK_TYPES[InteractionType(record.type)]:
        raise errors.invalid_form_body(
            f"callback type {callback_type} cannot answer interaction type {int(record.type)}"
        )

    # The marker methods set `responded`, so they must run only after the
    # callback is handled successfully: a callback that 400s (e.g. an oversized
    # embed) does not consume the interaction on real Discord — a retry must not
    # see 40060.
    if callback_type == CallbackType.CHANNEL_MESSAGE_WITH_SOURCE:
        message = bot_message(ctx, record.channel_id, interaction=record, body=data)
        record.respond_with_message(message.id, ephemeral=message.is_ephemeral)
    elif callback_type == CallbackType.DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE:
        deferred = ctx.fields({"flags": integer}, body=data)
        flags = deferred.get("flags", 0)
        if flags & ~EPHEMERAL_FLAG:
            raise UnsupportedField(
                ctx.method,
                ctx.path,
                ["flags"],
                note="Only the ephemeral flag is supported on deferred responses.",
            )
        ephemeral = bool(flags & EPHEMERAL_FLAG)
        message = bot_message(
            ctx,
            record.channel_id,
            interaction=record,
            body={"flags": (EPHEMERAL_FLAG if ephemeral else 0) | (1 << 7)},
            pending=True,
        )
        record.defer(message.id, ephemeral=ephemeral)
    elif callback_type == CallbackType.DEFERRED_UPDATE_MESSAGE:
        ctx.fields(body=data)
        record.defer_update()
    elif callback_type == CallbackType.UPDATE_MESSAGE:
        if record.source_message_id is None:
            raise errors.invalid_form_body("UPDATE_MESSAGE requires a source message")
        existing = backend.get_message(record.channel_id, record.source_message_id)
        message = edit_bot_message(ctx, existing, body=data)
        record.update_source(record.source_message_id)
    elif callback_type == CallbackType.MODAL:
        vet_modal(ctx, data)
        try:
            modal = validate_modal(data)
        except (ComponentValidationError, TypeError, ValueError) as exc:
            detail = exc if isinstance(exc, ComponentValidationError) else ComponentValidationError(str(exc))
            raise errors.invalid_form_body(str(detail)) from exc
        record.show_modal(modal)
    elif callback_type == CallbackType.APPLICATION_COMMAND_AUTOCOMPLETE_RESULT:
        choices = ctx.fields({"choices": length(0, 25, array_of(object_value))}, body=data)
        vetted = [
            ctx.fields(_AUTOCOMPLETE_CHOICE_SCHEMA, required=("name", "value"), body=choice)
            for choice in choices.get("choices", [])
        ]
        record.complete_autocomplete(vetted)
    else:
        ctx.fields(body=data)
        record.pong()
    if not ctx.query.get("with_response", False):
        return None

    response: dict[str, Any] = {
        "interaction": {
            "id": str(record.id),
            "type": record.type,
            "activity_instance_id": None,
            "response_message_id": str(record.message_id) if record.message_id else None,
            "response_message_loading": record.loading,
            "response_message_ephemeral": record.ephemeral,
        }
    }
    if message is not None and callback_type in (
        CallbackType.CHANNEL_MESSAGE_WITH_SOURCE,
        CallbackType.UPDATE_MESSAGE,
    ):
        response["resource"] = {
            "type": callback_type,
            "message": message_response(ctx, message, exempt_root=True),
        }
    return response


def _webhook_channel(ctx: RequestContext, channel_id: int) -> Channel:
    """The webhook's channel, or the ``thread_id`` named inside it."""
    channel = ctx.backend.get_channel(channel_id)
    thread_id = ctx.query.get("thread_id")
    if thread_id is None or thread_id == channel.id:
        return channel
    thread = ctx.backend.channels.get(thread_id)
    if thread is None or not thread.is_thread or thread.parent_id != channel.id:
        raise errors.unknown_channel()
    return thread


def _new_post(
    ctx: RequestContext, webhook: Webhook, channel: Channel, body: dict[str, Any]
) -> dict[str, Any] | None:
    """Take the forum post options out of ``body``; None when this sends to ``channel`` itself."""
    in_forum = ctx.backend.get_channel(webhook.channel_id).type == ChannelType.FORUM
    if body.get("thread_name") is None:
        if channel.type == ChannelType.FORUM:
            raise errors.BackendError(
                400, 220001, "Webhooks posted to forum channels must have a thread_name or thread_id"
            )
        body.pop("thread_name", None)
        return None
    if not in_forum:
        raise errors.BackendError(400, 220003, "Webhooks can only create threads in forum channels")
    if channel.type != ChannelType.FORUM:
        raise errors.BackendError(
            400, 220002, "Webhooks posted to forum channels cannot have both a thread_name and thread_id"
        )
    return {
        "name": post_name(body.pop("thread_name")),
        "applied_tags": array_of(snowflake)(body.pop("applied_tags", None) or [], "applied_tags"),
    }


def _is_interactive_component(component: dict[str, Any]) -> bool:
    ctype = component.get("type")
    if ctype == 2:
        # Link (5) and Premium SKU (6) buttons are non-interactive.
        return component.get("style") not in {5, 6}
    return ctype in {3, 5, 6, 7, 8}


def _incoming_webhook_body(ctx: RequestContext, webhook: Webhook) -> tuple[dict[str, Any], bool]:
    body = {} if ctx.json is None else dict(object_value(ctx.json, "body"))
    # Only the bot under test can own a webhook. Recorded: its sends keep every
    # component whether or not with_components is passed.
    if webhook.application_id is not None:
        return body, True
    with_components = ctx.query.get("with_components", False)
    if not with_components:
        body.pop("components", None)
    elif body.get("components") is not None:
        components = array_of(object_value)(body["components"], "components")
        if any(_is_interactive_component(component) for component in walk_components(components)):
            raise errors.invalid_form_body(
                "Webhooks that are not owned by an application cannot use interactive message components"
            )
    return body, with_components


@route("POST", "/webhooks/{webhook_id}/{token}")
def execute_webhook(ctx: RequestContext) -> Any:
    backend = ctx.backend
    token = ctx.args["token"]
    if token in backend.interaction_tokens:
        record = backend.interaction_by_token(token)
        if ctx.int_arg("webhook_id") != backend.application_id:
            raise errors.unknown_webhook()
        _require_interaction_channel(ctx, record)
        if record.loading:
            # This endpoint is an edit until the thinking original is completed.
            # The original's immutable ephemeral flag wins in either direction.
            if record.message_id is None:
                raise errors.unknown_message()
            message = backend.get_message(record.channel_id, record.message_id)
            message = edit_bot_message(ctx, message, followup=True)
            return message_response(ctx, message, exempt_root=True)
        message = bot_message(ctx, record.channel_id, interaction=record, webhook_execute=True)
        if message.id not in record.followup_ids:
            record.followup_ids.append(message.id)
        return message_response(ctx, message, exempt_root=True)
    webhook = _incoming_webhook(ctx)
    body, _ = _incoming_webhook_body(ctx, webhook)
    channel = _webhook_channel(ctx, webhook.channel_id)
    post = _new_post(ctx, webhook, channel, body)
    prepared = prepare_bot_message(
        ctx,
        channel.id,
        author_id=webhook.webhook_user_id,
        webhook_id=webhook.id,
        body=body,
        webhook_execute=True,
    )
    if post is None:
        message = commit_bot_message(ctx, channel.id, prepared)
    else:
        message = commit_forum_post(
            ctx,
            channel.id,
            post["name"],
            prepared,
            applied_tags=post["applied_tags"],
        )
    # Discord waits for an upload whether or not the caller asked to.
    wait = ctx.query.get("wait", False) or bool(ctx.files)
    return message_response(ctx, message, exempt_root=True) if wait else None


def _record(ctx: RequestContext) -> Interaction:
    backend = ctx.backend
    record = backend.interaction_by_token(ctx.args["token"])
    if ctx.int_arg("webhook_id") != backend.application_id:
        raise errors.unknown_webhook()
    return record


def _require_interaction_channel(ctx: RequestContext, record: Interaction) -> None:
    """An interaction's messages stay in its own channel, whichever ``thread_id`` is named."""
    if ctx.query.get("thread_id", record.channel_id) != record.channel_id:
        raise errors.unknown_channel()


def _interaction_message(ctx: RequestContext) -> Any:
    record = _record(ctx)
    _require_interaction_channel(ctx, record)
    message_id = ctx.int_arg("message_id")
    if message_id != record.message_id and message_id not in record.followup_ids:
        raise errors.unknown_message()
    return ctx.backend.get_message(record.channel_id, message_id)


def _incoming_webhook(ctx: RequestContext) -> Webhook:
    backend = ctx.backend
    webhook_id = backend.webhook_tokens.get(ctx.args["token"])
    if webhook_id is None or webhook_id != ctx.int_arg("webhook_id"):
        raise errors.unknown_webhook()
    return backend.webhooks[webhook_id]


def _incoming_message(ctx: RequestContext, webhook: Webhook, *, mutate: bool = False) -> Any:
    channel = _webhook_channel(ctx, webhook.channel_id)
    message = ctx.backend.get_message(channel.id, ctx.int_arg("message_id"))
    if message.webhook_id != webhook.id:
        raise errors.unknown_message()
    if mutate:
        ctx.backend.require_thread_mutable(channel.id, webhook.webhook_user_id)
    return message


@route("GET", "/webhooks/{webhook_id}/{token}/messages/@original")
def get_original_response(ctx: RequestContext) -> Any:
    record = _record(ctx)
    if record.message_id is None:
        raise errors.unknown_message()
    return message_response(
        ctx, ctx.backend.get_message(record.channel_id, record.message_id), exempt_root=True
    )


@route("PATCH", "/webhooks/{webhook_id}/{token}/messages/@original")
def edit_original_response(ctx: RequestContext) -> Any:
    record = _record(ctx)
    backend = ctx.backend
    # A deleted original retains its identity; it must never be recreated.
    if record.message_id is None:
        raise errors.unknown_message()
    message = edit_bot_message(ctx, backend.get_message(record.channel_id, record.message_id))
    return message_response(ctx, message, exempt_root=True)


@route("DELETE", "/webhooks/{webhook_id}/{token}/messages/@original")
def delete_original_response(ctx: RequestContext) -> Any:
    record = _record(ctx)
    if record.message_id is None:
        raise errors.unknown_message()
    ctx.backend.delete_message(record.channel_id, record.message_id)


@route("GET", "/webhooks/{webhook_id}/{token}/messages/{message_id}")
def get_followup(ctx: RequestContext) -> Any:
    if ctx.args["token"] in ctx.backend.interaction_tokens:
        return message_response(ctx, _interaction_message(ctx), exempt_root=True)
    return message_response(ctx, _incoming_message(ctx, _incoming_webhook(ctx)), exempt_root=True)


@route("PATCH", "/webhooks/{webhook_id}/{token}/messages/{message_id}")
def edit_followup(ctx: RequestContext) -> Any:
    if ctx.args["token"] in ctx.backend.interaction_tokens:
        message = _interaction_message(ctx)
        message = edit_bot_message(ctx, message)
        return message_response(ctx, message, exempt_root=True)
    webhook = _incoming_webhook(ctx)
    message = _incoming_message(ctx, webhook, mutate=True)
    body, with_components = _incoming_webhook_body(ctx, webhook)
    message = edit_bot_message(ctx, message, body=body)
    response = message_response(ctx, message, exempt_root=True)
    if not with_components:
        response.pop("components", None)
    return response


@route("DELETE", "/webhooks/{webhook_id}/{token}/messages/{message_id}")
def delete_followup(ctx: RequestContext) -> Any:
    if ctx.args["token"] in ctx.backend.interaction_tokens:
        message = _interaction_message(ctx)
        ctx.backend.delete_message(message.channel_id, message.id)
        return
    message = _incoming_message(ctx, _incoming_webhook(ctx), mutate=True)
    ctx.backend.delete_message(message.channel_id, message.id)
