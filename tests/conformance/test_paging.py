"""Every route that hands out a list in pages, tested the same way.

Add a ``PagedRoute`` for each new route that accepts ``limit``, ``before`` or
``after``; ``test_every_paged_route_has_a_row`` fails until you do.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import discord
import pytest
from _world import World, build_world
from discord.ext import commands

import simcord
from simcord import BackendError
from simcord.backend.models import Poll, PollAnswer
from simcord.http._inputs import QUERY
from simcord.http.router import dispatch

#: What a page of two holds when there are five rows, numbered 0 (lowest cursor) to 4.
ASCENDING = {"first": [0, 1], "before": [1, 2], "after": [2, 3]}
NEWEST_FIRST = {"first": [4, 3], "before": [2, 1], "after": [3, 2]}
#: Newest first, except that paging upwards also lists upwards.
FOLLOWS_CURSOR = {**NEWEST_FIRST, "after": [2, 3]}

Row = tuple[int, str]  # (ID, cursor value)


@dataclass(frozen=True)
class PagedRoute:
    template: str
    #: Create rows until there are ``count``; return the path and them all, lowest cursor first.
    seed: Callable[[World, int], tuple[str, list[Row]]]
    #: Find the ID in one entry of the response.
    read: Callable[[Any], str]
    order: dict[str, list[int]]
    maximum: int
    #: discord.py's iterator, or its nearest call.
    native: Callable[[Any, World, str], AsyncIterator[Any]]
    envelope: str | None = None
    has_more: bool = False
    params: Callable[[World], dict[str, Any]] = field(default=lambda world: {})
    #: Rows that exist in every world, such as the bot's own server and member.
    floor: int = 0
    #: One more than discord.py asks for at a time, unless its iterator cannot turn the page.
    native_count: int = 101
    #: Which cursor wins when both are sent, where Discord documents it.
    wins: str | None = None


def _users(world: World, count: int) -> list[int]:
    return [world.backend.make_user(f"reader{index}").id for index in range(count)]


def _ids(ids: list[int]) -> list[Row]:
    return [(value, str(value)) for value in sorted(ids)]


def _messages(world: World, count: int):
    room = world.backend.create_channel(world.gid, "log")
    ids = [world.backend.create_message(room.id, world.backend.bot_user.id, "note").id for _ in range(count)]
    return f"/channels/{room.id}/messages", _ids(ids)


def _pins(world: World, count: int):
    b = world.backend
    room = b.create_channel(world.gid, "board")
    messages = [b.create_message(room.id, b.bot_user.id, "note") for _ in range(count)]
    # Pin newest to oldest: pins page by when they were pinned, not by message ID.
    for message in reversed(messages):
        b.set_pinned(room.id, message.id, True)
    return f"/channels/{room.id}/messages/pins", [(m.id, m.pinned_at) for m in reversed(messages)]


def _reactions(world: World, count: int):
    b = world.backend
    message = b.create_message(world.text, b.bot_user.id, "note")
    users = _users(world, count)
    for user_id in reversed(users):
        b.add_reaction(world.text, message.id, "👍", user_id)
    return f"/channels/{world.text}/messages/{message.id}/reactions/👍", _ids(users)


def _voters(world: World, count: int):
    b = world.backend
    poll = Poll(question="Lunch?", answers=[PollAnswer(1, "Soup")], expiry=b.iso_after(3600))
    message = b.create_message(world.text, b.bot_user.id, poll=poll)
    users = _users(world, count)
    for user_id in reversed(users):
        b.add_poll_vote(world.text, message.id, 1, user_id)
    return f"/channels/{world.text}/polls/{message.id}/answers/1", _ids(users)


def _thread_members(world: World, count: int):
    b = world.backend
    users = _users(world, count)
    thread = b.create_thread(world.text, "team", b.bot_user.id)
    b.remove_thread_member(thread.id, b.bot_user.id)
    for user_id in reversed(users):
        b.add_member(world.gid, user_id)
        b.add_thread_member(thread.id, user_id)
    return f"/channels/{thread.id}/thread-members", _ids(users)


def _archived(kind: discord.ChannelType, *, by_id: bool = False):
    def seed(world: World, count: int):
        b = world.backend
        room = b.create_channel(world.gid, "projects")
        threads = [b.create_thread(room.id, "topic", b.bot_user.id, type=kind.value) for _ in range(count)]
        # Archive newest to oldest, all at one virtual moment.
        for thread in reversed(threads):
            b.edit_channel(thread.id, {}, thread_metadata={"archived": True})
        listing = "private" if kind is discord.ChannelType.private_thread else "public"
        if by_id:
            return f"/channels/{room.id}/users/@me/threads/archived/{listing}", _ids([t.id for t in threads])
        rows = [(t.id, t.thread_metadata.archive_timestamp) for t in reversed(threads)]
        return f"/channels/{room.id}/threads/archived/{listing}", rows

    return seed


def _bans(world: World, count: int):
    users = _users(world, count)
    for user_id in reversed(users):
        world.backend.apply_ban(world.gid, user_id, None)
    return f"/guilds/{world.gid}/bans", _ids(users)


def _event_users(world: World, count: int):
    users = _users(world, count)
    for user_id in reversed(users):
        world.backend.set_scheduled_event_subscription(world.gid, world.event, user_id, subscribed=True)
    return f"/guilds/{world.gid}/scheduled-events/{world.event}/users", _ids(users)


def _members(world: World, count: int):
    members = world.backend.get_guild(world.gid).members
    for user_id in reversed(_users(world, count - len(members))):
        world.backend.add_member(world.gid, user_id)
    return f"/guilds/{world.gid}/members", _ids(list(members))


def _guilds(world: World, count: int):
    b = world.backend
    while len(b.guilds) < count:
        b.create_guild("Branch")
    return "/users/@me/guilds", _ids(list(b.guilds))


def _audit_log(world: World, count: int):
    entries = [
        world.backend.record_audit_log(world.gid, 30, target_id=world.role, reason="spring clean")
        for _ in range(count)
    ]
    return f"/guilds/{world.gid}/audit-logs", _ids([entry.id for entry in entries if entry])


def _entitlements(world: World, count: int):
    b = world.backend
    sku = b.create_sku("Badge", type=2)
    ids = [b.seed_entitlement(sku.id, user_id=world.dm_uid).id for _ in range(count)]
    return f"/applications/{b.application_id}/entitlements", _ids(ids)


def _subscriptions(world: World, count: int):
    b = world.backend
    ids = [
        b.create_subscription(
            world.subscription_sku,
            world.dm_uid,
            live=False,
            period=timedelta(days=30),
            status=2,
            renewal_sku_ids=None,
            country=None,
            id=None,
            entitlement_type=1,
        ).id
        for _ in range(count)
    ]
    return f"/skus/{world.subscription_sku}/subscriptions", _ids(ids)


def _number(path: str, index: int) -> int:
    return int(path.split("/")[index])


def _native_archived(**options: Any):
    def iterate(bot: Any, world: World, path: str) -> AsyncIterator[Any]:
        return bot.get_channel(_number(path, 2)).archived_threads(limit=None, **options)

    return iterate


async def _native_reactions(bot: Any, world: World, path: str) -> AsyncIterator[Any]:
    message = await bot.get_channel(world.text).fetch_message(_number(path, 4))
    async for user in message.reactions[0].users(limit=None):
        yield user


async def _native_voters(bot: Any, world: World, path: str) -> AsyncIterator[Any]:
    message = await bot.get_channel(world.text).fetch_message(_number(path, 4))
    async for user in message.poll.answers[0].voters(limit=None):
        yield user


async def _native_thread_members(bot: Any, world: World, path: str) -> AsyncIterator[Any]:
    for member in await (await bot.fetch_channel(_number(path, 2))).fetch_members():
        yield member


async def _native_bans(bot: Any, world: World, path: str) -> AsyncIterator[Any]:
    async for ban in bot.get_guild(world.gid).bans(limit=None):
        yield ban.user


async def _native_event_users(bot: Any, world: World, path: str) -> AsyncIterator[Any]:
    async for user in (await bot.get_guild(world.gid).fetch_scheduled_event(world.event)).users():
        yield user


async def _native_subscriptions(bot: Any, world: World, path: str) -> AsyncIterator[Any]:
    sku = next(sku for sku in await bot.fetch_skus() if sku.id == world.subscription_sku)
    async for subscription in sku.subscriptions(limit=None, user=discord.Object(world.dm_uid)):
        yield subscription


def _entry_id(entry: Any) -> str:
    return entry["id"]


def _user_id(entry: Any) -> str:
    return entry["user"]["id"]


PAGED_ROUTES = [
    PagedRoute(
        "/channels/{channel_id}/messages",
        _messages,
        _entry_id,
        NEWEST_FIRST,
        100,
        lambda bot, world, path: bot.get_channel(_number(path, 2)).history(limit=None),
    ),
    PagedRoute(
        "/channels/{channel_id}/messages/pins",
        _pins,
        lambda entry: entry["message"]["id"],
        NEWEST_FIRST,
        50,
        lambda bot, world, path: bot.get_channel(_number(path, 2)).pins(limit=None),
        envelope="items",
        has_more=True,
        native_count=51,
    ),
    PagedRoute(
        "/channels/{channel_id}/messages/{message_id}/reactions/{emoji}",
        _reactions,
        _entry_id,
        ASCENDING,
        100,
        _native_reactions,
    ),
    PagedRoute(
        "/channels/{channel_id}/polls/{message_id}/answers/{answer_id}",
        _voters,
        _entry_id,
        ASCENDING,
        100,
        _native_voters,
        envelope="users",
    ),
    PagedRoute(
        "/channels/{channel_id}/thread-members",
        _thread_members,
        lambda entry: entry["user_id"],
        ASCENDING,
        100,
        # fetch_members() does not ask for server members, so Discord sends one full list.
        _native_thread_members,
        params=lambda world: {"with_member": True},
    ),
    PagedRoute(
        "/channels/{channel_id}/threads/archived/public",
        _archived(discord.ChannelType.public_thread),
        _entry_id,
        NEWEST_FIRST,
        100,
        _native_archived(),
        envelope="threads",
        has_more=True,
    ),
    PagedRoute(
        "/channels/{channel_id}/threads/archived/private",
        _archived(discord.ChannelType.private_thread),
        _entry_id,
        NEWEST_FIRST,
        100,
        _native_archived(private=True),
        envelope="threads",
        has_more=True,
    ),
    PagedRoute(
        "/channels/{channel_id}/users/@me/threads/archived/private",
        _archived(discord.ChannelType.private_thread, by_id=True),
        _entry_id,
        NEWEST_FIRST,
        100,
        _native_archived(private=True, joined=True),
        envelope="threads",
        has_more=True,
    ),
    PagedRoute(
        "/guilds/{guild_id}/bans",
        _bans,
        _user_id,
        ASCENDING,
        1000,
        _native_bans,
        native_count=1001,
        wins="before",
    ),
    PagedRoute(
        "/guilds/{guild_id}/scheduled-events/{event_id}/users",
        _event_users,
        _user_id,
        ASCENDING,
        100,
        # discord.py expects the opposite of the documented order here, so its
        # iterator cannot turn the page.
        _native_event_users,
        native_count=99,
        wins="before",
    ),
    PagedRoute(
        "/guilds/{guild_id}/members",
        _members,
        _user_id,
        ASCENDING,
        1000,
        lambda bot, world, path: bot.get_guild(world.gid).fetch_members(limit=None),
        floor=3,
        native_count=1001,
    ),
    PagedRoute(
        "/users/@me/guilds",
        _guilds,
        _entry_id,
        ASCENDING,
        200,
        lambda bot, world, path: bot.fetch_guilds(limit=None),
        floor=1,
        native_count=201,
    ),
    PagedRoute(
        "/guilds/{guild_id}/audit-logs",
        _audit_log,
        _entry_id,
        FOLLOWS_CURSOR,
        100,
        lambda bot, world, path: bot.get_guild(world.gid).audit_logs(limit=None),
        envelope="audit_log_entries",
    ),
    PagedRoute(
        "/applications/{application_id}/entitlements",
        _entitlements,
        _entry_id,
        FOLLOWS_CURSOR,
        100,
        # Without a cursor Discord lists newest first (recorded); only discord.py's upward paging fits that.
        lambda bot, world, path: bot.entitlements(
            limit=None, user=discord.Object(world.dm_uid), after=discord.Object(0)
        ),
        params=lambda world: {"user_id": world.dm_uid},
    ),
    PagedRoute(
        "/skus/{sku_id}/subscriptions",
        _subscriptions,
        _entry_id,
        ASCENDING,
        100,
        _native_subscriptions,
        params=lambda world: {"user_id": world.dm_uid},
    ),
]


def test_every_paged_route_has_a_row():
    paged = {
        template
        for (method, template), options in QUERY.items()
        if method == "GET" and options.keys() & {"limit", "before", "after", "around"}
    }
    assert {row.template for row in PAGED_ROUTES} == paged
    assert len(PAGED_ROUTES) == len(paged)


def _fetch(row: PagedRoute, world: World, path: str, **params: Any) -> tuple[list[int], bool | None]:
    response = dispatch(world.backend, "GET", path, params={**row.params(world), **params})
    more = response["has_more"] if row.has_more else None
    entries = response[row.envelope] if row.envelope else response
    return [int(row.read(entry)) for entry in entries], more


paged = pytest.mark.parametrize("row", PAGED_ROUTES, ids=lambda row: row.template)


@paged
def test_empty_lists(row):
    world = build_world()
    path, rows = row.seed(world, row.floor)
    assert len(rows) == row.floor
    if not rows:
        assert _fetch(row, world, path) == ([], False if row.has_more else None)
    else:
        cursor = "after" if "after" in QUERY["GET", row.template] else "before"
        assert _fetch(row, world, path, **{cursor: rows[-1 if cursor == "after" else 0][1]})[0] == []


@paged
def test_limits(row):
    world = build_world()
    path, rows = row.seed(world, 5)
    ids = [row_id for row_id, _ in rows]
    listed = ids if row.order is ASCENDING else ids[::-1]
    more = (False, False, True) if row.has_more else (None, None, None)
    assert _fetch(row, world, path, limit=row.maximum) == (listed, more[0])
    assert _fetch(row, world, path, limit=5) == (listed, more[1])  # exactly at the limit
    assert _fetch(row, world, path, limit=4) == (listed[:4], more[2])  # one row past it
    for limit in (0, row.maximum + 1):
        with pytest.raises(BackendError) as caught:
            _fetch(row, world, path, limit=limit)
        assert (caught.value.status, caught.value.code) == (400, 50035)


@paged
def test_cursors(row):
    world = build_world()
    path, rows = row.seed(world, 5)
    ids = [row_id for row_id, _ in rows]

    def expected(case: str) -> list[int]:
        return [ids[index] for index in row.order[case]]

    assert _fetch(row, world, path, limit=2)[0] == expected("first")
    options = QUERY["GET", row.template]
    cursors = {"before": rows[3][1], "after": rows[1][1]}
    for name in cursors.keys() & options.keys():
        assert _fetch(row, world, path, limit=2, **{name: cursors[name]})[0] == expected(name), name
    if row.wins:
        assert _fetch(row, world, path, limit=2, **cursors)[0] == expected(row.wins)


@paged
async def test_discord_py_reads_every_row_once(row):
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.all())
    async with simcord.run(bot) as env:
        world = build_world(env.backend)
        path, rows = row.seed(world, row.native_count)
        assert len(rows) == row.native_count
        await env.settle()
        found = [item.id async for item in row.native(bot, world, path)]
        assert len(found) == row.native_count
        assert set(found) == {row_id for row_id, _ in rows}


async def test_history_after_a_message_skips_nothing(env, channel, alice):
    room = env.bot.get_channel(channel.id)
    seed = await room.send("seed")
    for index in range(101):
        env.backend.create_message(channel.id, alice.id, str(index))
    assert [m.content async for m in room.history(after=seed, limit=None)] == [str(i) for i in range(101)]


def test_a_burst_reaction_list_is_empty():
    world = build_world()
    path, rows = _reactions(world, 1)
    assert [int(user["id"]) for user in dispatch(world.backend, "GET", path, params={"type": 0})] == [
        rows[0][0]
    ]
    assert dispatch(world.backend, "GET", path, params={"type": 1}) == []


def test_pins_report_when_they_were_pinned():
    world = build_world()
    path, _ = _pins(world, 1)
    pinned_at = world.backend.now_iso()
    world.backend.advance_clock(60)
    (item,) = dispatch(world.backend, "GET", path)["items"]
    assert item["pinned_at"] == pinned_at
    # A cursor without an offset is read as UTC.
    naive = datetime.now(UTC).replace(tzinfo=None, year=2001).isoformat()
    assert dispatch(world.backend, "GET", path, params={"before": naive})["items"] == []


def test_thread_members_page_only_with_server_members():
    world = build_world()
    path, rows = _thread_members(world, 3)
    everyone = dispatch(world.backend, "GET", path, params={"limit": 1})
    assert len(everyone) == 3 and all("member" not in entry for entry in everyone)
    (first,) = dispatch(world.backend, "GET", path, params={"limit": 1, "with_member": True})
    assert first["member"]["user"]["id"] == str(rows[0][0])
    one = f"{path}/{rows[0][0]}"
    assert "member" not in dispatch(world.backend, "GET", one)
    assert "member" in dispatch(world.backend, "GET", one, params={"with_member": True})
    with pytest.raises(BackendError) as caught:
        dispatch(world.backend, "GET", path, members_access=False)
    assert (caught.value.status, caught.value.code) == (403, 50001)


async def test_active_threads_leave_out_hidden_ones(env, channel):
    room = env.bot.get_channel(channel.id)
    staff = env.bot.get_channel(env.guild.create_text_channel("staff").id)
    public = discord.ChannelType.public_thread
    older = await room.create_thread(name="older", type=public)
    newer = await room.create_thread(name="newer", type=public)
    await staff.create_thread(name="plans", type=public)
    await staff.set_permissions(staff.guild.me, view_channel=False)
    route = discord.http.Route("GET", f"/guilds/{env.guild.id}/threads/active")
    listed = await env.bot.http.request(route)
    assert [int(thread["id"]) for thread in listed["threads"]] == [newer.id, older.id]
