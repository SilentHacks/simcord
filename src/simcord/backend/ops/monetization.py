"""Application-scoped SKU catalog, subscriptions and entitlement lifecycle."""

from __future__ import annotations

import re
from collections.abc import Iterator
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import islice
from typing import TYPE_CHECKING

from sortedcontainers import SortedList

from .. import errors, serializers
from ..models import SKU, Entitlement, Subscription
from ..models.monetization import ACTIVE, ENDING, INACTIVE
from .base import BackendBase

if TYPE_CHECKING:
    from discord.types.sku import Entitlement as EntitlementPayload


def _snowflake(value: int | None, name: str) -> None:
    if value is not None and (
        isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 1 << 64
    ):
        raise errors.SetupError(f"{name} must be a positive 64-bit snowflake")


def _owner_field(value: int | str, name: str) -> int:
    try:
        if isinstance(value, (bool, float)) or not isinstance(value, (int, str)):
            raise ValueError
        parsed = int(value)
        if not (parsed in (1, 2) if name == "owner_type" else 0 < parsed < 1 << 64):
            raise ValueError
        return parsed
    except (TypeError, ValueError):
        code, description = (
            ("ENUM_TYPE_COERCE", "a valid enum value")
            if name == "owner_type"
            else ("NUMBER_TYPE_COERCE", "snowflake")
        )
        raise errors.invalid_form_body(
            errors={name: {"_errors": [{"code": code, "message": f'Value "{value}" is not {description}.'}]}}
        ) from None


