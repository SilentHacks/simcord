from datetime import datetime, timedelta, timezone

import discord
import pytest

import simcord
from simcord.backend import serializers
from simcord.http import router


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"user_id": 0},
        {"user_id": 1 << 64},
        {"user_id": -1},
        {"user_id": True},
        {"user_id": "1_2"},
        {"user_id": "abc"},
        {"user_id": 1, "limit": 0},
        {"user_id": 1, "limit": 101},
        {"user_id": 1, "limit": 1.5},
        {"user_id": 1, "before": 2, "after": 3},
        {"user_id": 1, "before": "no"},
        {"user_id": 1, "after": -1},
    ],
)
def test_invalid_subscription_query(params):
    backend = simcord.Backend()
    sku = backend.create_sku("Premium")
    with pytest.raises(simcord.BackendError) as error:
        router.dispatch(backend, "GET", f"/skus/{sku.id}/subscriptions", params=params)
    assert (error.value.status, error.value.code) == (400, 50035)


def test_subscription_routes_validate_sku_and_detail_membership():
    backend = simcord.Backend()
    sku = backend.create_sku("Premium")
    for path in ("/skus/1/subscriptions", "/skus/1/subscriptions/5"):
        with pytest.raises(simcord.BackendError) as error:
            router.dispatch(backend, "GET", path, params={"user_id": 1})
        assert (error.value.status, error.value.code) == (404, 10027)
    for kind in (2, 3, 6):
        invalid = backend.create_sku("Other", type=kind)
        with pytest.raises(simcord.BackendError) as error:
            router.dispatch(backend, "GET", f"/skus/{invalid.id}/subscriptions", params={"user_id": 1})
        assert error.value.status == 400
    with pytest.raises(simcord.BackendError) as error:
        router.dispatch(backend, "GET", f"/skus/{sku.id}/subscriptions/5", params={"user_id": 1})
    assert error.value.status == 404


def test_subscription_validation_precedes_insertion_and_reservation():
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    other = simcord.Env(discord.Client(intents=discord.Intents.none()))
    sku = env.create_sku("Premium", flags=discord.SKUFlags(user_subscription=True))
    durable = env.create_sku("Durable", type=discord.SKUType.durable)
    for fields in (
        {"period": timedelta()},
        {"status": True},
        {"status": 3},
        {"current_period_start": datetime(2026, 1, 1)},
        {"current_period_start": env.now(), "current_period_end": env.now()},
        {"entitlement_type": 0},
        {"renewal_sku_ids": [other.create_sku("Other")]},
        {"renewal_sku_ids": [durable.id]},
        {"renewal_sku_ids": []},
    ):
        with pytest.raises(simcord.SetupError):
            env.seed_subscription(sku, 123, id=55, **fields)
    with pytest.raises(simcord.SetupError):
        env.seed_subscription(sku, other.create_user("Elsewhere"))
    with pytest.raises(simcord.SetupError):
        env.seed_subscription(durable, 123)
    assert not env.backend.subscriptions and not env.backend.entitlements
    assert env.seed_subscription(sku.id, 123, id=55).id == 55


def test_seeding_projects_utc_and_entitlements_omit_subscription_id():
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    backend = env.backend
    sku = env.create_sku("Premium", flags=discord.SKUFlags(user_subscription=True))
    local = env.now().astimezone(timezone(timedelta(hours=-6)))
    sub = env.seed_subscription(sku, 123, status=2, canceled_at=local, current_period_start=local)
    raw = serializers.subscription_payload(backend.subscriptions[sub.id])
    assert raw["canceled_at"] == raw["current_period_start"] == env.now().isoformat()
    assert "country" not in raw
    sub.entitlement_ids.clear()
    assert len(sub.entitlement_ids) == 1
    assert "subscription_id" not in backend.interaction_entitlements(123)[0]
    for grant in (
        backend.create_test_entitlement(sku.id, 124, 2),
        backend.grant_entitlement(backend.create_sku("One-time", type=2).id, user_id=125),
        backend.seed_entitlement(sku.id, user_id=126),
    ):
        assert "subscription_id" not in serializers.entitlement_payload(grant)


@pytest.mark.parametrize("status, label", [(0, "active"), (2, "ending")])
@pytest.mark.parametrize("seconds_ago", [0, 1])
def test_expired_period_requires_inactive_history(status, label, seconds_ago):
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    sku = env.create_sku("Premium", flags=discord.SKUFlags(user_subscription=True))
    end = env.now() - timedelta(seconds=seconds_ago)
    with pytest.raises(
        simcord.SetupError, match=f"an {label} subscription requires a future current_period_end"
    ):
        env.seed_subscription(sku, 123, id=55, status=status, current_period_end=end)
    assert not env.backend.entitlements and not env.backend.subscriptions
    sub = env.seed_subscription(sku, 123, id=55, status=1, current_period_end=end)
    assert env.get_entitlement(sub.entitlement_ids[0]).snapshot().ends_at == end
    assert env.get_subscription(55).entitlement_ids == sub.entitlement_ids
    with pytest.raises(simcord.SetupError, match="no subscription"):
        env.get_subscription(56)


def test_guild_subscriptions_reject_user_only_skus_and_link_both_owners():
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    guild = env.create_guild()
    server = env.create_sku("Guild")
    personal = env.create_sku("User", flags=discord.SKUFlags(user_subscription=True))
    with pytest.raises(simcord.SetupError, match="user-only"):
        env.seed_subscription(personal, 123, guild=guild)
    with pytest.raises(simcord.SetupError, match="user-only"):
        env.seed_subscription(server, 123, guild=guild, renewal_sku_ids=[personal])
    sub = env.seed_subscription(server, 123, guild=guild)
    with pytest.raises(simcord.SetupError, match="user-only"):
        env.backend.upgrade_subscription(sub.id, personal.id)
    with pytest.raises(simcord.SetupError, match="user-only"):
        env.backend.schedule_renewal_skus(sub.id, [personal.id])
    grant = env.get_entitlement(sub.entitlement_ids[0]).snapshot()
    assert (grant.user_id, grant.guild_id) == (123, guild.id)
    assert "guild_id" not in serializers.subscription_payload(env.backend.subscriptions[sub.id])


def test_user_scope_and_detached_renewal_skus():
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    guild = env.create_sku("Guild")
    user = env.create_sku("User", flags=discord.SKUFlags(user_subscription=True))
    with pytest.raises(simcord.SetupError, match="guild-only"):
        env.seed_subscription(guild, 123)
    with pytest.raises(simcord.SetupError, match="guild-only"):
        env.seed_subscription(user, 123, renewal_sku_ids=[guild.id])
    backend = env.backend
    renewal = [env.create_sku("Unscoped", flags=discord.SKUFlags()).id]
    sub = backend.create_subscription(
        user.id,
        123,
        live=False,
        period=timedelta(days=30),
        status=0,
        renewal_sku_ids=renewal,
        country=None,
        id=None,
        entitlement_type=1,
    )
    expected = renewal.copy()
    target_id = expected[0]
    renewal.clear()
    assert sub.renewal_sku_ids == expected
    with pytest.raises(simcord.SetupError, match="guild-only"):
        backend.upgrade_subscription(sub.id, guild.id)
    with pytest.raises(simcord.SetupError, match="guild-only"):
        backend.schedule_renewal_skus(sub.id, [guild.id])
    backend.schedule_renewal_skus(sub.id, expected)
    expected.clear()
    assert sub.renewal_sku_ids == [target_id]
