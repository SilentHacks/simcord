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
    assert [item async for item in basic.snapshot().subscriptions(user=alice)] == []
    assert [item.entitlement_ids async for item in plus.snapshot().subscriptions(user=alice)] == [[second]]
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
    await sub.end()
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
    (history,) = await env.bot.http.list_sku_subscriptions(basic.id, user_id=alice.id)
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


@pytest.mark.parametrize("known", [True, False])
async def test_subscription_detail_always_fails_without_a_user(env, alice, known):
    premium = env.create_sku("Premium", flags=discord.SKUFlags(user_subscription=True))
    sub = await env.create_subscription(premium, alice)
    # discord.py 2.7.1 has no way to send the user ID here.
    with pytest.raises(discord.HTTPException) as error:
        await premium.snapshot().fetch_subscription(sub.id if known else 5)
    assert (error.value.status, error.value.code, error.value.text) == (400, 10013, "Unknown User")
    assert [item.id async for item in premium.snapshot().subscriptions(user=alice)] == [sub.id]


async def test_subscription_detail_with_a_user_returns_only_that_users_row(env, alice):
    """Simulator policy: the recordings never send user_id to this route."""
    premium = env.create_sku("Premium", flags=discord.SKUFlags(user_subscription=True))
    sub = await env.create_subscription(premium, alice)
    route = discord.http.Route("GET", f"/skus/{premium.id}/subscriptions/{sub.id}")
    detail = await env.bot.http.request(route, params={"user_id": alice.id})
    assert [detail] == await env.bot.http.list_sku_subscriptions(premium.id, user_id=alice.id)
    with pytest.raises(discord.NotFound):
        await env.bot.http.request(route, params={"user_id": env.create_user("Bob").id})
