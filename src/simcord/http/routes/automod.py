"""Auto-moderation routes: rule CRUD. (Execution happens on message send.)"""

from __future__ import annotations

from functools import partial
from typing import Any

from ...backend import errors, serializers
from ...enums import AuditLogAction, ChannelType
from .._inputs import array_of, boolean, int_choice, integer, nullable, object_value, snowflake, text
from ..router import RequestContext, route

_AUTOMOD_PERM = "manage_guild"
_TRIGGER_METADATA_SCHEMA = {
    "keyword_filter": array_of(text),
    "regex_patterns": array_of(text),
    "presets": array_of(int_choice(1, 2, 3)),
    "allow_list": array_of(text),
    "mention_total_limit": nullable(partial(integer, minimum=0, maximum=50)),
    "mention_raid_protection_enabled": nullable(boolean),
}
_ACTION_SCHEMA = {
    "type": int_choice(1, 2, 3, 4),
    "metadata": nullable(object_value),
}
_ACTION_METADATA_SCHEMA = {
    "channel_id": snowflake,
    "duration_seconds": partial(integer, minimum=1, maximum=2419200),
    "custom_message": nullable(text),
}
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


def _vet_rule_nested(ctx: RequestContext, body: dict[str, Any]) -> None:
    if "trigger_metadata" in body:
        body["trigger_metadata"] = ctx.fields(_TRIGGER_METADATA_SCHEMA, body=body["trigger_metadata"])
    if "actions" in body:
        vetted_actions: list[dict[str, Any]] = []
        for raw_action in body["actions"]:
            action = ctx.fields(_ACTION_SCHEMA, required=("type",), body=raw_action)
            if action.get("metadata") is not None:
                meta = ctx.fields(_ACTION_METADATA_SCHEMA, body=action["metadata"])
                if "channel_id" in meta:
                    meta["channel_id"] = str(meta["channel_id"])
                action["metadata"] = meta
            vetted_actions.append(action)
        body["actions"] = vetted_actions


@route("GET", "/guilds/{guild_id}/auto-moderation/rules")
def list_rules(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    guild = ctx.backend.get_guild(guild_id)
    return [serializers.auto_mod_rule_payload(ctx.backend, r) for r in guild.auto_mod_rules.values()]


def _require_action_permissions(
    ctx: RequestContext,
    guild_id: int,
    actions: list[dict[str, Any]],
    trigger_type: int,
) -> None:
    for action in actions:
        if action["type"] == 2:
            alert = ctx.backend.channels.get(int((action.get("metadata") or {}).get("channel_id") or 0))
            if alert is None or alert.guild_id != guild_id:
                raise errors.invalid_form_body("An alert action needs an existing channel in this server")
            if alert.type in (ChannelType.CATEGORY, ChannelType.FORUM):
                raise errors.invalid_form_body("An alert action needs a channel that holds messages")
    if any(action["type"] == 3 for action in actions):
        if trigger_type not in (1, 5):
            raise errors.invalid_form_body(
                "TIMEOUT action can only be set up for KEYWORD and MENTION_SPAM rules"
            )
        ctx.require_guild_permissions(guild_id, "moderate_members")


@route("POST", "/guilds/{guild_id}/auto-moderation/rules")
def create_rule(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    body = ctx.fields(_RULE_FIELDS, required=("name", "event_type", "trigger_type", "actions"))
    _vet_rule_nested(ctx, body)
    _require_action_permissions(ctx, guild_id, body["actions"], body["trigger_type"])
    rule = backend.create_auto_mod_rule(guild_id, backend.bot_user.id, body)
    ctx.audit(
        guild_id,
        AuditLogAction.AUTO_MODERATION_RULE_CREATE,
        target_id=rule.id,
        after=backend.audit_fields(rule),
    )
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
    existing = backend.get_auto_mod_rule(guild_id, ctx.int_arg("rule_id"))
    body = ctx.fields(_RULE_FIELDS)
    _vet_rule_nested(ctx, body)
    effective_actions = body.get("actions", existing.actions)
    effective_trigger = body.get("trigger_type", existing.trigger_type)
    if "actions" in body or "trigger_type" in body:
        _require_action_permissions(ctx, guild_id, effective_actions, effective_trigger)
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
    before = backend.audit_fields(existing)
    rule = backend.edit_auto_mod_rule(guild_id, existing.id, changes)
    ctx.audit(
        guild_id,
        AuditLogAction.AUTO_MODERATION_RULE_UPDATE,
        target_id=rule.id,
        before=before,
        after=backend.audit_fields(rule),
    )
    return serializers.auto_mod_rule_payload(backend, rule)


@route("DELETE", "/guilds/{guild_id}/auto-moderation/rules/{rule_id}")
def delete_rule(ctx: RequestContext) -> Any:
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    rule = ctx.backend.get_auto_mod_rule(guild_id, ctx.int_arg("rule_id"))
    before = ctx.backend.audit_fields(rule)
    ctx.backend.delete_auto_mod_rule(guild_id, rule.id)
    ctx.audit(guild_id, AuditLogAction.AUTO_MODERATION_RULE_DELETE, target_id=rule.id, before=before)
