"""Coverage for the read/list/filter routes the higher-level tests skip:
ban listing + unban, role listing, audit-log filtering, scheduled-event reads,
and the scheduled-event validation branches.
"""

import datetime

import discord
import pytest

import simcord
from simcord.http import router


async def test_ban_list_fetch_and_unban(env):
    guild = env.bot.get_guild(env.guild.id)
    target = env.guild.add_member(env.create_user("baddie"))
    await guild.ban(discord.Object(id=target.id), reason="spam")
    await env.settle()

    bans = [b async for b in guild.bans()]
    assert target.id in {b.user.id for b in bans}

    entry = await guild.fetch_ban(discord.Object(id=target.id))
    assert entry.reason == "spam"

    await guild.unban(discord.Object(id=target.id))
    await env.settle()
    assert env.guild.get_ban(target) is None
    assert "GUILD_BAN_REMOVE" in env.transcript()


async def test_fetch_roles_lists_all(env):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_role(name="Extra")
    await env.settle()

    roles = await guild.fetch_roles()
    assert "Extra" in {r.name for r in roles}


async def test_audit_log_filtering(env):
    guild = env.bot.get_guild(env.guild.id)
    victim = env.guild.add_member(env.create_user("victim"))
    await guild.kick(discord.Object(id=victim.id))
    await guild.create_role(name="Filler")
    await env.settle()

    # Filter by action: only the kick entry comes back.
    kicks = [e async for e in guild.audit_logs(action=discord.AuditLogAction.kick)]
    assert kicks and all(e.action is discord.AuditLogAction.kick for e in kicks)

    # before/after cursors narrow the window without error.
    everything = [e async for e in guild.audit_logs(limit=None)]
    pivot = everything[len(everything) // 2]
    older = [e async for e in guild.audit_logs(before=discord.Object(pivot.id))]
    newer = [e async for e in guild.audit_logs(after=discord.Object(pivot.id))]
    assert all(e.id < pivot.id for e in older)
    assert all(e.id > pivot.id for e in newer)


async def test_audit_after_returns_nearest_entries_first(env):
    guild = env.bot.get_guild(env.guild.id)
    created = [await guild.create_role(name=f"Role {i}") for i in range(3)]
    path = f"/guilds/{guild.id}/audit-logs"
    oldest = router.dispatch(env.backend, "GET", path, params={"after": 0, "limit": 2})
    newest = router.dispatch(env.backend, "GET", path, params={"limit": 2})
    assert [int(r["target_id"]) for r in oldest["audit_log_entries"]] == [r.id for r in created[:2]]
    assert [int(r["target_id"]) for r in newest["audit_log_entries"]] == [r.id for r in reversed(created[1:])]


async def test_scheduled_event_get_and_subscribers(env):
    guild = env.bot.get_guild(env.guild.id)
    start = discord.utils.utcnow() + datetime.timedelta(hours=1)
    end = start + datetime.timedelta(hours=2)
    event = await guild.create_scheduled_event(
        name="Launch Party",
        start_time=start,
        end_time=end,
        entity_type=discord.EntityType.external,
        location="The Moon",
        privacy_level=discord.PrivacyLevel.guild_only,
    )
    await env.settle()

    fetched = await guild.fetch_scheduled_event(event.id)
    assert fetched.id == event.id

    # An interested member subscribes, then shows up in the subscriber list.
    member = env.guild.add_member(env.create_user("fan"))
    env.backend.set_scheduled_event_subscription(env.guild.id, event.id, member.id, True)
    users = [u async for u in event.users()]
    assert member.id in {u.id for u in users}
    path = f"/guilds/{guild.id}/scheduled-events/{event.id}"
    assert router.dispatch(env.backend, "GET", path, params={"with_user_count": True})["user_count"] == 1
    assert "user_count" not in router.dispatch(env.backend, "GET", path, params={"with_user_count": False})


async def test_list_cursors_exclude_the_marker(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    ch = env.bot.get_channel(channel.id)
    reaction_message = await ch.send("React")
    await alice.react(reaction_message, "👍")
    poll = discord.Poll(question="Which?", duration=datetime.timedelta(hours=1))
    poll.add_answer(text="First").add_answer(text="Second")
    poll_message = await ch.send(poll=poll)
    await alice.vote(poll_message, answer=1)
    event = env.guild.create_scheduled_event(
        "Meet",
        start_time=(env.now() + datetime.timedelta(hours=2)).isoformat(),
        channel=env.guild.create_voice_channel("Voice"),
    )
    await alice.subscribe_event(event)
    await guild.ban(discord.Object(alice.id), delete_message_seconds=0)

    b = env.backend
    for path, wrapper in (
        (f"/channels/{ch.id}/messages/{reaction_message.id}/reactions/👍", None),
        (f"/channels/{ch.id}/polls/{poll_message.id}/answers/1", "users"),
        (f"/guilds/{guild.id}/scheduled-events/{event.id}/users", None),
        (f"/guilds/{guild.id}/bans", None),
    ):
        page = router.dispatch(b, "GET", path, params={"limit": 1})
        next_page = router.dispatch(b, "GET", path, params={"after": alice.id, "limit": 1})
        assert (
            (len(page[wrapper]), next_page[wrapper]) == (1, [])
            if wrapper
            else (len(page), next_page) == (1, [])
        )


async def test_before_cursor_returns_nearest_entries_in_ascending_order(env):
    guild = env.bot.get_guild(env.guild.id)
    members = [env.guild.add_member(env.create_user(f"user{i}")) for i in range(4)]
    ids = sorted(m.id for m in members)
    event = env.guild.create_scheduled_event(
        "Panel",
        start_time=(env.now() + datetime.timedelta(hours=2)).isoformat(),
        channel=env.guild.create_voice_channel("Panel Voice"),
    )
    for m in members:
        await m.subscribe_event(event)
        await guild.ban(discord.Object(m.id), delete_message_seconds=0)

    bans = router.dispatch(
        env.backend, "GET", f"/guilds/{guild.id}/bans", params={"before": ids[3], "limit": 2}
    )
    assert [int(row["user"]["id"]) for row in bans] == ids[1:3]

    subs = router.dispatch(
        env.backend,
        "GET",
        f"/guilds/{guild.id}/scheduled-events/{event.id}/users",
        params={"before": ids[3], "limit": 2},
    )
    assert [int(row["user"]["id"]) for row in subs] == ids[1:3]

    extra_guilds = [env.create_guild(f"Guild {i}") for i in range(3)]
    guild_ids = sorted([env.guild.id, *(g.id for g in extra_guilds)])
    guilds = router.dispatch(
        env.backend, "GET", "/users/@me/guilds", params={"before": guild_ids[3], "limit": 2}
    )
    assert [int(row["id"]) for row in guilds] == guild_ids[1:3]


async def test_role_gradient_colors_refused_while_primary_applies(env):
    created = router.dispatch(
        env.backend,
        "POST",
        f"/guilds/{env.guild.id}/roles",
        json={"name": "Primary", "colors": {"primary_color": 0x123456, "secondary_color": None}},
    )
    assert created["color"] == 0x123456

    for method, path in (
        ("POST", f"/guilds/{env.guild.id}/roles"),
        ("PATCH", f"/guilds/{env.guild.id}/roles/{created['id']}"),
    ):
        with pytest.raises(simcord.UnsupportedField) as caught:
            router.dispatch(
                env.backend,
                method,
                path,
                json={"name": "Gradient", "colors": {"primary_color": 0x111111, "secondary_color": 0x222222}},
            )
        assert caught.value.fields == ["secondary_color"]
        assert "Gradient" in " ".join(caught.value.__notes__)


def test_scheduled_event_validation_branches(env):
    guild_id = env.guild.id

    # External event without location → invalid form body.
    with pytest.raises(simcord.BackendError):
        router.dispatch(
            env.backend,
            "POST",
            f"/guilds/{guild_id}/scheduled-events",
            json={
                "name": "Bad",
                "entity_type": 3,
                "scheduled_start_time": "2030-01-01T00:00:00+00:00",
                "scheduled_end_time": "2030-01-01T02:00:00+00:00",
                "entity_metadata": {},
            },
        )

    # Voice/stage event without a channel → invalid form body.
    with pytest.raises(simcord.BackendError):
        router.dispatch(
            env.backend,
            "POST",
            f"/guilds/{guild_id}/scheduled-events",
            json={
                "name": "Bad voice",
                "entity_type": 2,
                "scheduled_start_time": "2030-01-01T00:00:00+00:00",
            },
        )
