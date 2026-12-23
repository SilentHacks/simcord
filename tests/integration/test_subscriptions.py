from __future__ import annotations

import asyncio
from datetime import timedelta

import discord
import pytest
from discord.ext import commands
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

import simcord


def events(env):
    return [
        (event, payload)
        for kind, event, payload in env.backend.transcript
        if kind == "GATEWAY" and event.startswith(("ENTITLEMENT_", "SUBSCRIPTION_"))
    ]


async def subscriptions(sku, user):
    return [sub async for sub in sku.snapshot().subscriptions(user=user)]


@pytest.mark.parametrize("server", [False, True])
async def test_purchase_sends_an_inactive_create_then_the_grant_then_an_active_update(env, alice, server):
    flags = discord.SKUFlags(guild_subscription=server, user_subscription=not server)
    sku = env.create_sku("Plus", flags=flags)
    owner = {"guild": env.guild} if server else {}
    sub = await env.create_subscription(sku, alice, period=timedelta(days=31), **owner)
    created = {
        "id": str(sub.id),
        "user_id": str(alice.id),
        "status": 1,
        "sku_ids": [str(sku.id)],
        "renewal_sku_ids": None,
        "entitlement_ids": [],
        "current_period_start": env.now().isoformat(),
        "current_period_end": (env.now() + timedelta(days=31)).isoformat(),
        "canceled_at": None,
    }
    (create, grant, update) = events(env)
    # Only the entitlement names the server.
    assert create == ("SUBSCRIPTION_CREATE", created)
    assert grant[0] == "ENTITLEMENT_CREATE"
    assert (grant[1]["type"], grant[1]["source_type"]) == (1, 9)
    assert grant[1]["user_id"] == str(alice.id)
    assert grant[1].get("guild_id") == (str(env.guild.id) if server else None)
    assert grant[1]["starts_at"] == created["current_period_start"] and grant[1]["ends_at"] is None
    assert update == (
        "SUBSCRIPTION_UPDATE",
        {**created, "status": 0, "entitlement_ids": [grant[1]["id"]]},
    )
    assert [item.id for item in await subscriptions(sku, alice)] == [sub.id]


async def test_server_subscription_grants_access_only_in_that_server(env, alice, channel):
    bob = env.guild.add_member(env.create_user("Bob"))
    seen = []

    @env.bot.listen("on_interaction")
    async def observe(interaction):
        seen.append([item.id for item in interaction.entitlements])

    flags = discord.SKUFlags(guild_subscription=True)
    basic, plus = env.create_sku("Basic", flags=flags), env.create_sku("Plus", flags=flags)
    sub = await env.create_subscription(basic, alice, guild=env.guild)
    await bob.slash(channel, "assign")
    (first,) = sub.entitlement_ids
    await sub.upgrade(plus)
    (second,) = sub.entitlement_ids
    await bob.slash(channel, "assign")
    other = env.create_guild("Other")
    await other.add_member(alice.user).slash(other.create_text_channel("elsewhere"), "assign")
    assert seen == [[first], [second], []]


async def test_upgrade_downgrade_and_cancel_follow_the_recorded_order(env, alice):
    flags = discord.SKUFlags(user_subscription=True)
    basic, plus = env.create_sku("Basic", flags=flags), env.create_sku("Plus", flags=flags)
    sub = await env.create_subscription(basic, alice)
    old = env.get_entitlement(sub.entitlement_ids[0])
    await env.advance_time(60)
    await sub.upgrade(plus)
    assert [name for name, _ in events(env)[3:]] == [
        "ENTITLEMENT_UPDATE",
        "ENTITLEMENT_CREATE",
        "SUBSCRIPTION_UPDATE",
    ]
    assert old.snapshot().ends_at == sub.snapshot().current_period_start == env.now()
    assert await subscriptions(basic, alice) == []
    before = len(events(env))
    await sub.schedule_renewal_skus([basic])
    await sub.cancel()
    assert [(p["status"], p["renewal_sku_ids"], p["sku_ids"]) for _, p in events(env)[before:]] == [
        (0, [str(basic.id)], [str(plus.id)]),
        (2, [str(basic.id)], [str(plus.id)]),
    ]
    await sub.resume()
    await sub.renew()
    assert sub.snapshot().sku_ids == [basic.id]
    assert sub.snapshot().renewal_sku_ids == []


