"""Application SKU, subscription and entitlement REST projections."""

from __future__ import annotations

from itertools import islice
from typing import Any

from ...backend import errors, serializers
from ...backend.ops.monetization import _owner_field
from .._inputs import snowflake
from ..router import RequestContext, route


def _application(ctx: RequestContext) -> None:
    if ctx.int_arg("application_id") != ctx.backend.application_id:
        raise errors.BackendError(404, 10002, "Unknown Application")


@route("GET", "/applications/{application_id}/skus")
def list_skus(ctx: RequestContext) -> Any:
    _application(ctx)
    return [serializers.sku_payload(sku) for sku in ctx.backend.skus.values()]


@route("GET", "/skus/{sku_id}/subscriptions")
def list_subscriptions(ctx: RequestContext) -> Any:
    params = ctx.query
    rows = ctx.backend.list_subscriptions(
        ctx.int_arg("sku_id"),
        params.get("user_id"),
        before=params.get("before"),
        after=params.get("after"),
        limit=params.get("limit", 50),
    )
    return [serializers.subscription_payload(sub) for sub in rows]


@route("GET", "/skus/{sku_id}/subscriptions/{subscription_id}")
def get_subscription(ctx: RequestContext) -> Any:
    sub = ctx.backend.get_subscription(
        ctx.int_arg("sku_id"), ctx.int_arg("subscription_id"), ctx.query.get("user_id")
    )
    return serializers.subscription_payload(sub)


@route("GET", "/applications/{application_id}/entitlements")
def list_entitlements(ctx: RequestContext) -> Any:
    _application(ctx)
    params = ctx.query
    limit = params.get("limit", 100)
    sku_ids = params.get("sku_ids")
    exclude_ended = params.get("exclude_ended", False)
    exclude_deleted = params.get("exclude_deleted", True)
    now = ctx.backend.clock.now()
    rows = (
        entitlement
        for entitlement in ctx.backend.iter_entitlements(
            user_id=params.get("user_id"),
            guild_id=params.get("guild_id"),
            before=params.get("before"),
            after=params.get("after"),
            newest_first="after" not in params,
        )
        if (sku_ids is None or entitlement.sku_id in sku_ids)
        and (not exclude_deleted or not entitlement.deleted)
        and (not exclude_ended or entitlement.ends_at is None or entitlement.ends_at > now)
    )
    rows = islice(rows, limit)
    return [serializers.entitlement_payload(entitlement) for entitlement in rows]


@route("GET", "/applications/{application_id}/entitlements/{entitlement_id}")
def get_entitlement(ctx: RequestContext) -> Any:
    _application(ctx)
    return serializers.entitlement_payload(ctx.backend.get_entitlement(ctx.int_arg("entitlement_id")))


@route("POST", "/applications/{application_id}/entitlements")
def create_test_entitlement(ctx: RequestContext) -> Any:
    _application(ctx)
    body = ctx.fields(
        {"sku_id": snowflake, "owner_id": _owner_field, "owner_type": _owner_field},
        required=("sku_id", "owner_id", "owner_type"),
    )
    entitlement = ctx.backend.create_test_entitlement(
        body["sku_id"],
        body["owner_id"],
        body["owner_type"],
    )
    return serializers.entitlement_payload(entitlement)


@route("DELETE", "/applications/{application_id}/entitlements/{entitlement_id}")
def delete_test_entitlement(ctx: RequestContext) -> None:
    _application(ctx)
    ctx.fields()
    ctx.backend.delete_test_entitlement(ctx.int_arg("entitlement_id"))


@route("POST", "/applications/{application_id}/entitlements/{entitlement_id}/consume")
def consume_entitlement(ctx: RequestContext) -> None:
    _application(ctx)
    ctx.fields()
    ctx.backend.consume_entitlement(ctx.int_arg("entitlement_id"))
