"""Access and reporting agree across real SDK reads, interactions and events."""

from datetime import timedelta

import discord
import pytest


async def test_subscription_access_tracks_linked_grants_through_tier_changes(env, alice, channel):
    seen = []
    events = []

    @env.bot.listen("on_interaction")
    async def observe(interaction):
        seen.append([(e.sku_id, e.id) for e in interaction.entitlements])

    @env.bot.listen("on_entitlement_update")
    async def ended(entitlement):
        events.append(("end", entitlement.id, entitlement.ends_at))

    @env.bot.listen("on_entitlement_create")
    async def granted(entitlement):
        events.append(("grant", entitlement.id, entitlement.ends_at))

    basic = env.create_sku("Basic", flags=discord.SKUFlags(user_subscription=True))
    plus = env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True))
    sub = await env.create_subscription(basic, alice, period=timedelta(seconds=10))
    (first,) = sub.entitlement_ids
    await alice.slash(channel, "assign")
    await env.advance_time(2)
    upgraded_at = env.now()
    await sub.upgrade(plus)
    assert sub.snapshot().current_period_start == upgraded_at
    assert sub.snapshot().current_period_end == upgraded_at + timedelta(seconds=10)
    (second,) = sub.entitlement_ids
    with pytest.raises(discord.NotFound):
        await basic.snapshot().fetch_subscription(sub.id)
    assert (await plus.snapshot().fetch_subscription(sub.id)).entitlement_ids == [second]
    await sub.schedule_renewal_skus([basic])
    await alice.slash(channel, "assign")
    assert sub.snapshot().renewal_sku_ids == [basic.id]
    await env.advance_time(8)
    assert sub.entitlement_ids == [second]
    assert sub.snapshot().current_period_start == upgraded_at
    await env.advance_time(2)
    # Advancing the virtual clock does not trigger automatic renewal.
    assert sub.snapshot().current_period_start == upgraded_at
    await sub.renew()
    assert sub.snapshot().current_period_start == env.now()
    renewed_at = env.now()
    (third,) = sub.entitlement_ids
    await sub.cancel()
    await alice.slash(channel, "assign")
    await env.advance_time(10)
    await sub.expire()
    await alice.slash(channel, "assign")

    assert seen == [[(basic.id, first)], [(plus.id, second)], [(basic.id, third)], []]
    assert events == [
        ("grant", first, None),
        ("end", first, upgraded_at),
        ("grant", second, None),
        ("end", second, renewed_at),
        ("grant", third, None),
        ("end", third, env.now()),
    ]
    for key in (first, second, third):
        raw = await env.bot.http.get_entitlement(env.bot.application_id, key)
        assert "subscription_id" not in raw
        assert raw["type"] == 1 and not raw["deleted"]
    history = await env.bot.http.get_sku_subscription(basic.id, sub.id)
    assert history["renewal_sku_ids"] is None
    assert history["entitlement_ids"] == [str(third)]


async def test_reporting_paginates_both_ways_without_duplicates_or_cross_user_leaks(env, alice):
    premium = env.create_sku("Premium", flags=discord.SKUFlags(user_subscription=True))
    other = env.create_sku("Other", flags=discord.SKUFlags(user_subscription=True))
    expected = []
    for key in range(330, 100, -1):
        if key == 201:
            await env.seed_subscription(premium, alice, id=key).delete()
        elif key == 202:
            env.seed_subscription(premium, 1234, id=key)
        elif key == 203:
            env.seed_subscription(other, alice, id=key)
        else:
            expected.append(env.seed_subscription(premium, alice, status=key % 3, id=key).id)
    expected.reverse()
    sku = premium.snapshot()
    default = await env.bot.http.list_sku_subscriptions(sku.id, user_id=alice.id)
    assert [int(row["id"]) for row in default] == expected[:50]
    assert [s.id async for s in sku.subscriptions(limit=None, user=alice)] == expected
    assert [s.id async for s in sku.subscriptions(limit=None, user=alice, after=discord.Object(id=150))] == [
        key for key in expected if key > 150
    ]
    # The SDK emits ascending pages, advancing backwards from each page's first ID.
    assert [
        s.id async for s in sku.subscriptions(limit=None, user=alice, before=discord.Object(id=330))
    ] == expected[-101:-1] + expected[-201:-101] + expected[:-201]
    with pytest.raises(discord.NotFound):
        await sku.fetch_subscription(201)
    with pytest.raises(discord.NotFound):
        await sku.fetch_subscription(203)


async def test_subscription_detail_fault_allows_list_reconciliation(env, alice):
    premium = env.create_sku("Premium", flags=discord.SKUFlags(user_subscription=True))
    sub = await env.create_subscription(premium, alice)
    await sub.cancel()
    (sku,) = await env.bot.fetch_skus()
    env.inject_error("GET", "/skus/*/subscriptions/*", status=400, code=10013)
    with pytest.raises(discord.HTTPException) as error:
        await sku.fetch_subscription(sub.id)
    assert (error.value.status, error.value.code) == (400, 10013)
    assert [(s.id, s.status.value) async for s in sku.subscriptions(user=alice)] == [(sub.id, 2)]
    assert (await sku.fetch_subscription(sub.id)).canceled_at == env.now()