async def test_replay_latest_repeats_the_last_event_unchanged(env, alice):
    sku = env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True))
    seeded = env.seed_subscription(sku, alice)
    with pytest.raises(simcord.SetupError, match="no event"):
        await seeded.replay_latest()
    sub = await env.create_subscription(sku, alice, start_inactive=True)
    await sub.replay_latest()
    assert events(env) == [events(env)[0]] * 2 and events(env)[0][0] == "SUBSCRIPTION_CREATE"
    await sub.activate()
    await sub.replay_latest()
    assert events(env)[-1] == events(env)[-2] and events(env)[-1][0] == "SUBSCRIPTION_UPDATE"
    await sub.delete()
    await sub.replay_latest()
    assert events(env)[-1] == events(env)[-2] and events(env)[-1][0] == "SUBSCRIPTION_DELETE"
    assert sub.deleted and sub.status == 0


async def test_two_step_create_and_activation_deliver_detached_sdk_snapshots(env, alice):
    received = []

    @env.bot.listen("on_subscription_create")
    async def created(sub):
        received.append(sub)

    @env.bot.listen("on_subscription_update")
    async def updated(sub):
        received.append(sub)

    sku = env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True))
    sub = await env.create_subscription(sku, alice, start_inactive=True, country="CA", entitlement_type=8)
    assert isinstance(sub, simcord.SubscriptionHandle)
    assert len(received) == 1
    assert sub.entitlement_ids == []
    assert [item async for item in env.bot.entitlements()] == []
    await sub.activate()
    assert [item.status.value for item in received] == [1, 0]
    assert received[0].entitlement_ids == []
    assert received[1].entitlement_ids == sub.entitlement_ids
    assert isinstance(received[0], discord.Subscription)
    create, grant, update = events(env)
    assert create == (
        "SUBSCRIPTION_CREATE",
        {
            "id": str(sub.id),
            "user_id": str(alice.id),
            "status": 1,
            "sku_ids": [str(sku.id)],
            "renewal_sku_ids": None,
            "entitlement_ids": [],
            "current_period_start": env.now().isoformat(),
            "current_period_end": (env.now() + timedelta(days=30)).isoformat(),
            "canceled_at": None,
            "country": "CA",
        },
    )
    assert grant[0] == "ENTITLEMENT_CREATE"
    assert "subscription_id" not in grant[1] and grant[1]["type"] == 8
    assert update == ("SUBSCRIPTION_UPDATE", {**create[1], "status": 0, "entitlement_ids": [grant[1]["id"]]})
    with pytest.raises(simcord.SetupError):
        await sub.activate()