def _time(value: datetime | None, name: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise errors.SetupError(f"{name} must be an aware datetime")
    return value.astimezone(UTC)


def _validate_entitlement_type(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value not in range(1, 9):
        raise errors.SetupError("entitlement type must be a Discord entitlement type (1-8)")


class MonetizationMixin(BackendBase):
    def create_sku(
        self,
        name: str,
        *,
        type: int = 5,
        flags: int = 0,
        id: int | None = None,
        slug: str | None = None,
    ) -> SKU:
        if isinstance(type, bool) or not isinstance(type, int) or type not in (2, 3, 5, 6):
            raise errors.SetupError(
                "SKU type must be durable (2), consumable (3), subscription (5), or subscription group (6)"
            )
        if not isinstance(name, str) or not name.strip():
            raise errors.SetupError("SKU name must be a nonempty string")
        if isinstance(flags, bool) or not isinstance(flags, int) or flags < 0:
            raise errors.SetupError("SKU flags must be a nonnegative integer")
        if slug is not None and (not isinstance(slug, str) or not slug):
            raise errors.SetupError("SKU slug must be a nonempty string")
        _snowflake(id, "id")
        slug = slug if slug is not None else re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "sku"
        sku_id = self.snowflake() if id is None else self.reserve_id(id)
        sku = SKU(sku_id, self.application_id, type, name, slug, flags)
        self.skus[sku.id] = sku
        return sku

    def get_sku(self, sku_id: int) -> SKU:
        sku = self.skus.get(sku_id)
        if sku is None:
            raise errors.unknown_sku()
        return sku

    def get_entitlement(self, entitlement_id: int) -> Entitlement:
        entitlement = self.entitlements.get(entitlement_id)
        if entitlement is None:
            raise errors.unknown_entitlement()
        return entitlement

    def _insert_entitlement(
        self,
        sku_id: int,
        *,
        user_id: int | None = None,
        guild_id: int | None = None,
        type: int | None = None,
        id: int | None = None,
        starts_at: datetime | None = None,
        ends_at: datetime | None = None,
        deleted: bool = False,
        consumed: bool = False,
        scheduled_end_at: datetime | None = None,
        created_via_test_api: bool = False,
    ) -> Entitlement:
        sku = self.get_sku(sku_id)
        if sku.type == 6:
            raise errors.SetupError("subscription groups cannot be granted")
        _snowflake(id, "id")
        _snowflake(user_id, "user_id")
        _snowflake(guild_id, "guild_id")
        if user_id is None and guild_id is None:
            raise errors.SetupError("an entitlement needs a user or guild owner")
        if type is None:
            type = 8 if sku.type == 5 else 1
        _validate_entitlement_type(type)
        if not isinstance(deleted, bool) or not isinstance(consumed, bool):
            raise errors.SetupError("deleted and consumed must be booleans")
        starts_at = _time(starts_at, "starts_at")
        ends_at = _time(ends_at, "ends_at")
        scheduled_end_at = _time(scheduled_end_at, "scheduled_end_at")
        if starts_at is not None and ends_at is not None and ends_at < starts_at:
            raise errors.SetupError("ends_at cannot precede starts_at")
        if consumed and sku.type != 3:
            raise errors.SetupError("only consumable entitlements can be consumed")
        if scheduled_end_at is not None:
            self._validate_entitlement_schedule(
                sku, starts_at, ends_at, deleted, consumed, created_via_test_api, scheduled_end_at
            )
        entitlement_id = self.snowflake() if id is None else self.reserve_id(id)
        entitlement = Entitlement(
            id=entitlement_id,
            application_id=self.application_id,
            sku_id=sku_id,
            type=type,
            user_id=user_id,
            guild_id=guild_id,
            starts_at=starts_at,
            ends_at=ends_at,
            deleted=deleted,
            consumed=consumed if sku.type == 3 or created_via_test_api else None,
            created_via_test_api=created_via_test_api,
            scheduled_end_at=scheduled_end_at,
            fulfilled_at=self.clock.now(),
            fulfillment_status=6 if deleted or (ends_at is not None and ends_at <= self.clock.now()) else 3,
            source_type=10 if type == 4 else 9 if type == 1 and sku.type == 5 else None,
        )
        self.entitlements[entitlement.id] = entitlement
        self._entitlement_ids.add(entitlement.id)
        self._entitlement_order[entitlement.id] = self._registration_order()
        if user_id is not None:
            self._entitlement_users.setdefault(user_id, {})[entitlement.id] = entitlement
        if guild_id is not None:
            self._entitlement_guilds.setdefault(guild_id, {})[entitlement.id] = entitlement
        self._schedule_entitlement(entitlement)
        return entitlement

    def iter_entitlements(
        self,
        *,
        user_id: int | None = None,
        guild_id: int | None = None,
        before: int | None = None,
        after: int | None = None,
        newest_first: bool = True,
    ) -> Iterator[Entitlement]:
        if user_id is not None:
            ids = SortedList(self._entitlement_users.get(user_id, {}))
        elif guild_id is not None:
            ids = SortedList(self._entitlement_guilds.get(guild_id, {}))
        else:
            ids = self._entitlement_ids
        return (
            self.entitlements[entitlement_id]
            for entitlement_id in ids.irange(after, before, inclusive=(False, False), reverse=newest_first)
            if (user_id is None or self.entitlements[entitlement_id].user_id == user_id)
            and (guild_id is None or self.entitlements[entitlement_id].guild_id == guild_id)
        )

    def seed_entitlement(
        self,
        sku_id: int,
        *,
        user_id: int | None = None,
        guild_id: int | None = None,
        type: int | None = None,
        id: int | None = None,
        starts_at: datetime | None = None,
        ends_at: datetime | None = None,
        deleted: bool = False,
        consumed: bool = False,
        scheduled_end_at: datetime | None = None,
    ) -> Entitlement:
        return self._insert_entitlement(
            sku_id,
            user_id=user_id,
            guild_id=guild_id,
            type=type,
            id=id,
            starts_at=starts_at,
            ends_at=ends_at,
            deleted=deleted,
            consumed=consumed,
            scheduled_end_at=scheduled_end_at,
        )

    def grant_entitlement(
        self,
        sku_id: int,
        *,
        user_id: int | None = None,
        guild_id: int | None = None,
        type: int | None = None,
        id: int | None = None,
        starts_at: datetime | None = None,
        scheduled_end_at: datetime | None = None,
    ) -> Entitlement:
        starts_at = _time(starts_at, "starts_at")
        if starts_at is not None and starts_at < self.clock.now():
            raise errors.SetupError("historical grants belong in seed_entitlement")
        entitlement = self._insert_entitlement(
            sku_id,
            user_id=user_id,
            guild_id=guild_id,
            type=type,
            id=id,
            starts_at=starts_at,
            scheduled_end_at=scheduled_end_at,
        )
        self._emit_entitlement_create(entitlement)
        return entitlement

    def _emit_entitlement_create(self, entitlement: Entitlement) -> None:
        payload = serializers.entitlement_payload(entitlement)
        entitlement.original_create_payload = deepcopy(payload)
        self.emit("ENTITLEMENT_CREATE", payload)

    def _validate_entitlement_schedule(
        self,
        sku: SKU,
        starts_at: datetime | None,
        ends_at: datetime | None,
        deleted: bool,
        consumed: bool,
        test_api: bool,
        at: datetime,
    ) -> None:
        if sku.type != 5 or test_api or deleted or consumed or ends_at is not None:
            raise errors.SetupError("only unended, non-test subscription grants can have a scheduled end")
        if at <= self.clock.now() or (starts_at is not None and at <= starts_at):
            raise errors.SetupError("scheduled_end_at must follow now and starts_at")

    def schedule_entitlement_end(self, entitlement_id: int, at: datetime | None) -> None:
        entitlement = self.get_entitlement(entitlement_id)
        at = _time(at, "scheduled_end_at")
        if at is not None:
            self._validate_entitlement_schedule(
                self.get_sku(entitlement.sku_id),
                entitlement.starts_at,
                entitlement.ends_at,
                entitlement.deleted,
                bool(entitlement.consumed),
                entitlement.created_via_test_api,
                at,
            )
        entitlement.scheduled_end_at = at
        self._schedule_entitlement(entitlement)

    def end_entitlement(self, entitlement_id: int) -> None:
        entitlement = self.get_entitlement(entitlement_id)
        if self.get_sku(entitlement.sku_id).type != 5 or entitlement.created_via_test_api:
            raise errors.SetupError("only non-test subscription grants can end; revoke other grants")
        now = self.clock.now()
        if entitlement.deleted or (entitlement.starts_at is not None and entitlement.starts_at > now):
            raise errors.SetupError("only started, nondeleted subscription grants can end")
        entitlement.scheduled_end_at = None
        self._schedule_entitlement(entitlement)
        if entitlement.ends_at is not None and entitlement.ends_at <= now:
            return
        prior_status = entitlement.fulfillment_status
        entitlement.ends_at = now
        entitlement.fulfillment_status = 6
        # The observed upgrade UPDATE is a snapshot, not the committed REST status.
        payload = {**serializers.entitlement_payload(entitlement), "fulfillment_status": prior_status}
        self.emit("ENTITLEMENT_UPDATE", payload)

    def revoke_entitlement(self, entitlement_id: int) -> None:
        entitlement = self.get_entitlement(entitlement_id)
        entitlement.scheduled_end_at = None
        self._schedule_entitlement(entitlement)
        if entitlement.deleted:
            return
        entitlement.deleted = True
        entitlement.fulfillment_status = 6
        self.emit("ENTITLEMENT_DELETE", serializers.entitlement_payload(entitlement))

    def replay_entitlement_create(self, entitlement_id: int) -> None:
        original = self.get_entitlement(entitlement_id).original_create_payload
        if original is None:
            raise errors.SetupError("seeded entitlements have no original CREATE event to replay")
        self.emit("ENTITLEMENT_CREATE", deepcopy(original))

    def _schedule_entitlement(self, entitlement: Entitlement) -> None:
        self._entitlement_deadlines.set(
            entitlement.id, entitlement.scheduled_end_at, (self._entitlement_order[entitlement.id],)
        )

    def next_entitlement_deadline(self) -> datetime | None:
        return self._entitlement_deadlines.next()

    def process_entitlement_deadlines(self) -> None:
        now = self.clock.now()
        with self._entitlement_deadlines.due(now) as due:
            for entitlement_id in due:
                entitlement = self.entitlements.get(entitlement_id)
                if (
                    entitlement is not None
                    and entitlement.scheduled_end_at is not None
                    and entitlement.scheduled_end_at <= now
                ):
                    self.end_entitlement(entitlement.id)

    def interaction_entitlements(
        self,
        user_id: int,
        guild_id: int | None = None,
    ) -> list[EntitlementPayload]:
        """Access in this invocation, not purchaser history or target-user access.

        Discord's order across guild and user entitlements varies between recordings.
        """
        # Access-state filtering is an explicit simulator policy; official docs
        # define the owner selection but do not enumerate these temporal edges.
        now = self.clock.now()
        return [
            serializers.entitlement_payload(e, interaction=True)
            for e in (
                *(self._entitlement_guilds.get(guild_id, {}).values() if guild_id is not None else ()),
                *(e for e in self._entitlement_users.get(user_id, {}).values() if e.guild_id is None),
            )
            if (e.guild_id == guild_id if e.guild_id is not None else e.user_id == user_id)
            and not e.deleted
            and not e.consumed
            and (e.starts_at is None or e.starts_at <= now)
            and (e.ends_at is None or e.ends_at > now)
        ]

    def create_test_entitlement(self, sku_id: int, owner_id: int | str, owner_type: int | str) -> Entitlement:
        # Preserve raw field values for Discord's structured coercion errors.
        owner_type = _owner_field(owner_type, "owner_type")
        owner_id = _owner_field(owner_id, "owner_id")
        sku = self.skus.get(sku_id)
        if sku is None:
            raise errors.unknown_sku(status=400)
        scope = sku.flags & (128 | 256)
        if sku.type != 5 or scope != (128 if owner_type == 1 else 256):
            # Zero/both scope bits are uncalibrated, fail-fast simulator policy.
            raise errors.invalid_sku()
        if any(
            self.get_sku(e.sku_id).type == 5
            and not e.deleted
            and (e.ends_at is None or e.ends_at > self.clock.now())
            and (e.guild_id == owner_id if owner_type == 1 else e.guild_id is None and e.user_id == owner_id)
            for e in (
                self._entitlement_guilds.get(owner_id, {})
                if owner_type == 1
                else self._entitlement_users.get(owner_id, {})
            ).values()
        ):
            raise errors.entitlement_already_granted()
        entitlement = self._insert_entitlement(
            sku_id,
            guild_id=owner_id if owner_type == 1 else None,
            user_id=owner_id if owner_type == 2 else self.bot_user.id,
            type=8,
            created_via_test_api=True,
        )
        self._emit_entitlement_create(entitlement)
        return entitlement

    def delete_test_entitlement(self, entitlement_id: int) -> None:
        entitlement = self.get_entitlement(entitlement_id)
        if entitlement.deleted:
            raise errors.unknown_entitlement()
        if not entitlement.created_via_test_api and entitlement.type != 4:
            raise errors.not_sandbox_entitlement()
        self.revoke_entitlement(entitlement_id)

    def consume_entitlement(self, entitlement_id: int) -> None:
        entitlement = self.get_entitlement(entitlement_id)
        if entitlement.deleted:
            raise errors.unknown_entitlement()
        if self.get_sku(entitlement.sku_id).type != 3:
            raise errors.not_consumable()
        if entitlement.consumed:
            raise errors.entitlement_already_consumed()
        entitlement.consumed = True
        self.emit("ENTITLEMENT_UPDATE", serializers.entitlement_payload(entitlement))

    def _validate_subscription_skus(self, sku_ids: list[int], guild_id: int | None) -> None:
        if not sku_ids or len(set(sku_ids)) != len(sku_ids):
            raise errors.SetupError("a subscription needs one or more distinct SKUs")
        for sku_id in sku_ids:
            sku = self.get_sku(sku_id)
            if sku.type != 5:
                raise errors.SetupError("subscriptions require subscription SKUs")
            scope = sku.flags & (128 | 256)
            if guild_id is None and scope == 128:
                raise errors.SetupError("user subscriptions cannot use guild-only SKUs")
            if guild_id is not None and scope == 256:
                raise errors.SetupError("guild subscriptions cannot use user-only SKUs")

    def create_subscription(
        self,
        sku_id: int,
        user_id: int,
        *,
        guild_id: int | None = None,
        live: bool,
        period: timedelta,
        status: int,
        renewal_sku_ids: list[int] | None,
        country: str | None,
        id: int | None,
        entitlement_type: int,
        canceled_at: datetime | None = None,
        current_period_start: datetime | None = None,
        current_period_end: datetime | None = None,
    ) -> Subscription:
        self._validate_subscription_skus([sku_id], guild_id)
        if renewal_sku_ids is not None:
            self._validate_subscription_skus(renewal_sku_ids, guild_id)
        if not isinstance(period, timedelta) or period <= timedelta():
            raise errors.SetupError("period must be a positive timedelta")
        if type(status) is not int or status not in (ACTIVE, INACTIVE, ENDING):
            raise errors.SetupError("status must be 0 (active), 1 (inactive) or 2 (ending)")
        if country is not None and not isinstance(country, str):
            raise errors.SetupError("country must be a string")
        _validate_entitlement_type(entitlement_type)
        _snowflake(user_id, "user_id")
        _snowflake(guild_id, "guild_id")
        now = self.clock.now()
        start = _time(current_period_start, "current_period_start")
        end = _time(current_period_end, "current_period_end")
        canceled_at = _time(canceled_at, "canceled_at")
        if status == ENDING and canceled_at is None:
            canceled_at = now
        if status == ACTIVE and canceled_at is not None:
            raise errors.SetupError("an active subscription cannot have canceled_at")
        historical = not live and status == INACTIVE
        if start is None:
            start = min(now, (end or now) - period) if historical else now
        if end is None:
            end = start + period
        if status == ENDING and end <= now:
            raise errors.SetupError("an ending subscription requires a future current_period_end")
        if status == ACTIVE and end <= now:
            raise errors.SetupError("an active subscription requires a future current_period_end")
        if start >= end or start > now:
            raise errors.SetupError(
                "current_period_start must precede current_period_end and cannot be future"
            )

        sub = Subscription(
            id=self.snowflake() if id is None else self.reserve_id(id),
            user_id=user_id,
            sku_ids=[sku_id],
            current_period_start=start,
            current_period_end=end,
            status=status,
            period=period,
            entitlement_type=entitlement_type,
            guild_id=guild_id,
            renewal_sku_ids=list(renewal_sku_ids) if renewal_sku_ids is not None else None,
            canceled_at=canceled_at,
            country=country,
        )
        self.subscriptions[sub.id] = sub
        self._subscription_users.setdefault(user_id, SortedList()).add(sub.id)
        if historical or status != INACTIVE:
            self._link_entitlements(sub, start, ends_at=min(now, end) if historical else None)
        if live:
            self._emit_subscription("SUBSCRIPTION_CREATE", sub)
        return sub

    def _link_entitlements(
        self, sub: Subscription, start: datetime, *, ends_at: datetime | None = None
    ) -> None:
        sub.entitlement_ids = [
            self._insert_entitlement(
                sku_id,
                user_id=sub.user_id,
                guild_id=sub.guild_id,
                type=sub.entitlement_type,
                starts_at=start,
                ends_at=ends_at,
            ).id
            for sku_id in sub.sku_ids
        ]

    def _emit_linked_creates(self, sub: Subscription) -> None:
        for entitlement_id in sub.entitlement_ids:
            self._emit_entitlement_create(self.entitlements[entitlement_id])

    def list_subscriptions(
        self, sku_id: int, user_id: int | None, *, before: int | None, after: int | None, limit: int
    ) -> list[Subscription]:
        if self.get_sku(sku_id).type != 5:
            raise errors.invalid_sku()
        if user_id is None:
            raise errors.invalid_form_body("user_id is required")
        ids = self._subscription_users.get(user_id)
        if ids is None:
            return []
        # discord.py advances before from the first item and after from the last.
        # Take the nearest matching rows, then return both directions ascending.
        matches = (
            sub
            for key in ids.irange(after, before, inclusive=(False, False), reverse=before is not None)
            if not (sub := self.subscriptions[key]).deleted and sku_id in sub.sku_ids
        )
        page = list(islice(matches, limit))
        if before is not None:
            page.reverse()
        return page

    def get_subscription(self, sku_id: int, subscription_id: int, user_id: int | None) -> Subscription:
        if user_id is None:
            # Recorded for subscriptions that exist. discord.py never sends user_id here.
            raise errors.unknown_user(status=400)
        self.get_sku(sku_id)
        sub = self.subscriptions.get(subscription_id)
        if sub is None or sub.deleted or sub.user_id != user_id or sku_id not in sub.sku_ids:
            raise errors.BackendError(404, 0, "Unknown Subscription")
        return sub

    def _require_subscription(self, subscription_id: int, *statuses: int) -> Subscription:
        sub = self.subscriptions[subscription_id]
        if sub.deleted or sub.status not in statuses:
            raise errors.SetupError("subscription cannot make this transition in its current state")
        return sub

    def _emit_subscription(self, event: str, sub: Subscription) -> None:
        payload = serializers.subscription_payload(sub)
        sub.latest_event = event, deepcopy(payload)
        self.emit(event, payload)

    def replay_subscription_event(self, subscription_id: int) -> None:
        latest = self.subscriptions[subscription_id].latest_event
        if latest is None:
            raise errors.SetupError("this seeded subscription has no event to replay")
        event, payload = latest
        self.emit(event, deepcopy(payload))

    def activate_subscription(self, subscription_id: int) -> None:
        sub = self._require_subscription(subscription_id, INACTIVE)
        if sub.entitlement_ids:
            raise errors.SetupError("only a subscription awaiting its first grant can activate")
        now = self.clock.now()
        if now >= sub.current_period_end:
            sub.current_period_start = now
            sub.current_period_end = now + sub.period
        sub.status = ACTIVE
        self._link_entitlements(sub, sub.current_period_start)
        self._emit_linked_creates(sub)
        self._emit_subscription("SUBSCRIPTION_UPDATE", sub)

    def renew_subscription(
        self,
        subscription_id: int,
        *,
        period: timedelta | None = None,
        current_period_start: datetime | None = None,
        current_period_end: datetime | None = None,
    ) -> None:
        sub = self._require_subscription(subscription_id, ACTIVE)
        next_period = sub.period if period is None else period
        if not isinstance(next_period, timedelta) or next_period <= timedelta():
            raise errors.SetupError("period must be a positive timedelta")
        now = self.clock.now()
        start = _time(current_period_start, "current_period_start")
        end = _time(current_period_end, "current_period_end")
        if start is None:
            start = now if now >= sub.current_period_end else sub.current_period_end
        if end is None:
            end = start + next_period
        if start >= end:
            raise errors.SetupError("current_period_start must precede current_period_end")
        sub.period = next_period
        sub.current_period_start = start
        sub.current_period_end = end
        if sub.renewal_sku_ids is not None:
            self._replace_subscription_skus(sub, sub.renewal_sku_ids)
        self._emit_subscription("SUBSCRIPTION_UPDATE", sub)

    def cancel_subscription(self, subscription_id: int) -> None:
        sub = self._require_subscription(subscription_id, ACTIVE)
        sub.status = ENDING
        sub.canceled_at = self.clock.now()
        self._emit_subscription("SUBSCRIPTION_UPDATE", sub)

    def resume_subscription(self, subscription_id: int) -> None:
        sub = self._require_subscription(subscription_id, ENDING)
        sub.status = ACTIVE
        sub.canceled_at = None
        self._emit_subscription("SUBSCRIPTION_UPDATE", sub)

    def schedule_renewal_skus(self, subscription_id: int, sku_ids: list[int] | None) -> None:
        sub = self._require_subscription(subscription_id, ACTIVE)
        if sku_ids is not None:
            self._validate_subscription_skus(sku_ids, sub.guild_id)
            sub.renewal_sku_ids = list(sku_ids)
        else:
            sub.renewal_sku_ids = None
        self._emit_subscription("SUBSCRIPTION_UPDATE", sub)

    def _close_linked_entitlements(self, sub: Subscription, *, revoke: bool = False) -> None:
        now = self.clock.now()
        for entitlement_id in sub.entitlement_ids:
            grant = self.get_entitlement(entitlement_id)
            if grant.deleted:
                continue
            if revoke:
                self.revoke_entitlement(entitlement_id)
            elif grant.ends_at is None or grant.ends_at > now:
                self.end_entitlement(entitlement_id)

    def _replace_subscription_skus(self, sub: Subscription, sku_ids: list[int]) -> None:
        self._close_linked_entitlements(sub)
        sub.sku_ids = list(sku_ids)
        sub.renewal_sku_ids = None
        self._link_entitlements(sub, self.clock.now())
        self._emit_linked_creates(sub)

    def upgrade_subscription(self, subscription_id: int, sku_id: int) -> None:
        sub = self._require_subscription(subscription_id, ACTIVE)
        self._validate_subscription_skus([sku_id], sub.guild_id)
        now = self.clock.now()
        sub.current_period_start = now
        sub.current_period_end = now + sub.period
        self._replace_subscription_skus(sub, [sku_id])
        self._emit_subscription("SUBSCRIPTION_UPDATE", sub)

    def end_subscription(self, subscription_id: int, *, revoke: bool = False) -> None:
        sub = self._require_subscription(subscription_id, ACTIVE, ENDING)
        sub.status = INACTIVE
        self._close_linked_entitlements(sub, revoke=revoke)
        self._emit_subscription("SUBSCRIPTION_UPDATE", sub)

    def delete_subscription(self, subscription_id: int) -> None:
        sub = self._require_subscription(subscription_id, ACTIVE, ENDING, INACTIVE)
        sub.deleted = True
        self._emit_subscription("SUBSCRIPTION_DELETE", sub)
