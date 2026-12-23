"""How many of each resource Discord allows, for what the bot asks for over REST.

Builders are test setup and may exceed every one of these.
"""

from __future__ import annotations

from ..backend import errors

_FORM = 50035  # SimCord policy where Discord documents a maximum but no code for passing it.

#: Resource -> (most that may exist, the error code for one more).
LIMITS = {
    "slash commands": (100, 30032),
    "user commands": (15, 30032),
    "message commands": (15, 30032),
    "keyword rules": (6, _FORM),
    "mention spam rules": (1, _FORM),
}


def require_room(resource: str, existing: int, adding: int = 1) -> None:
    """Refuse a request that would leave more than Discord's maximum of ``resource``."""
    maximum, code = LIMITS[resource]
    if existing + adding > maximum:
        raise errors.BackendError(400, code, f"Maximum number of {resource} reached ({maximum})")
