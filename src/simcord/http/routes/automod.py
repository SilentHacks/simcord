"""Auto-moderation routes: rule CRUD. (Execution happens on message send.)"""

from __future__ import annotations

from typing import Any

from ...backend import serializers
from .._inputs import array_of, boolean, int_choice, object_value, snowflake, text
from ..router import RequestContext, route

_AUTOMOD_PERM = "manage_guild"
_RULE_FIELDS = {
    "name": text,
    "event_type": int_choice(1, 2),
    "trigger_type": int_choice(1, 3, 4, 5, 6),
    "trigger_metadata": object_value,
    "actions": array_of(object_value),
    "enabled": boolean,
    "exempt_roles": array_of(snowflake),
    "exempt_channels": array_of(snowflake),
}


@route("GET", "/guilds/{guild_id}/auto-moderation/rules")
def list_rules(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    guild = ctx.backend.get_guild(guild_id)
    return [serializers.auto_mod_rule_payload(ctx.backend, r) for r in guild.auto_mod_rules.values()]


@route("POST", "/guilds/{guild_id}/auto-moderation/rules")
def create_rule(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    body = ctx.fields(_RULE_FIELDS, required=("name", "event_type", "trigger_type", "actions"))
    rule = backend.create_auto_mod_rule(guild_id, backend.bot_user.id, body)
    return serializers.auto_mod_rule_payload(backend, rule)


@route("GET", "/guilds/{guild_id}/auto-moderation/rules/{rule_id}")
def get_rule(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    return serializers.auto_mod_rule_payload(
        backend, backend.get_auto_mod_rule(guild_id, ctx.int_arg("rule_id"))
    )


@route("PATCH", "/guilds/{guild_id}/auto-moderation/rules/{rule_id}")
def edit_rule(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    body = ctx.fields(_RULE_FIELDS)
    field_map = {
        "name": "name",
        "event_type": "event_type",
        "trigger_type": "trigger_type",
        "trigger_metadata": "trigger_metadata",
        "actions": "actions",
        "enabled": "enabled",
    }
    changes: dict[str, Any] = {attr: body[key] for key, attr in field_map.items() if key in body}
    if "exempt_roles" in body:
        changes["exempt_roles"] = body["exempt_roles"]
    if "exempt_channels" in body:
        changes["exempt_channels"] = body["exempt_channels"]
    rule = backend.edit_auto_mod_rule(guild_id, ctx.int_arg("rule_id"), changes)
    return serializers.auto_mod_rule_payload(backend, rule)


@route("DELETE", "/guilds/{guild_id}/auto-moderation/rules/{rule_id}")
def delete_rule(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    ctx.backend.delete_auto_mod_rule(guild_id, ctx.int_arg("rule_id"))
