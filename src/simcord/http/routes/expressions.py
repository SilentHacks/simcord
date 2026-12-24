"""Guild expression routes: custom emojis and stickers (CRUD)."""

import json
from typing import Any

from ...backend import errors, serializers
from ...enums import AuditLogAction
from .._inputs import array_of, nullable, snowflake, text
from ..router import RequestContext, route

_CREATE_EXPRESSION_PERM = "create_expressions"
_MANAGE_EXPRESSION_PERM = "manage_expressions"


def _require_expression_mutation(ctx: RequestContext, guild_id: int, creator_id: int) -> None:
    if creator_id == ctx.backend.bot_user.id:
        ctx.require_guild_permissions(guild_id, _CREATE_EXPRESSION_PERM, _MANAGE_EXPRESSION_PERM, any_of=True)
    else:
        ctx.require_guild_permissions(guild_id, _MANAGE_EXPRESSION_PERM)


@route("GET", "/guilds/{guild_id}/emojis")
def list_emojis(ctx: RequestContext) -> Any:
    guild = ctx.backend.get_guild(ctx.int_arg("guild_id"))
    return [serializers.guild_emoji_payload(ctx.backend, e) for e in guild.emojis.values()]


@route("POST", "/guilds/{guild_id}/emojis")
def create_emoji(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _CREATE_EXPRESSION_PERM)
    # image (CDN bytes) is accepted and discarded — no image storage offline.
    body = ctx.fields(
        {"name": text, "roles": array_of(snowflake)},
        required=("name",),
        ignore={"image": nullable(text)},
    )
    emoji = backend.create_emoji(
        guild_id,
        body["name"],
        backend.bot_user.id,
        role_ids=body.get("roles", []),
    )
    ctx.audit(guild_id, AuditLogAction.EMOJI_CREATE, target_id=emoji.id, after=backend.audit_fields(emoji))
    return serializers.guild_emoji_payload(backend, emoji)


@route("GET", "/guilds/{guild_id}/emojis/{emoji_id}")
def get_emoji(ctx: RequestContext) -> Any:
    backend = ctx.backend
    return serializers.guild_emoji_payload(
        backend, backend.get_emoji(ctx.int_arg("guild_id"), ctx.int_arg("emoji_id"))
    )


@route("PATCH", "/guilds/{guild_id}/emojis/{emoji_id}")
def edit_emoji(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _CREATE_EXPRESSION_PERM, _MANAGE_EXPRESSION_PERM, any_of=True)
    existing = backend.get_emoji(guild_id, ctx.int_arg("emoji_id"))
    _require_expression_mutation(ctx, guild_id, existing.user_id)
    body = ctx.fields({"name": text, "roles": nullable(array_of(snowflake))})
    changes: dict[str, Any] = {}
    if "name" in body:
        changes["name"] = body["name"]
    if "roles" in body:
        changes["role_ids"] = body["roles"] or []
    before = backend.audit_fields(existing)
    emoji = backend.edit_emoji(guild_id, existing.id, changes)
    ctx.audit(
        guild_id,
        AuditLogAction.EMOJI_UPDATE,
        target_id=emoji.id,
        before=before,
        after=backend.audit_fields(emoji),
    )
    return serializers.guild_emoji_payload(backend, emoji)


@route("DELETE", "/guilds/{guild_id}/emojis/{emoji_id}")
def delete_emoji(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _CREATE_EXPRESSION_PERM, _MANAGE_EXPRESSION_PERM, any_of=True)
    existing = ctx.backend.get_emoji(guild_id, ctx.int_arg("emoji_id"))
    _require_expression_mutation(ctx, guild_id, existing.user_id)
    ctx.backend.delete_emoji(guild_id, existing.id)
    ctx.audit(
        guild_id,
        AuditLogAction.EMOJI_DELETE,
        target_id=existing.id,
        before=ctx.backend.audit_fields(existing),
    )


