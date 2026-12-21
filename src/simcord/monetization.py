"""Fixture authority for application SKUs, subscriptions and entitlements."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord

from ._dpy_internals import get_state
from .backend import serializers
from .backend.errors import SetupError
from .builders import _guard_builder_operation

if TYPE_CHECKING:
    from .env import Env


def _fixture_id(env: Env, value: Any, expected: type | tuple[type, ...], label: str) -> int:
    if isinstance(value, expected):
        if value._env is not env:
            raise SetupError(f"{label} must belong to this Env")
        value = value.id
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2**64:
        raise SetupError(f"{label} must be a positive snowflake or a same-Env {label} handle")
    return value


class SKUHandle:
    """An arranged catalog entry. SDK reads are detached snapshots."""

    def __init__(self, env: Env, sku_id: int) -> None:
        self._env = env
        self._id = sku_id

    @property
    def id(self) -> int:
        return self._id

    def snapshot(self) -> discord.SKU:
        """Return a fresh real SDK model, bound to the current bot generation."""
        return discord.SKU(
            state=get_state(self._env.bot),
            data=serializers.sku_payload(self._env.backend.skus[self.id]),
        )


def _sku_ids(env: Env, skus: Sequence[SKUHandle | int]) -> list[int]:
    if not isinstance(skus, Sequence) or isinstance(skus, (str, bytes)):
        raise SetupError("skus must be a sequence of SKU handles or IDs")
    return [_fixture_id(env, sku, SKUHandle, "sku") for sku in skus]


class SubscriptionHandle:
    """Drive one user's subscription transitions explicitly in tests."""

    def __init__(self, env: Env, subscription_id: int) -> None:
        self._env = env
        self._id = subscription_id

    @property
    def id(self) -> int:
        return self._id

    @property
    def status(self) -> int:
        """Current Discord wire status (0=active, 1=inactive, 2=ending)."""
        return self._env.backend.subscriptions[self.id].status

    @property
    def current_period_start(self) -> datetime:
        """Start of the subscription's current billing period (UTC)."""
        return self._env.backend.subscriptions[self.id].current_period_start

    @property
    def current_period_end(self) -> datetime:
        """End of the subscription's current billing period (UTC)."""
        return self._env.backend.subscriptions[self.id].current_period_end

    @property
    def deleted(self) -> bool:
        """Whether ``delete()`` has been called on this subscription."""
        return self._env.backend.subscriptions[self.id].deleted

    @property
    def entitlement_ids(self) -> list[int]:
        """Return a detached list of the currently linked entitlement IDs."""
        return self._env.backend.subscriptions[self.id].entitlement_ids.copy()

    def snapshot(self) -> discord.Subscription:
        """Return a detached SDK object. Use status.value for Discord wire status."""
        return discord.Subscription(
            state=get_state(self._env.bot),
            data=serializers.subscription_payload(self._env.backend.subscriptions[self.id]),
        )

    def _require_live(self) -> None:
        if not self._env._started:
            raise SetupError("Subscription transitions require a running Env")

    async def _settle(self, dispatch: str | None = "SUBSCRIPTION_UPDATE") -> None:
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch=dispatch)

    async def activate(self) -> None:
        """Grant access after an initially inactive CREATE."""
        self._require_live()
        self._env.backend.activate_subscription(self.id)
        await self._settle()

    async def renew(
        self,
        *,
        period: timedelta | None = None,
        current_period_start: datetime | None = None,
        current_period_end: datetime | None = None,
    ) -> None:
        """Advance to the next billing period and apply any scheduled renewal SKUs."""
        self._require_live()
        self._env.backend.renew_subscription(
            self.id,
            period=period,
            current_period_start=current_period_start,
            current_period_end=current_period_end,
        )
        await self._settle()

    async def cancel(self) -> None:
        """Mark the subscription ending while keeping access open until expiry."""
        self._require_live()
        self._env.backend.cancel_subscription(self.id)
        await self._settle()

    async def resume(self) -> None:
        """Undo cancellation and return the subscription to active."""
        self._require_live()
        self._env.backend.resume_subscription(self.id)
        await self._settle()

    async def schedule_renewal_skus(self, skus: Sequence[SKUHandle | int] | None) -> None:
        """Set or clear the SKU list that takes effect on the next manual ``renew()``."""
        self._require_live()
        self._env.backend.schedule_renewal_skus(
            self.id, _sku_ids(self._env, skus) if skus is not None else None
        )
        await self._settle()

    async def upgrade(self, new_sku: SKUHandle | int) -> None:
        """Replace the current tier and its grant immediately."""
        self._require_live()
        self._env.backend.upgrade_subscription(self.id, _fixture_id(self._env, new_sku, SKUHandle, "sku"))
        await self._settle()

    async def expire(self) -> None:
        """End an active or ending subscription (natural expiry or failed renewal)."""
        self._require_live()
        self._env.backend.expire_subscription(self.id)
        await self._settle()

    async def chargeback(self) -> None:
        """Immediately revoke linked entitlements and mark the subscription inactive."""
        self._require_live()
        self._env.backend.chargeback_subscription(self.id)
        await self._settle()

    async def delete(self) -> None:
        """Remove the subscription from reporting and emit SUBSCRIPTION_DELETE."""
        self._require_live()
        self._env.backend.delete_subscription(self.id)
        await self._settle("SUBSCRIPTION_DELETE")


for _operation_name in (
    "activate",
    "renew",
    "cancel",
    "resume",
    "schedule_renewal_skus",
    "upgrade",
    "expire",
    "chargeback",
    "delete",
):
    setattr(
        SubscriptionHandle,
        _operation_name,
        _guard_builder_operation(getattr(SubscriptionHandle, _operation_name)),
    )


class EntitlementHandle:
    """Arrange live transitions without changing previously returned SDK models."""

    def __init__(self, env: Env, entitlement_id: int) -> None:
        self._env = env
        self._id = entitlement_id

    @property
    def id(self) -> int:
        return self._id

    def snapshot(self) -> discord.Entitlement:
        """Return current authoritative state as a detached real SDK object."""
        return discord.Entitlement(
            state=get_state(self._env.bot),
            data=serializers.entitlement_payload(self._env.backend.get_entitlement(self.id)),
        )

    def _require_live(self) -> None:
        if not self._env._started:
            raise SetupError("Entitlement transitions require a running Env")

    async def end(self) -> None:
        """End access now, retaining the historical entitlement and emitting UPDATE."""
        self._require_live()
        self._env.backend.end_entitlement(self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="ENTITLEMENT_UPDATE")

    async def schedule_end(self, at_or_none: datetime | None) -> None:
        """Replace or cancel a future end action; this is not a billing period."""
        self._require_live()
        self._env.backend.schedule_entitlement_end(self.id, at_or_none)
        self._env._mark_mutation()
        await self._env._settle_internal()

    async def revoke(self) -> None:
        """Revoke access with DELETE, without implying a refund."""
        self._require_live()
        self._env.backend.revoke_entitlement(self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="ENTITLEMENT_DELETE")

    async def replay_create(self) -> None:
        """Deliver the original CREATE again, without resetting authoritative state."""
        self._require_live()
        self._env.backend.replay_entitlement_create(self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="ENTITLEMENT_CREATE replay")


for _operation_name in ("end", "schedule_end", "revoke", "replay_create"):
    setattr(
        EntitlementHandle,
        _operation_name,
        _guard_builder_operation(getattr(EntitlementHandle, _operation_name)),
    )
