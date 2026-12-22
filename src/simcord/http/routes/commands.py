"""Application command registration routes (the sync endpoints)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...backend import errors
from ...backend.ops.commands import COMMAND_FIELDS
from .._inputs import (
    array_of,
    boolean,
    int_choice,
    integer,
    nullable,
    object_value,
    snowflake,
    string_map,
    text,
)
from ..router import RequestContext, route

_COMMAND_SCHEMA = {
    "name": text,
    "description": nullable(text),
    "type": int_choice(1, 2, 3, 4),
    "nsfw": boolean,
    "options": nullable(array_of(object_value)),
    "default_member_permissions": nullable(snowflake),
    "dm_permission": nullable(boolean),
    "contexts": nullable(array_of(integer)),
    "integration_types": nullable(array_of(integer)),
    "name_localizations": nullable(string_map),
    "description_localizations": nullable(string_map),
}
assert set(_COMMAND_SCHEMA) == set(COMMAND_FIELDS)


def _command_fields(ctx: RequestContext, payload: Any, *, creating: bool = True) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise errors.invalid_form_body("Command payloads must be objects")
    unsupported = (
        {"nsfw": "NSFW command features are not supported."}
        if payload.get("nsfw", False) is not False
        else {}
    )
    return ctx.fields(
        _COMMAND_SCHEMA,
        required=("name",) if creating else (),
        reject=unsupported,
        body=payload,
    )


def _bulk_upsert_commands(ctx: RequestContext, guild_id: int | None) -> list[dict[str, Any]]:
    if not isinstance(ctx.json, list):
        raise errors.invalid_form_body("Bulk command registration requires an array")
    return ctx.backend.register_commands(guild_id, [_command_fields(ctx, payload) for payload in ctx.json])


@route("PUT", "/applications/{application_id}/commands")
def bulk_upsert_global_commands(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    return _bulk_upsert_commands(ctx, None)


@route("PUT", "/applications/{application_id}/guilds/{guild_id}/commands")
def bulk_upsert_guild_commands(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    return _bulk_upsert_commands(ctx, ctx.int_arg("guild_id"))


@route("GET", "/applications/{application_id}/commands")
def get_global_commands(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    return list(ctx.backend.commands.get(None, {}).values())


@route("GET", "/applications/{application_id}/guilds/{guild_id}/commands")
def get_guild_commands(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    return list(ctx.backend.commands.get(ctx.int_arg("guild_id"), {}).values())


@route("POST", "/applications/{application_id}/guilds/{guild_id}/commands")
def create_guild_command(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    return ctx.backend.upsert_command(ctx.int_arg("guild_id"), _command_fields(ctx, ctx.json))


@route("GET", "/applications/{application_id}/guilds/{guild_id}/commands/{command_id}")
def get_guild_command(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    return ctx.backend.get_command(ctx.int_arg("guild_id"), ctx.int_arg("command_id"))


@route("PATCH", "/applications/{application_id}/guilds/{guild_id}/commands/{command_id}")
def edit_guild_command(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    return ctx.backend.upsert_command(
        ctx.int_arg("guild_id"),
        _command_fields(ctx, ctx.json, creating=False),
        command_id=ctx.int_arg("command_id"),
    )


@route("DELETE", "/applications/{application_id}/guilds/{guild_id}/commands/{command_id}")
def delete_guild_command(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    ctx.backend.delete_command(ctx.int_arg("guild_id"), ctx.int_arg("command_id"))
    return None


@route("GET", "/applications/{application_id}/guilds/{guild_id}/commands/permissions")
def get_guild_command_permissions(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.backend.get_guild(guild_id)
    if ctx.int_arg("application_id") != ctx.backend.application_id:
        raise errors.BackendError(404, 10002, "Unknown Application")
    return [
        _permission_payload(ctx, guild_id, command_id, permissions)
        for (stored_guild_id, command_id), permissions in ctx.backend.command_permissions.items()
        if stored_guild_id == guild_id
    ]


def _permission_payload(
    ctx: RequestContext, guild_id: int, command_id: int, permissions: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "id": str(command_id),
        "application_id": ctx.args["application_id"],
        "guild_id": str(guild_id),
        "permissions": [dict(permission) for permission in permissions],
    }


@route("GET", "/applications/{application_id}/guilds/{guild_id}/commands/{command_id}/permissions")
def get_command_permissions(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    command_id = ctx.int_arg("command_id")
    permissions = backend.get_command_permissions(guild_id, command_id)
    # Discord 404s when a command's permissions are unchanged from the guild
    # default (i.e. never customised) — discord.py surfaces that as NotFound.
    if permissions is None:
        raise errors.unknown_command_permissions()
    return _permission_payload(ctx, guild_id, command_id, permissions)