async def test_manual_cancel_resume_renew_and_expire_without_auto_clock_triggers(env, alice):
    sku = env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True))
    sub = await env.create_subscription(sku, alice, period=timedelta(seconds=5))
    original = sub.snapshot()
    grant = env.get_entitlement(sub.entitlement_ids[0])
    await sub.cancel()
    assert sub.snapshot().status.value == 2 and sub.snapshot().canceled_at == env.now()
    assert grant.snapshot().ends_at is None
    await env.advance_time(4)
    await sub.resume()
    assert sub.snapshot().canceled_at is None
    # Advancing past current_period_end does not auto-renew or auto-expire.
    await env.advance_time(7)
    assert sub.snapshot().status.value == 0
    assert sub.snapshot().current_period_end == original.current_period_end < env.now()
    await sub.renew()
    assert sub.snapshot().current_period_start == env.now()
    assert sub.snapshot().current_period_end == env.now() + timedelta(seconds=5)
    assert sub.entitlement_ids == original.entitlement_ids
    await sub.cancel()
    await env.advance_time(5)
    assert sub.snapshot().status.value == 2 and grant.snapshot().ends_at is None
    await sub.end()
    assert sub.snapshot().status.value == 1
    assert grant.snapshot().ends_at == env.now() and not grant.snapshot().deleted
    assert original.status.value == 0 and original.canceled_at is None
    assert [(name, payload.get("status")) for name, payload in events(env)] == [
        ("SUBSCRIPTION_CREATE", 1),
        ("ENTITLEMENT_CREATE", None),
        ("SUBSCRIPTION_UPDATE", 0),
        ("SUBSCRIPTION_UPDATE", 2),
        ("SUBSCRIPTION_UPDATE", 0),
        ("SUBSCRIPTION_UPDATE", 0),
        ("SUBSCRIPTION_UPDATE", 2),
        ("ENTITLEMENT_UPDATE", None),
        ("SUBSCRIPTION_UPDATE", 1),
    ]
    for transition in (sub.resume, sub.activate, sub.renew, sub.end):
        with pytest.raises(simcord.SetupError):
            await transition()


@pytest.mark.parametrize("succeeds", [False, True])
async def test_past_period_grace_window_resolves_explicitly_and_survives_restart(env, alice, succeeds):
    plus = env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True))
    basic = env.create_sku("Basic", flags=discord.SKUFlags(user_subscription=True))
    period = timedelta(seconds=10)
    sub = await env.create_subscription(plus, alice, period=period)
    await sub.schedule_renewal_skus([basic])
    purchase = events(env)
    initial = sub.snapshot()
    old = env.get_entitlement(initial.entitlement_ids[0])
    # Moving the clock past current_period_end models lingering ACTIVE access during payment retry.
    await env.advance_time(11)
    await env.restart_bot(commands.Bot(command_prefix="!", intents=discord.Intents.none()))
    (lingering,) = await subscriptions(plus, alice)
    assert lingering.status.value == 0 and lingering.current_period_end < env.now()
    assert old.snapshot().ends_at is None
    assert events(env) == purchase
    await env.advance_time(2)
    if succeeds:
        await sub.renew()
        assert old.snapshot().ends_at == env.now()
        current = sub.snapshot()
        assert current.status.value == 0
        assert current.current_period_start == env.now()
        assert current.current_period_end == env.now() + period
        assert current.sku_ids == [basic.id] and current.entitlement_ids != initial.entitlement_ids
        assert [name for name, _ in events(env)[len(purchase) :]] == [
            "ENTITLEMENT_UPDATE",
            "ENTITLEMENT_CREATE",
            "SUBSCRIPTION_UPDATE",
        ]
    else:
        await sub.end()
        assert old.snapshot().ends_at == env.now()
        current = sub.snapshot()
        assert current.status.value == 1 and current.sku_ids == [plus.id]
        assert [name for name, _ in events(env)[len(purchase) :]] == [
            "ENTITLEMENT_UPDATE",
            "SUBSCRIPTION_UPDATE",
        ]


async def test_seeded_history_survives_start_and_restart():
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    sku = env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True))
    user = env.create_user("Alice")
    period = timedelta(seconds=10)
    then = env.now() - period
    old = env.seed_subscription(sku, user, status=1, current_period_end=then, id=31)
    ending = env.seed_subscription(sku, user, status=2, period=period)
    active = env.seed_subscription(sku, user, period=period)
    assert env.get_entitlement(old.entitlement_ids[0]).snapshot().ends_at == then
    assert ending.snapshot().canceled_at == env.now()
    with pytest.raises(simcord.SetupError):
        await env.create_subscription(sku, user)
    with pytest.raises(simcord.SetupError):
        await active.cancel()
    await env.start()
    try:
        await env.restart_bot()
        assert events(env) == []
        await env.advance_time(10)
        assert events(env) == []
        await ending.end()
        await active.renew()
        assert [name for name, _ in events(env)] == [
            "ENTITLEMENT_UPDATE",
            "SUBSCRIPTION_UPDATE",
            "SUBSCRIPTION_UPDATE",
        ]
        assert ending.snapshot().status.value == 1
        assert active.snapshot().current_period_start == env.now()
        assert [s.status.value async for s in sku.snapshot().subscriptions(user=user)] == [1, 1, 0]
    finally:
        await env.shutdown()


