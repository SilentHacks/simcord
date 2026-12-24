from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from discord.types.sku import Entitlement as EntitlementPayload
    from discord.types.subscription import Subscription as SubscriptionPayload


@dataclass
class SKU:
    id: int
    application_id: int
    type: int
    name: str
    slug: str
    flags: int = 0


@dataclass
class Entitlement:
    id: int
    application_id: int
    sku_id: int
    type: int
    user_id: int | None = None
    guild_id: int | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    deleted: bool = False
    consumed: bool | None = None
    created_via_test_api: bool = field(default=False, repr=False)
    original_create_payload: EntitlementPayload | None = field(default=None, repr=False)
    scheduled_end_at: datetime | None = field(default=None, repr=False)
    fulfilled_at: datetime | None = None
    fulfillment_status: int = 3
    source_type: int | None = None


# Discord wire values. discord.py 2.7.1 reverses the last two names.
ACTIVE = 0
INACTIVE = 1
ENDING = 2


@dataclass
class Subscription:
    id: int
    user_id: int
    sku_ids: list[int]
    current_period_start: datetime
    current_period_end: datetime
    status: int
    period: timedelta
    entitlement_type: int
    # Discord reports the server only on the linked entitlements.
    guild_id: int | None = None
    entitlement_ids: list[int] = field(default_factory=list)
    renewal_sku_ids: list[int] | None = None
    canceled_at: datetime | None = None
    country: str | None = None
    deleted: bool = False
    latest_event: tuple[str, SubscriptionPayload] | None = None
