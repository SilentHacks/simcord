"""Shared helpers for route handlers."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from functools import partial
from typing import Any

from .. import intents
from .._payload import detach
from ..backend import errors, serializers
from ..backend.cdn import sticker_url
from ..backend.models import (
    AllowedMentions,
    Channel,
    Interaction,
    Message,
    MessageSticker,
    Poll,
    PollAnswer,
)
from ..components import (
    ComponentValidationError,
    check_attachment_references,
    resolve_attachment_references,
)
from ..enums import AppCommandType, ChannelType, MessageType
from ._access import require_text_access
from ._inputs import (
    array_of,
    boolean,
    integer,
    nonce_value,
    nullable,
    number,
    object_value,
    snowflake,
    strict_bool,
)
from ._inputs import text as text_value
from ._limits import require_room
from .router import RequestContext, UnsupportedField

_CUSTOM_EMOJI = re.compile(r"<a?:([A-Za-z0-9_]+):(\d+)>")


_EMOJI_KEYS = frozenset({"id", "name", "animated"})
_EMOJI_SCHEMA = {"id": nullable(snowflake), "name": nullable(text_value), "animated": boolean}
_POLL_SCHEMA = {
    "question": object_value,
    "answers": array_of(object_value),
    "duration": number,
    "allow_multiselect": boolean,
    "layout_type": integer,
}
_POLL_MEDIA_SCHEMA = {"text": nullable(text_value), "emoji": nullable(object_value)}
_POLL_ANSWER_SCHEMA = {"poll_media": object_value, "answer_id": integer}

_EMBED_KEYS = frozenset(
    {
        "title",
        "type",
        "description",
        "url",
        "timestamp",
        "color",
        "footer",
        "image",
        "thumbnail",
        "video",
        "provider",
        "author",
        "fields",
        "flags",
    }
)
_EMBED_FOOTER_KEYS = frozenset({"text", "icon_url", "proxy_icon_url"})
_EMBED_AUTHOR_KEYS = frozenset({"name", "url", "icon_url", "proxy_icon_url"})
_EMBED_PROVIDER_KEYS = frozenset({"name", "url"})
_EMBED_FIELD_KEYS = frozenset({"name", "value", "inline"})
_EMBED_MEDIA_KEYS = frozenset(
    {"url", "proxy_url", "height", "width", "flags", "content_type", "placeholder", "placeholder_version"}
)

_MEDIA_KEYS = frozenset(
    {
        "url",
        "proxy_url",
        "height",
        "width",
        "content_type",
        "placeholder",
        "placeholder_version",
        "loading_state",
        "attachment_id",
        "flags",
    }
)
_OPTION_KEYS = frozenset({"label", "value", "description", "emoji", "default"})
_DEFAULT_VALUE_KEYS = frozenset({"id", "type"})
_GALLERY_ITEM_KEYS = frozenset({"media", "description", "spoiler"})
_MODAL_KEYS = frozenset({"custom_id", "title", "components"})
_ATTACHMENT_KEYS = frozenset(
    {
        "id",
        "filename",
        "description",
        "content_type",
        "size",
        "url",
        "proxy_url",
        "height",
        "width",
        "ephemeral",
        "duration_secs",
        "waveform",
        "flags",
        "spoiler",
        "title",
    }
)
_SELECT_KEYS = frozenset(
    {
        "type",
        "id",
        "custom_id",
        "placeholder",
        "default_values",
        "min_values",
        "max_values",
        "disabled",
        "required",
    }
)
_COMPONENT_KEYS: dict[int, frozenset[str]] = {
    1: frozenset({"type", "id", "components"}),
    2: frozenset({"type", "id", "style", "label", "emoji", "custom_id", "sku_id", "url", "disabled"}),
    3: frozenset(
        {
            "type",
            "id",
            "custom_id",
            "options",
            "placeholder",
            "min_values",
            "max_values",
            "disabled",
            "required",
        }
    ),
    4: frozenset(
        {
            "type",
            "id",
            "custom_id",
            "style",
            "label",
            "min_length",
            "max_length",
            "required",
            "value",
            "default",
            "placeholder",
        }
    ),
    5: _SELECT_KEYS,
    6: _SELECT_KEYS,
    7: _SELECT_KEYS,
    8: _SELECT_KEYS | {"channel_types"},
    9: frozenset({"type", "id", "components", "accessory"}),
    10: frozenset({"type", "id", "content"}),
    11: frozenset({"type", "id", "media", "description", "spoiler"}),
    12: frozenset({"type", "id", "items"}),
    13: frozenset({"type", "id", "file", "spoiler", "name", "size"}),
    14: frozenset({"type", "id", "divider", "spacing"}),
    17: frozenset({"type", "id", "components", "accent_color", "spoiler"}),
    18: frozenset({"type", "id", "label", "description", "component"}),
    19: frozenset({"type", "id", "custom_id", "min_values", "max_values", "required"}),
    21: frozenset({"type", "id", "custom_id", "options", "required"}),
    22: frozenset({"type", "id", "custom_id", "options", "min_values", "max_values", "required"}),
    23: frozenset({"type", "id", "custom_id", "default"}),
}


def _check_keys(ctx: RequestContext, obj: Mapping[str, Any], allowed: Collection[str]) -> None:
    unsupported = sorted(key for key in obj if key not in allowed)
    if unsupported:
        raise UnsupportedField(ctx.method, ctx.path, unsupported)


def _vet_embeds(ctx: RequestContext, embeds: list[dict[str, Any]]) -> None:
    for index, embed in enumerate(embeds):
        _check_keys(ctx, embed, _EMBED_KEYS)
        for key, allowed in (
            ("footer", _EMBED_FOOTER_KEYS),
            ("author", _EMBED_AUTHOR_KEYS),
            ("provider", _EMBED_PROVIDER_KEYS),
            ("image", _EMBED_MEDIA_KEYS),
            ("thumbnail", _EMBED_MEDIA_KEYS),
            ("video", _EMBED_MEDIA_KEYS),
        ):
            sub = embed.get(key)
            if sub is not None:
                _check_keys(ctx, object_value(sub, f"embeds.{index}.{key}"), allowed)
        fields = embed.get("fields")
        if fields is not None:
            for field in array_of(object_value)(fields, f"embeds.{index}.fields"):
                _check_keys(ctx, field, _EMBED_FIELD_KEYS)


def _vet_component(ctx: RequestContext, component: Any) -> None:
    if not isinstance(component, Mapping):
        return
    kind = component.get("type")
    if isinstance(kind, int) and not isinstance(kind, bool) and kind in _COMPONENT_KEYS:
        _check_keys(ctx, component, _COMPONENT_KEYS[kind])
    emoji = component.get("emoji")
    if isinstance(emoji, Mapping):
        _check_keys(ctx, emoji, _EMOJI_KEYS)
    for key in ("media", "file"):
        media = component.get(key)
        if isinstance(media, Mapping):
            _check_keys(ctx, media, _MEDIA_KEYS)
    options = component.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, Mapping):
                _check_keys(ctx, option, _OPTION_KEYS)
                if isinstance(option.get("emoji"), Mapping):
                    _check_keys(ctx, option["emoji"], _EMOJI_KEYS)
    default_values = component.get("default_values")
    if isinstance(default_values, list):
        for item in default_values:
            if isinstance(item, Mapping):
                _check_keys(ctx, item, _DEFAULT_VALUE_KEYS)
    items = component.get("items")
    if isinstance(items, list):
        for item in items:
            if isinstance(item, Mapping):
                _check_keys(ctx, item, _GALLERY_ITEM_KEYS)
                if isinstance(item.get("media"), Mapping):
                    _check_keys(ctx, item["media"], _MEDIA_KEYS)
    children = component.get("components")
    if isinstance(children, list):
        for child in children:
            _vet_component(ctx, child)
    for key in ("accessory", "component"):
        child = component.get(key)
        if isinstance(child, Mapping):
            _vet_component(ctx, child)


def vet_components(ctx: RequestContext, components: list[dict[str, Any]]) -> None:
    for component in components:
        _vet_component(ctx, component)


def vet_modal(ctx: RequestContext, modal: Mapping[str, Any]) -> None:
    _check_keys(ctx, modal, _MODAL_KEYS)
    children = modal.get("components")
    if isinstance(children, list):
        vet_components(ctx, children)


def poll_from_wire(ctx: RequestContext, wire: dict[str, Any]) -> Poll:
    """Build a :class:`Poll` from the create payload discord.py sends."""
    poll = ctx.fields(_POLL_SCHEMA, body=wire)
    question_media = ctx.fields(_POLL_MEDIA_SCHEMA, body=poll.get("question", {}))
    if question_media.get("emoji") is not None:
        ctx.fields(_EMOJI_SCHEMA, body=question_media["emoji"])
    question = text_value(question_media.get("text", ""), "poll.question.text")
    if not 1 <= len(question) <= 300:
        raise errors.invalid_form_body(
            errors={
                "poll": {
                    "question": {
                        "text": {
                            "_errors": [
                                {
                                    "code": "BASE_TYPE_BAD_LENGTH",
                                    "message": "Must be between 1 and 300 in length.",
                                }
                            ]
                        }
                    }
                }
            }
        )
    duration_hours = poll.get("duration", 24)
    if not 1 <= duration_hours <= 768:
        maximum = duration_hours > 768
        raise errors.invalid_form_body(
            errors={
                "poll": {
                    "duration": {
                        "_errors": [
                            {
                                "code": "NUMBER_TYPE_MAX" if maximum else "NUMBER_TYPE_MIN",
                                "message": (
                                    "int32 value should be less than or equal to 768."
                                    if maximum
                                    else "int32 value should be greater than or equal to 1."
                                ),
                            }
                        ]
                    }
                }
            }
        )
    answers = []
    for index, raw_answer in enumerate(poll.get("answers", []), start=1):
        answer = ctx.fields(_POLL_ANSWER_SCHEMA, body=raw_answer)
        media = ctx.fields(_POLL_MEDIA_SCHEMA, body=answer.get("poll_media", {}))
        text = media.get("text")
        if isinstance(text, str) and len(text) > 55:
            raise errors.invalid_form_body(
                errors={
                    "proto_data": {
                        "poll": {
                            "answers": {
                                str(index - 1): {
                                    "_errors": [
                                        {
                                            "code": "POLL_ANSWER_TEXT_INVALID_LENGTH",
                                            "message": "Poll answer text cannot exceed 55 characters",
                                        }
                                    ]
                                }
                            }
                        }
                    }
                }
            )
        emoji_raw = media.get("emoji")
        emoji_str = None
        if emoji_raw is not None:
            emoji = ctx.fields(_EMOJI_SCHEMA, body=emoji_raw)
            emoji_str = f"{emoji.get('name')}:{emoji['id']}" if emoji.get("id") else emoji.get("name")
        answers.append(PollAnswer(answer_id=index, text=text, emoji=emoji_str))
    return Poll(
        question=question,
        answers=answers,
        expiry=ctx.backend.iso_after(duration_hours * 3600),
        allow_multiselect=bool(poll.get("allow_multiselect")),
        layout_type=poll.get("layout_type", 1),
    )


def _object_list(value: Any, name: str) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        raise errors.invalid_form_body(f"{name} must be an array")
    for index, item in enumerate(value):
        object_value(item, f"{name}.{index}")
    return value if isinstance(value, list) else list(value)


def _attachments_list(value: Any, name: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise errors.invalid_form_body("attachments must be an array")
    for item in value:
        if not isinstance(item, dict):
            raise errors.invalid_form_body("attachments entries must be objects")
    return value


# Message bodies have one strict source of truth: all modelled fields are
# validated and persisted; upload attachment metadata is rebuilt from files.
_STICKER_ID = partial(integer, minimum=1, maximum=(1 << 64) - 1)
_MESSAGE_SCHEMA = {
    "content": nullable(text_value),
    "embed": nullable(object_value),
    "embeds": nullable(_object_list),
    "components": nullable(_object_list),
    "flags": nullable(integer),
    "message_reference": nullable(object_value),
    "poll": nullable(object_value),
    "sticker_ids": array_of(_STICKER_ID),
    "tts": strict_bool,
    "allowed_mentions": nullable(object_value),
    "nonce": nullable(nonce_value),
    "enforce_nonce": boolean,
}
_MESSAGE_IGNORED = {
    "attachments": nullable(_attachments_list),
}
_EDIT_MESSAGE_SCHEMA = {
    "content": nullable(text_value),
    "embeds": nullable(_object_list),
    "components": nullable(_object_list),
    "attachments": nullable(_attachments_list),
    "flags": nullable(integer),
    "allowed_mentions": nullable(object_value),
    "poll": nullable(object_value),
}
_IDENTITY_SCHEMA = {"username": nullable(text_value), "avatar_url": nullable(text_value)}

# ``Webhook.send`` adds fields that a plain channel send never carries, so the
# webhook-execute route classifies them explicitly rather than letting them fall
# through to the bare "unmodelled key" path. ``thread_name`` and ``applied_tags``
# reach here only when the message does not start a forum post.
_WEBHOOK_REJECTED = {
    "applied_tags": "Tags apply only to a webhook message that starts a forum post.",
}


def _allowed_mentions(value: Any) -> AllowedMentions:
    if value is None:
        return AllowedMentions()
    if not isinstance(value, dict) or value.keys() - {"parse", "users", "roles", "replied_user"}:
        raise errors.invalid_form_body(
            "allowed_mentions must contain only parse, users, roles, and replied_user"
        )
    parse = value.get("parse", [])
    if not isinstance(parse, list) or any(
        not isinstance(item, str) or item not in {"everyone", "users", "roles"} for item in parse
    ):
        raise errors.invalid_form_body("allowed_mentions.parse must contain mention types")
    if len(set(parse)) != len(parse):
        raise errors.invalid_form_body("allowed_mentions.parse entries must be unique")

    def ids(name: str) -> frozenset[int]:
        raw_ids = value.get(name, [])
        if not isinstance(raw_ids, list):
            raise errors.invalid_form_body(f"allowed_mentions.{name} must be an array")
        parsed: list[int] = []
        for raw_id in raw_ids:
            if isinstance(raw_id, bool):
                raise errors.invalid_form_body(f"allowed_mentions.{name} entries must be snowflakes")
            if isinstance(raw_id, int) and raw_id > 0:
                parsed.append(raw_id)
            elif isinstance(raw_id, str) and raw_id.isascii() and raw_id.isdecimal():
                parsed_id = int(raw_id)
                if parsed_id > 0:
                    parsed.append(parsed_id)
                else:
                    raise errors.invalid_form_body(f"allowed_mentions.{name} entries must be snowflakes")
            else:
                raise errors.invalid_form_body(f"allowed_mentions.{name} entries must be snowflakes")
        if len(set(parsed)) != len(parsed):
            raise errors.invalid_form_body(f"allowed_mentions.{name} entries must be unique")
        return frozenset(parsed)

    for name in ("users", "roles"):
        if name in parse and name in value:
            raise errors.invalid_form_body(
                errors={
                    "allowed_mentions": {
                        "_errors": [
                            {
                                "code": "MESSAGE_ALLOWED_MENTIONS_PARSE_EXCLUSIVE",
                                "message": f'parse:["{name}"] and {name}: [ids...] are mutually exclusive.',
                            }
                        ]
                    }
                }
            )
    replied_user = value.get("replied_user", False)
    if not isinstance(replied_user, bool):
        raise errors.invalid_form_body("allowed_mentions.replied_user must be a boolean")
    return AllowedMentions(
        everyone="everyone" in parse,
        users=None if "users" in parse else ids("users"),
        roles=None if "roles" in parse else ids("roles"),
        replied_user=replied_user,
    )


def _message_stickers(
    ctx: RequestContext, channel_id: int, raw_ids: Any, *, ordinary_send: bool = False
) -> list[MessageSticker]:
    if not isinstance(raw_ids, list):
        raise errors.invalid_form_body("sticker_ids must be an array")
    if len(raw_ids) > 3:
        raise errors.invalid_form_body("sticker_ids: Must be 3 or fewer in length")
    if len(set(str(item) for item in raw_ids)) != len(raw_ids):
        raise errors.invalid_form_body("sticker_ids entries must be unique")
    channel = ctx.backend.get_channel(channel_id)
    items: list[MessageSticker] = []
    for raw_id in raw_ids:
        if isinstance(raw_id, bool):
            raise errors.invalid_form_body("sticker_ids entries must be snowflakes")
        if isinstance(raw_id, int) and raw_id > 0:
            sticker_id = raw_id
        elif isinstance(raw_id, str) and raw_id.isascii() and raw_id.isdecimal():
            sticker_id = int(raw_id)
            if sticker_id <= 0:
                raise errors.invalid_form_body("sticker_ids entries must be snowflakes")
        else:
            raise errors.invalid_form_body("sticker_ids entries must be snowflakes")
        sticker = ctx.backend.find_sticker(sticker_id)
        if sticker is None:
            if ordinary_send:
                raise errors.BackendError(400, 50081, "Invalid sticker sent")
            raise errors.unknown_sticker()
        if not sticker.available:
            raise errors.invalid_form_body(f"sticker {sticker_id} is unavailable")
        if sticker.guild_id != channel.guild_id:
            if channel.guild_id is None:
                raise errors.missing_permissions()
            ctx.backend.require_permissions(
                channel.guild_id,
                ctx.backend.bot_user.id,
                channel_id,
                "use_external_stickers",
            )
        items.append(
            MessageSticker(
                sticker.id,
                sticker.name,
                sticker.format_type,
                sticker.guild_id,
                sticker.url or sticker_url(sticker.id, sticker.format_type),
            )
        )
    return items


def _repeated_message(
    ctx: RequestContext, body: Mapping[str, Any], channel: Channel, author_id: int, *, same_channel: bool
) -> Message | None:
    """The message an earlier send already created, if this one repeats its enforced nonce."""
    nonce, enforced = body.get("nonce"), body.get("enforce_nonce", False)
    if nonce is None or not enforced:
        return None
    sent = ctx.backend.message_with_nonce(author_id, nonce)
    if sent is None or (same_channel and sent.channel_id != channel.id):
        return None
    if channel.type == ChannelType.FORUM:
        # Only an earlier post can answer a request for a post.
        post = ctx.backend.get_channel(sent.channel_id)
        return sent if post.parent_id == channel.id and post.id == sent.id else None
    return sent


def bot_message(
    ctx: RequestContext,
    channel_id: int,
    *,
    author_id: int | None = None,
    interaction: Interaction | None = None,
    webhook_id: int | None = None,
    body: dict[str, Any] | None = None,
    webhook_execute: bool = False,
    pending: bool = False,
) -> Message:
    """Prepare a complete message before storing uploads or publishing it."""
    ctx.backend.get_channel(channel_id)
    prepared = prepare_bot_message(
        ctx,
        channel_id,
        author_id=author_id,
        interaction=interaction,
        webhook_id=webhook_id,
        body=body,
        webhook_execute=webhook_execute,
        pending=pending,
    )
    return commit_bot_message(ctx, channel_id, prepared)


def prepare_bot_message(
    ctx: RequestContext,
    channel_id: int,
    *,
    author_id: int | None = None,
    interaction: Interaction | None = None,
    webhook_id: int | None = None,
    body: dict[str, Any] | None = None,
    webhook_execute: bool = False,
    pending: bool = False,
    ordinary_send: bool = False,
) -> tuple[Message, list[bytes]]:
    """Validate all fields and read all uploads without changing backend state.

    A send that repeats an enforced nonce gets the message already sent, which
    ``commit_bot_message`` hands back untouched.
    """
    backend = ctx.backend
    channel = backend.get_channel(channel_id)
    degradation_kinds: list[str] = []
    schema = dict(_MESSAGE_SCHEMA)
    ignore = dict(_MESSAGE_IGNORED)
    reject: dict[str, str] = {}
    apply_identity = webhook_execute and webhook_id is not None
    if webhook_execute:
        reject = {**_WEBHOOK_REJECTED, "sticker_ids": "Webhook.send does not support stickers offline."}
        for refused in reject:
            schema.pop(refused, None)
        if apply_identity:
            schema.update(_IDENTITY_SCHEMA)
        else:
            ignore.update(_IDENTITY_SCHEMA)
            reject["thread_name"] = "Interaction followups cannot start a forum post."
    body = ctx.fields(
        schema,
        ignore=ignore,
        reject=reject,
        body=body,
    )
    sender_id = author_id if author_id is not None else backend.bot_user.id
    sent = _repeated_message(ctx, body, channel, sender_id, same_channel=interaction is not None)
    if sent is not None:
        return sent, []
    if ordinary_send and isinstance(body.get("content"), str) and len(body["content"]) > 2000:
        raise errors.invalid_form_body(
            errors={
                "content": {
                    "_errors": [
                        {
                            "code": "BASE_TYPE_MAX_LENGTH",
                            "message": "Must be 2000 or fewer in length.",
                        }
                    ]
                }
            }
        )
    if ordinary_send and isinstance(body.get("content"), str) and channel.guild_id is not None:
        if any(
            guild.id != channel.guild_id and int(match[2]) in guild.emojis
            for match in _CUSTOM_EMOJI.finditer(body["content"])
            for guild in backend.guilds.values()
        ) and not backend.has_permission_flags(
            channel.guild_id, backend.bot_user.id, channel_id, "external_emojis"
        ):

            def strip_external(match: re.Match[str]) -> str:
                emoji_id = int(match[2])
                if any(
                    guild.id != channel.guild_id and emoji_id in guild.emojis
                    for guild in backend.guilds.values()
                ):
                    return f":{match[1]}:"
                return match[0]

            content = _CUSTOM_EMOJI.sub(strip_external, body["content"])
            if content != body["content"]:
                body["content"] = content
                degradation_kinds.append("external_emoji_permission_stripped")
    author_name = body.get("username") if apply_identity else None
    author_avatar = body.get("avatar_url") if apply_identity else None
    flags = integer(body["flags"], "flags") if body.get("flags") is not None else 0
    tts = body.get("tts", False)
    if not isinstance(tts, bool):
        raise errors.invalid_form_body("tts must be a boolean")
    if ordinary_send:
        if flags & (1 << 6):
            flags &= ~(1 << 6)
            degradation_kinds.append("normal_message_ephemeral_ignored")
        if (
            tts
            and channel.guild_id is not None
            and not backend.has_permission_flags(
                channel.guild_id, backend.bot_user.id, channel_id, "send_tts_messages"
            )
        ):
            tts = False
            degradation_kinds.append("tts_permission_dropped")
    sticker_items = _message_stickers(
        ctx, channel_id, body.get("sticker_ids", []), ordinary_send=ordinary_send
    )
    mention_policy = _allowed_mentions(body.get("allowed_mentions"))
    interaction_metadata = None
    message_type = None
    if interaction is not None:
        interaction_metadata = {
            "id": str(interaction.id),
            "type": interaction.type,
            "user": serializers.user_payload(backend.users[interaction.user_id]),
            "authorizing_integration_owners": serializers.integration_owners_payload(interaction.guild_id),
        }
        if interaction.command_name is not None:
            interaction_metadata["name"] = interaction.command_name
        if interaction.command_type is not None:
            interaction_metadata["command_type"] = interaction.command_type
        if interaction.target_id is not None:
            if interaction.command_type == AppCommandType.USER:
                interaction_metadata["target_user"] = serializers.user_payload(
                    backend.get_user(interaction.target_id)
                )
            else:
                interaction_metadata["target_message_id"] = str(interaction.target_id)
        if interaction.command_type == AppCommandType.CHAT_INPUT:
            message_type = MessageType.CHAT_INPUT_COMMAND
        elif interaction.command_type in {AppCommandType.USER, AppCommandType.MESSAGE}:
            message_type = MessageType.CONTEXT_MENU_COMMAND
    reference = backend.normalize_message_reference(channel_id, body.get("message_reference"))
    if ordinary_send and reference is not None and reference["type"] == 0:
        ctx.require_channel_permissions(channel_id, "read_message_history", denied_code=160002)
    if reference is not None and reference["type"] == 1:
        if ordinary_send:
            require_text_access(ctx, int(reference["channel_id"]))
        source = backend._forward_source(channel_id, sender_id, reference)
        if not ctx.message_content_access and not intents._content_exempt(
            serializers.message_payload(backend, source), backend.bot_user.id, backend
        ):
            raise errors.BackendError(
                400, 160014, "You cannot forward a message whose content you cannot read."
            )
    embeds = body.get("embeds") if "embeds" in body else ([body["embed"]] if body.get("embed") else [])
    if embeds is None:
        embeds = []
    _vet_embeds(ctx, embeds)
    poll = poll_from_wire(ctx, body["poll"]) if body.get("poll") is not None else None
    require_room("attachments", 0, len(ctx.files))
    uploads = _preview_uploads(ctx)
    if ordinary_send:
        for present, permission in (
            (bool(embeds), "embed_links"),
            (bool(ctx.files), "attach_files"),
            (poll is not None, "send_polls"),
        ):
            if present:
                ctx.require_channel_permissions(channel_id, permission)
    components = body.get("components")
    if components is None:
        components = []
    vet_components(ctx, components)
    fields = {
        "author_id": sender_id,
        "content": body.get("content"),
        "embeds": embeds,
        "components": components,
        "stickers": sticker_items,
        "flags": flags,
        "tts": tts,
        "allowed_mentions": mention_policy,
        "reference": reference,
        "interaction_metadata": interaction_metadata,
        "webhook_id": webhook_id,
        "author_name": author_name,
        "author_avatar": author_avatar,
        "poll": poll,
        "message_type": message_type,
    }
    try:
        message = backend.prepare_message(channel_id, attachments=uploads, **fields)
    except errors.BackendError as exc:
        if ordinary_send and exc.code == 50035 and "Cannot send an empty message" in exc.message:
            raise errors.BackendError(400, 50006, "Cannot send an empty message") from exc
        raise
    message.nonce = body.get("nonce")
    if interaction is not None:
        message.application_id = backend.application_id
        if message_type == MessageType.CONTEXT_MENU_COMMAND and not webhook_execute:
            # The original response to a message command points at that message.
            if interaction.command_type == AppCommandType.MESSAGE and interaction.target_id is not None:
                message.reference = {
                    "type": 0,
                    "channel_id": str(channel_id),
                    "message_id": str(interaction.target_id),
                }
    try:
        check_attachment_references(message.components, uploads)
    except (ComponentValidationError, TypeError, ValueError) as exc:
        raise errors.invalid_form_body(str(exc)) from exc
    upload_data = [file.fp.read() for file in ctx.files]
    if ordinary_send:
        if channel.guild_id is not None:
            guild = backend.get_guild(channel.guild_id)
            if any(
                mention_policy.allows_role(role_id)
                and (role := guild.roles.get(role_id)) is not None
                and not role.mentionable
                and role_id not in message.ping_role_ids
                for role_id in message.mention_role_ids
            ):
                degradation_kinds.append("unmentionable_role_ping_dropped")
        message.mention_user_ids = list(message.ping_user_ids)
        message.mention_role_ids = list(message.ping_role_ids)
        for kind in degradation_kinds:
            backend.record_degradation(kind, channel_id=channel_id)
    return message, upload_data


def commit_bot_message(
    ctx: RequestContext,
    channel_id: int,
    prepared: tuple[Message, list[bytes]],
    *,
    broadcast: bool | None = None,
) -> Message:
    message, upload_data = prepared
    if ctx.backend.is_sent(message):
        return message
    if message.channel_id != channel_id or len(ctx.files) != len(upload_data):
        raise errors.invalid_form_body("Prepared message does not match destination or uploads")
    staged = [
        (
            ctx.backend.cdn.prepare_attachment(
                ctx.backend.snowflake(), channel_id, file.filename, data, file.description
            ),
            data,
        )
        for file, data in zip(ctx.files, upload_data, strict=True)
    ]
    attachments = [attachment for attachment, _ in staged]
    message.attachments = attachments
    message.components = resolve_attachment_references(message.components, attachments, owned=True)
    ctx.backend.cdn.install_attachments(staged)
    return ctx.backend.commit_message(
        message, broadcast=not message.is_ephemeral if broadcast is None else broadcast
    )


def _preview_uploads(ctx: RequestContext) -> list[dict[str, Any]]:
    return [
        {
            "id": str(index),
            "filename": file.filename,
            "description": file.description,
            "size": 0,
            "url": f"https://cdn.simcord.invalid/pending/{index}",
            "proxy_url": f"https://cdn.simcord.invalid/pending/{index}",
            "content_type": "application/octet-stream",
        }
        for index, file in enumerate(ctx.files)
    ]


def edit_bot_message(
    ctx: RequestContext,
    message: Message,
    *,
    body: dict[str, Any] | None = None,
    followup: bool = False,
) -> Message:
    """Prepare all ingress and uploads, then commit an existing message edit."""
    if message.poll is not None:
        raise errors.cannot_edit_poll()
    fields = ctx.fields(
        _EDIT_MESSAGE_SCHEMA,
        ignore={"tts": boolean, **(_IDENTITY_SCHEMA if followup else {})},
        body=body,
    )
    if "embeds" in fields and fields["embeds"] is not None:
        _vet_embeds(ctx, fields["embeds"])
    if "components" in fields and fields["components"] is not None:
        vet_components(ctx, fields["components"])
    if "allowed_mentions" in fields or "content" in fields:
        fields["allowed_mentions"] = _allowed_mentions(fields.get("allowed_mentions"))
    if "poll" in fields:
        if not message.flags & (1 << 7) or message.interaction_metadata is None:
            raise errors.invalid_form_body("polls can only be added when completing a deferred response")
        if fields["poll"] is not None:
            fields["poll"] = poll_from_wire(ctx, fields["poll"])
    current_attachments = message.attachments
    preview_uploads = _preview_uploads(ctx)
    upload_indices: list[int] = []
    selected_indices: list[int | None] = []
    if "attachments" in fields:
        declared = fields["attachments"]
        if declared is None:
            declared = []
        if not isinstance(declared, list):
            raise errors.invalid_form_body("attachments must be an array")
        existing = {str(item.get("id")): item for item in current_attachments}
        selected: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in declared:
            if not isinstance(item, dict):
                raise errors.invalid_form_body("attachments entries must be objects")
            _check_keys(ctx, item, _ATTACHMENT_KEYS)
            key = str(item.get("id"))
            if key in seen:
                raise errors.invalid_form_body(f"attachments: duplicate id {key}")
            seen.add(key)
            if key in existing:
                retained = dict(existing[key])
                retained.update({k: item[k] for k in ("filename", "description") if k in item})
                selected.append(retained)
                selected_indices.append(None)
                continue
            try:
                index = int(key)
            except (TypeError, ValueError):
                raise errors.invalid_form_body(f"attachments: unknown attachment id {key}") from None
            if index < 0 or index >= len(preview_uploads):
                raise errors.invalid_form_body(f"attachments: unknown attachment id {key}")
            selected.append(preview_uploads[index])
            selected_indices.append(index)
            upload_indices.append(index)
        fields["attachments"] = selected
    elif ctx.files:
        fields["attachments"] = current_attachments + preview_uploads
        selected_indices = [None] * len(current_attachments) + list(range(len(preview_uploads)))
        upload_indices = list(range(len(preview_uploads)))

    require_room("attachments", 0, len(fields.get("attachments") or ()))
    prepared = ctx.backend.prepare_message_edit(
        message.channel_id,
        message.id,
        fields,
        attachment_bindings=fields.get("attachments", current_attachments),
    )
    updates = prepared.fields

    if upload_indices:
        upload_data = {index: ctx.files[index].fp.read() for index in dict.fromkeys(upload_indices)}
        staged = {
            index: (
                ctx.backend.cdn.prepare_attachment(
                    ctx.backend.snowflake(),
                    message.channel_id,
                    ctx.files[index].filename,
                    data,
                    ctx.files[index].description,
                ),
                data,
            )
            for index, data in upload_data.items()
        }
        stored_by_index = {index: attachment for index, (attachment, _) in staged.items()}
        updates["attachments"] = [
            stored_by_index[index] if index is not None else attachment
            for index, attachment in zip(selected_indices, updates["attachments"], strict=True)
        ]
    if updates["components"] is not message.components:
        try:
            updates["components"] = resolve_attachment_references(
                updates["components"], updates["attachments"], owned=True
            )
        except ComponentValidationError as exc:
            raise errors.invalid_form_body(str(exc)) from exc
    if upload_indices:
        ctx.backend.cdn.install_attachments(list(staged.values()))
    return ctx.backend.commit_message_edit(prepared)


def message_response(ctx: RequestContext, message: Message, *, exempt_root: bool = False) -> dict[str, Any]:
    payload = detach(dict(serializers.message_payload(ctx.backend, message)))
    if not ctx.message_content_access:
        intents.censor_message(payload, ctx.backend.bot_user.id, backend=ctx.backend, exempt_root=exempt_root)
    return payload