@pytest.mark.parametrize("shards", [[0, 1], [1]])
async def test_revoke_and_delete_on_shard_zero_without_intents(shards):
    bot = commands.AutoShardedBot(
        command_prefix="!", intents=discord.Intents.none(), shard_count=2, shard_ids=shards
    )
    seen = []

    @bot.listen("on_subscription_create")
    async def created(sub):
        seen.append(("created", sub.status.value))

    @bot.listen("on_subscription_update")
    async def updated(sub):
        seen.append(("updated", sub.status.value))

    @bot.listen("on_subscription_delete")
    async def deleted(sub):
        seen.append(("deleted", sub.status.value))

    async with simcord.run(bot) as env:
        sku = env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True))
        sub = await env.create_subscription(sku, 123, period=timedelta(seconds=10))
        await sub.revoke()
        assert (await bot.fetch_entitlement(sub.entitlement_ids[0])).deleted
        assert [item.status.value for item in await subscriptions(sku, discord.Object(123))] == [1]
        await sub.delete()
        assert seen == (
            [("created", 1), ("updated", 0), ("updated", 1), ("deleted", 1)] if 0 in shards else []
        )
        assert [name for name, _ in events(env)] == [
            "SUBSCRIPTION_CREATE",
            "ENTITLEMENT_CREATE",
            "SUBSCRIPTION_UPDATE",
            "ENTITLEMENT_DELETE",
            "SUBSCRIPTION_UPDATE",
            "SUBSCRIPTION_DELETE",
        ]
        assert await subscriptions(sku, discord.Object(123)) == []
        another = await env.create_subscription(sku, 123, period=timedelta(seconds=1))
        await another.delete()
        before = events(env)
        await env.advance_time(30)
        assert events(env) == before


async def test_multiple_renewal_grants_and_clearing_scheduled_skus(env, alice):
    period = timedelta(seconds=5)
    sub = await env.create_subscription(
        env.create_sku("Original", flags=discord.SKUFlags(user_subscription=True)), alice, period=period
    )
    first = env.create_sku("First", flags=discord.SKUFlags(user_subscription=True))
    second = env.create_sku("Second", flags=discord.SKUFlags(user_subscription=True))
    await sub.schedule_renewal_skus([first, second.id])
    assert sub.snapshot().renewal_sku_ids == [first.id, second.id]
    await sub.schedule_renewal_skus(None)
    assert sub.snapshot().renewal_sku_ids == []
    assert env.backend.subscriptions[sub.id].renewal_sku_ids is None
    await sub.schedule_renewal_skus([first, second.id])
    await env.advance_time(17)
    await sub.renew()
    current = sub.snapshot()
    assert current.current_period_start == env.now()
    assert current.current_period_end == env.now() + period
    assert current.sku_ids == [first.id, second.id]
    for sku in (first, second):
        assert [item.entitlement_ids for item in await subscriptions(sku, alice)] == [sub.entitlement_ids]
    await sub.cancel()
    await env.advance_time(3)
    await sub.end()
    assert [env.get_entitlement(key).snapshot().ends_at for key in sub.entitlement_ids] == [env.now()] * 2


