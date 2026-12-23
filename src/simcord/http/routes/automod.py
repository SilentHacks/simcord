"""Auto-moderation routes: rule CRUD. (Execution happens on message send.)"""

from __future__ import annotations

from functools import partial
from typing import Any

from ...backend import errors, serializers
from ...backend.automod_regex import InvalidPattern, UnsupportedPattern, compile_pattern
from ...enums import AuditLogAction, ChannelType
from .._inputs import (
    array_of,
    boolean,
    int_choice,
    integer,
    length,
    nullable,
    object_value,
    snowflake,
    text,
)
from .._limits import require_room
from ..router import RequestContext, UnsupportedField, route

_AUTOMOD_PERM = "manage_guild"
_TRIGGER_METADATA_SCHEMA = {
    "keyword_filter": length(0, 1000, array_of(length(0, 60, text))),
    "regex_patterns": length(0, 10, array_of(length(0, 260, text))),
    "allow_list": length(0, 100, array_of(length(0, 60, text))),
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
    "custom_message": nullable(length(0, 150, text)),
}
#: Values Discord has but SimCord cannot simulate, so a rule using one would silently do nothing.
_UNSUPPORTED = {
    "event_type": {2: "SimCord does not check member profiles."},
    "trigger_type": {
        3: "Discord does not document how it recognizes spam.",
        4: "Discord does not publish the preset word lists.",
        6: "SimCord does not check member profiles.",
    },
    "type": {4: "SimCord does not simulate blocking a member's interactions."},
}
_RULE_FIELDS = {
    "name": text,
    "event_type": int_choice(1, 2),
    "trigger_metadata": object_value,
    "actions": array_of(object_value),
    "enabled": boolean,
    "exempt_roles": length(0, 20, array_of(snowflake)),
    "exempt_channels": length(0, 50, array_of(snowflake)),
}


def _refuse_unsupported(ctx: RequestContext, values: dict[str, Any]) -> None:
    for name, reasons in _UNSUPPORTED.items():
        if name in values and (reason := reasons.get(values[name])):
            raise UnsupportedField(ctx.method, ctx.path, [name], note=reason)


def _vet_patterns(ctx: RequestContext, patterns: list[str]) -> None:
    for pattern in patterns:
        try:
            compile_pattern(pattern)
        except InvalidPattern as error:
            raise errors.invalid_form_body(
                f"regex_patterns: {pattern!r} is not a valid Rust regex ({error})"
            ) from error
        except UnsupportedPattern as error:
            raise UnsupportedField(
                ctx.method,
                ctx.path,
                ["regex_patterns"],
                note=f"Python cannot run {error} in {pattern!r} the way Discord's Rust engine does.",
            ) from error


def _vet_rule_nested(ctx: RequestContext, body: dict[str, Any]) -> None:
    _refuse_unsupported(ctx, body)
    if "trigger_metadata" in body:
        body["trigger_metadata"] = ctx.fields(
            _TRIGGER_METADATA_SCHEMA,
            body=body["trigger_metadata"],
            reject={"presets": _UNSUPPORTED["trigger_type"][4]},
        )
        _vet_patterns(ctx, body["trigger_metadata"].get("regex_patterns", []))
    if "actions" in body:
        vetted_actions: list[dict[str, Any]] = []
        for raw_action in body["actions"]:
            action = ctx.fields(_ACTION_SCHEMA, required=("type",), body=raw_action)
            _refuse_unsupported(ctx, action)
            if action.get("metadata") is not None:
                meta = ctx.fields(_ACTION_METADATA_SCHEMA, body=action["metadata"])
                if "channel_id" in meta:
                    meta["channel_id"] = str(meta["channel_id"])
                action["metadata"] = meta
            if action["type"] == 3 and "duration_seconds" not in (action.get("metadata") or {}):
                raise errors.invalid_form_body("A timeout action needs duration_seconds")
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
) -> None:
    for action in actions:
        if action["type"] == 2:
            alert = ctx.backend.channels.get(int((action.get("metadata") or {}).get("channel_id") or 0))
            if alert is None or alert.guild_id != guild_id:
                raise errors.invalid_form_body("An alert action needs an existing channel in this server")
            if alert.type in (ChannelType.CATEGORY, ChannelType.FORUM):
                raise errors.invalid_form_body("An alert action needs a channel that holds messages")
    if any(action["type"] == 3 for action in actions):
        ctx.require_guild_permissions(guild_id, "moderate_members")


@route("POST", "/guilds/{guild_id}/auto-moderation/rules")
def create_rule(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, _AUTOMOD_PERM)
    body = ctx.fields(
        {**_RULE_FIELDS, "trigger_type": int_choice(1, 3, 4, 5, 6)},
        required=("name", "event_type", "trigger_type", "actions"),
    )
    _vet_rule_nested(ctx, body)
    _require_action_permissions(ctx, guild_id, body["actions"])
    trigger_type = body["trigger_type"]
    existing = backend.get_guild(guild_id).auto_mod_rules.values()
    require_room(
        "keyword rules" if trigger_type == 1 else "mention spam rules",
        sum(rule.trigger_type == trigger_type for rule in existing),
    )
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
    if "actions" in body:
        _require_action_permissions(ctx, guild_id, body["actions"])
    before = backend.audit_fields(existing)
    rule = backend.edit_auto_mod_rule(guild_id, existing.id, body)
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
