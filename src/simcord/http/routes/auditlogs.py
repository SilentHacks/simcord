"""Audit-log route: GET the guild's recorded moderation/management actions."""

from __future__ import annotations

from typing import Any

from ...backend import serializers
from .._paging import page
from ..router import RequestContext, route


@route("GET", "/guilds/{guild_id}/audit-logs")
def get_audit_logs(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "view_audit_log")
    guild = backend.get_guild(guild_id)
    params = ctx.query
    entries, _ = page(
        (
            entry
            for entry in guild.audit_log_entries
            if ("user_id" not in params or entry.user_id == params["user_id"])
            and ("action_type" not in params or entry.action_type == params["action_type"])
        ),
        params.get("limit", 50),
        key=lambda entry: entry.id,
        before=params.get("before"),
        after=params.get("after"),
        # Discord lists entries newest first, but upwards from an ``after`` cursor.
        newest_first="after" not in params,
    )
    return serializers.audit_log_payload(backend, guild, entries)