async def test_invalid_tier_and_period_inputs_do_not_mutate_state(env, alice):
    sub = await env.create_subscription(
        env.create_sku("Plus", flags=discord.SKUFlags(user_subscription=True)),
        alice,
        period=timedelta(seconds=10),
    )
    invalid = env.create_sku("Group", type=discord.SKUType.subscription_group)
    original = sub.snapshot()
    with pytest.raises(simcord.SetupError):
        await sub.upgrade(invalid)
    with pytest.raises(simcord.SetupError):
        await sub.schedule_renewal_skus([invalid])
    with pytest.raises(simcord.SetupError):
        await sub.renew(period=timedelta())
    with pytest.raises(simcord.SetupError):
        await sub.renew(current_period_start=env.now(), current_period_end=env.now())
    assert len(events(env)) == 3
    await env.advance_time(10)
    await sub.renew()
    assert sub.snapshot().current_period_start == original.current_period_end
    assert sub.entitlement_ids == original.entitlement_ids
    # Explicit calendar-month bounds override fixed-timedelta periods.
    custom_start = sub.snapshot().current_period_end
    custom_end = custom_start + timedelta(days=28)
    await sub.renew(current_period_start=custom_start, current_period_end=custom_end)
    assert sub.snapshot().current_period_start == custom_start
    assert sub.snapshot().current_period_end == custom_end


@pytest.mark.parametrize("prior", ["end", "revoke"])
@pytest.mark.parametrize("transition", ["end", "upgrade", "renewal", "revoke"])
async def test_closed_grants_do_not_interrupt_subscription_changes(env, alice, prior, transition):
    flags = discord.SKUFlags(user_subscription=True)
    basic = env.create_sku("Basic", flags=flags)
    plus = env.create_sku("Plus", flags=flags)
    period = timedelta(seconds=5)
    sub = await env.create_subscription(basic, alice, period=period)
    old = env.get_entitlement(sub.entitlement_ids[0])
    if transition == "end":
        await sub.cancel()
    elif transition == "renewal":
        await sub.schedule_renewal_skus([plus])
    if prior == "end":
        await old.end()
    else:
        await old.revoke()
    before = len(events(env))
    if transition == "upgrade":
        await sub.upgrade(plus)
    elif transition == "revoke":
        await sub.revoke()
    elif transition == "renewal":
        await env.advance_time(5)
        await sub.renew()
    else:
        await env.advance_time(5)
        await sub.end()

    emitted = [name for name, _ in events(env)[before:]]
    if transition in ("upgrade", "renewal"):
        assert emitted == ["ENTITLEMENT_CREATE", "SUBSCRIPTION_UPDATE"]
        assert sub.snapshot().status.value == 0
        assert sub.snapshot().sku_ids == [plus.id]
        assert old.id not in sub.entitlement_ids
    else:
        expected = ["ENTITLEMENT_DELETE"] if transition == "revoke" and prior == "end" else []
        assert emitted == [*expected, "SUBSCRIPTION_UPDATE"]
        assert sub.snapshot().status.value == 1


