"""Audit-log route: GET the guild's recorded moderation/management actions."""

from __future__ import annotations

from itertools import islice
from typing import Any

from ...backend import serializers
from ..router import RequestContext, route


@route("GET", "/guilds/{guild_id}/audit-logs")
def get_audit_logs(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "view_audit_log")
    guild = backend.get_guild(guild_id)
    params = ctx.query
    oldest_first = "after" in params
    ordered = guild.audit_log_entries if oldest_first else reversed(guild.audit_log_entries)
    entries = list(
        islice(
            (
                entry
                for entry in ordered
                if ("user_id" not in params or entry.user_id == params["user_id"])
                and ("action_type" not in params or entry.action_type == params["action_type"])
                and ("before" not in params or entry.id < params["before"])
                and ("after" not in params or entry.id > params["after"])
            ),
            params.get("limit", 50),
        )
    )
    return serializers.audit_log_payload(backend, guild, entries)
