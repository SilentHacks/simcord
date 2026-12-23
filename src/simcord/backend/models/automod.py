from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AutoModRule:
    """A guild auto-moderation rule.

    SimCord evaluates keyword and mention-spam rules when a member sends or
    edits a message. The REST routes refuse the other trigger types.
    """

    id: int
    guild_id: int
    name: str
    creator_id: int
    event_type: int  # 1 MESSAGE_SEND
    trigger_type: int  # 1 KEYWORD, 5 MENTION_SPAM
    trigger_metadata: dict[str, Any] = field(default_factory=dict)
    actions: list[dict[str, Any]] = field(default_factory=list)
    enabled: bool = True
    exempt_roles: list[int] = field(default_factory=list)
    exempt_channels: list[int] = field(default_factory=list)
    _keyword_preparation: (
        tuple[tuple[str, ...], dict[int, tuple[str, str | None, re.Pattern[str] | None]]] | None
    ) = field(default=None, init=False, repr=False, compare=False)