def test_hypothesis_fuzzes_all_subscription_transitions():
    """Example showing how to fuzz arbitrary subscription transition sequences with Hypothesis."""

    class SubscriptionTransitionMachine(RuleBasedStateMachine):
        def __init__(self) -> None:
            super().__init__()
            self.loop = asyncio.new_event_loop()
            self.bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
            self.env = simcord.Env(self.bot)
            flags = discord.SKUFlags(user_subscription=True)
            self.basic = self.env.create_sku("Basic", flags=flags)
            self.plus = self.env.create_sku("Plus", flags=flags)
            self.user = self.env.create_user("Subscriber")
            self.mirror: dict[int, int] = {}
            self.deleted: set[int] = set()
            self.subs: list[simcord.SubscriptionHandle] = []

            @self.bot.listen("on_subscription_create")
            async def on_create(sub: discord.Subscription) -> None:
                self.mirror[sub.id] = sub.status.value

            @self.bot.listen("on_subscription_update")
            async def on_update(sub: discord.Subscription) -> None:
                self.mirror[sub.id] = sub.status.value

            @self.bot.listen("on_subscription_delete")
            async def on_delete(sub: discord.Subscription) -> None:
                self.deleted.add(sub.id)

            self.loop.run_until_complete(self.env.start())

        def teardown(self) -> None:
            self.loop.run_until_complete(self.env.shutdown())
            self.loop.close()

        def _live(self, *statuses: int) -> list[simcord.SubscriptionHandle]:
            return [handle for handle in self.subs if not handle.deleted and handle.status in statuses]

        def _due(self, *statuses: int) -> list[simcord.SubscriptionHandle]:
            return [
                handle
                for handle in self._live(*statuses)
                if self.env.now() >= handle.snapshot().current_period_end
            ]

        @precondition(lambda self: len(self.subs) < 3)
        @rule(plus=st.booleans(), start_inactive=st.booleans(), period_days=st.sampled_from([7, 14, 30]))
        def create_sub(self, plus: bool, start_inactive: bool, period_days: int) -> None:
            sku = self.plus if plus else self.basic
            handle = self.loop.run_until_complete(
                self.env.create_subscription(
                    sku,
                    self.user,
                    period=timedelta(days=period_days),
                    start_inactive=start_inactive,
                )
            )
            self.subs.append(handle)

        @precondition(
            lambda self: any(not h.deleted and h.status == 1 and not h.entitlement_ids for h in self.subs)
        )
        @rule()
        def activate(self) -> None:
            target = next(h for h in self.subs if not h.deleted and h.status == 1 and not h.entitlement_ids)
            self.loop.run_until_complete(target.activate())

        @precondition(lambda self: bool(self._live(0)))
        @rule(idx=st.integers(0, 5))
        def cancel(self, idx: int) -> None:
            live = self._live(0)
            self.loop.run_until_complete(live[idx % len(live)].cancel())

        @precondition(lambda self: bool(self._live(2)))
        @rule(idx=st.integers(0, 5))
        def resume(self, idx: int) -> None:
            live = self._live(2)
            self.loop.run_until_complete(live[idx % len(live)].resume())

        @precondition(lambda self: bool(self._live(0)))
        @rule(idx=st.integers(0, 5), clear=st.booleans())
        def schedule_downgrade(self, idx: int, clear: bool) -> None:
            live = self._live(0)
            target = live[idx % len(live)]
            self.loop.run_until_complete(target.schedule_renewal_skus(None if clear else [self.basic]))

        @precondition(lambda self: bool(self._live(0)))
        @rule(idx=st.integers(0, 5))
        def upgrade(self, idx: int) -> None:
            live = self._live(0)
            self.loop.run_until_complete(live[idx % len(live)].upgrade(self.plus))

        @precondition(lambda self: bool(self._due(0)))
        @rule(idx=st.integers(0, 5))
        def renew_due(self, idx: int) -> None:
            due = self._due(0)
            self.loop.run_until_complete(due[idx % len(due)].renew())

        @precondition(lambda self: bool(self._due(0, 2)))
        @rule(idx=st.integers(0, 5))
        def end_due(self, idx: int) -> None:
            due = self._due(0, 2)
            self.loop.run_until_complete(due[idx % len(due)].end())

        @precondition(lambda self: bool(self._live(0, 2)))
        @rule(idx=st.integers(0, 5))
        def revoke(self, idx: int) -> None:
            live = self._live(0, 2)
            self.loop.run_until_complete(live[idx % len(live)].revoke())

        @precondition(lambda self: bool(self._live(0, 1, 2)))
        @rule(idx=st.integers(0, 5))
        def delete(self, idx: int) -> None:
            live = self._live(0, 1, 2)
            self.loop.run_until_complete(live[idx % len(live)].delete())

        @rule(days=st.integers(1, 15))
        def advance_clock(self, days: int) -> None:
            before = {handle.id: handle.status for handle in self.subs}
            self.loop.run_until_complete(self.env.advance_time(days * 86400))
            assert {handle.id: handle.status for handle in self.subs} == before

        @invariant()
        def mirror_matches_handles(self) -> None:
            self.env.raise_errors()
            for handle in self.subs:
                assert self.mirror[handle.id] == handle.status
                assert (handle.id in self.deleted) == handle.deleted

    run_state_machine_as_test(
        SubscriptionTransitionMachine,
        settings=settings(max_examples=25, stateful_step_count=20, deadline=None),
    )