@route("GET", "/guilds/{guild_id}/stickers")
def list_stickers(ctx: RequestContext) -> Any:
    guild = ctx.backend.get_guild(ctx.int_arg("guild_id"))
    return [serializers.sticker_payload(ctx.backend, s) for s in guild.stickers.values()]


@route("POST", "/guilds/{guild_id}/stickers")
def create_sticker(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _CREATE_EXPRESSION_PERM)
    body = ctx.fields(
        {"name": text, "tags": text, "description": nullable(text)},
        required=("name", "tags"),
    )
    if len(ctx.files) != 1:
        raise errors.invalid_form_body("sticker creation requires exactly one uploaded file")
    file = ctx.files[0]
    data = file.fp.read()
    if not data or len(data) > 512 * 1024:
        raise errors.invalid_form_body("sticker upload must be between 1 byte and 512 KiB")
    filename = str(file.filename)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        format_type = 1
        offset = 8
        while offset + 12 <= len(data):
            size = int.from_bytes(data[offset : offset + 4], "big")
            if data[offset + 4 : offset + 8] == b"acTL":
                format_type = 2
                break
            offset += size + 12
            if offset > len(data):
                break
        content_type = "image/png"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        format_type, content_type = 4, "image/gif"
    elif filename.casefold().endswith(".json"):
        try:
            lottie = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise errors.invalid_form_body("Lottie sticker upload must be valid JSON") from exc
        if not isinstance(lottie, dict) or not isinstance(lottie.get("layers"), list):
            raise errors.invalid_form_body("Lottie sticker upload must contain a layers array")
        format_type, content_type = 3, "application/json"
    else:
        raise errors.invalid_form_body("sticker upload must be PNG, APNG, GIF, or Lottie JSON")
    sticker = backend.create_sticker(
        guild_id,
        body["name"],
        backend.bot_user.id,
        description=body.get("description"),
        tags=body.get("tags") or "",
        format_type=format_type,
        file_data=data,
        filename=filename,
        content_type=content_type,
    )
    ctx.audit(
        guild_id, AuditLogAction.STICKER_CREATE, target_id=sticker.id, after=backend.audit_fields(sticker)
    )
    return serializers.sticker_payload(backend, sticker)


@route("GET", "/guilds/{guild_id}/stickers/{sticker_id}")
def get_sticker(ctx: RequestContext) -> Any:
    backend = ctx.backend
    return serializers.sticker_payload(
        backend, backend.get_sticker(ctx.int_arg("guild_id"), ctx.int_arg("sticker_id"))
    )


@route("PATCH", "/guilds/{guild_id}/stickers/{sticker_id}")
def edit_sticker(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _CREATE_EXPRESSION_PERM, _MANAGE_EXPRESSION_PERM, any_of=True)
    existing = backend.get_sticker(guild_id, ctx.int_arg("sticker_id"))
    _require_expression_mutation(ctx, guild_id, existing.user_id)
    changes = ctx.fields({"name": text, "description": nullable(text), "tags": text})
    before = backend.audit_fields(existing)
    sticker = backend.edit_sticker(guild_id, existing.id, changes)
    ctx.audit(
        guild_id,
        AuditLogAction.STICKER_UPDATE,
        target_id=sticker.id,
        before=before,
        after=backend.audit_fields(sticker),
    )
    return serializers.sticker_payload(backend, sticker)


@route("DELETE", "/guilds/{guild_id}/stickers/{sticker_id}")
def delete_sticker(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _CREATE_EXPRESSION_PERM, _MANAGE_EXPRESSION_PERM, any_of=True)
    existing = ctx.backend.get_sticker(guild_id, ctx.int_arg("sticker_id"))
    _require_expression_mutation(ctx, guild_id, existing.user_id)
    ctx.backend.delete_sticker(guild_id, existing.id)
    ctx.audit(
        guild_id,
        AuditLogAction.STICKER_DELETE,
        target_id=existing.id,
        before=ctx.backend.audit_fields(existing),
    )
