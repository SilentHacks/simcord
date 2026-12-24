"""Audit-log recording (leaf — called only from route handlers)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .. import serializers
from ..models import AuditLogEntry
from .base import BackendBase


def audit_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The fields that differ, as Discord's change objects: a null side is left out."""
    changes = []
    for key in {**before, **after}:
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        change = {"key": key}
        if old is not None:
            change["old_value"] = old
        if new is not None:
            change["new_value"] = new
        changes.append(change)
    return changes


class AuditLogMixin(BackendBase):
    def audit_fields(self, resource: Any) -> dict[str, Any]:
        """Snapshot a resource for ``record_audit_log``'s ``before`` or ``after``."""
        return serializers.audit_fields(self, resource)

    def record_audit_log(
        self,
        guild_id: int,
        action_type: int,
        *,
        target_id: int | None = None,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        changes: list[dict[str, Any]] | None = None,
        options: dict[str, Any] | None = None,
        reason: str | None = None,
        anonymous: bool = False,
    ) -> AuditLogEntry | None:
        """Record a privileged action in the guild's audit log and announce it.

        Called from route handlers (the API-call path), never from the backend
        mutation methods themselves — so omnipotent test/builder setup does not
        generate audit entries, exactly as real Discord only logs API actions.

        ``before`` and ``after`` are :meth:`audit_fields` snapshots: pass ``after``
        for a creation, ``before`` for a deletion, and both for an update, which
        writes nothing when they are equal. ``changes`` is for the actions whose
        change objects are not fields of a resource. ``anonymous`` marks a request
        made with a webhook token, which no user sent.
        """
        guild = self.get_guild(guild_id)
        if changes is None:
            changes = audit_changes(before or {}, after or {})
            if before is not None and after is not None and not changes:
                return None
        entry = AuditLogEntry(
            id=self.snowflake(),
            action_type=int(action_type),
            user_id=None if anonymous else self.bot_user.id,
            target_id=target_id,
            reason=reason,
            changes=changes,
            options=dict(options or {}),
        )
        guild.audit_log_entries.append(entry)
        payload = dict(serializers.audit_log_entry_payload(entry))
        payload["guild_id"] = str(guild_id)
        self.emit("GUILD_AUDIT_LOG_ENTRY_CREATE", payload)
        return entry
