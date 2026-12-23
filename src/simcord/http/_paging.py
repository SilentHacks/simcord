"""The one way list routes cut a page: cursor, limit, order and "more" flag."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterable
from typing import Any, TypeVar

T = TypeVar("T")


def page(
    items: Iterable[T],
    limit: int,
    *,
    key: Callable[[T], Any],
    before: Any = None,
    after: Any = None,
    newest_first: bool = False,
) -> tuple[list[T], bool]:
    """Return at most ``limit`` items between the exclusive cursors, and whether any were left out.

    The page starts at ``after`` and runs upwards, or starts next to ``before``
    and runs downwards. Rows come back in ascending ``key`` order unless
    ``newest_first``. A route whose documentation lets one cursor win passes
    only that one.
    """
    found = sorted(
        (
            item
            for item in items
            if (before is None or key(item) < before) and (after is None or key(item) > after)
        ),
        key=key,
        reverse=newest_first,
    )
    if before is not None and after is None and not newest_first:
        return found[-limit:], len(found) > limit
    return found[:limit], len(found) > limit


def moment(value: str | None) -> datetime.datetime | None:
    """Read an ISO 8601 cursor or stored stamp; one without an offset is UTC."""
    if value is None:
        return None
    parsed = datetime.datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=datetime.UTC)
