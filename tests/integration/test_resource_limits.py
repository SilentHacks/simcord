"""How many of each resource the bot may create, and which names and values it may use."""

import copy
import io
from types import SimpleNamespace

import discord
import pytest

import simcord
from simcord.backend.models import Overwrite
from simcord.enums import ChannelType, OverwriteType
from simcord.http._limits import LIMITS
from simcord.http.router import dispatch

ONE = {"name": "one more"}
EXTERNAL = {
    **ONE,
    "entity_type": 3,
    "entity_metadata": {"location": "HQ"},
    "scheduled_start_time": "2027-01-01T18:00:00+00:00",
    "scheduled_end_time": "2027-01-01T20:00:00+00:00",
}
OVERWRITE = {"type": 0, "allow": "0", "deny": "0"}


@pytest.fixture
def w(env):
    """A server with a text channel, a category, a forum, a thread and a message."""
    b = env.backend
    guild = env.guild
    text = guild.create_text_channel("text")
    message = b.create_message(text.id, b.bot_user.id, "hello")
    return SimpleNamespace(
        b=b,
        gid=guild.id,
        text=text.id,
        other=guild.create_text_channel("other").id,
        category=guild.create_category("category").id,
        forum=guild.create_forum_channel("forum").id,
        thread=b.create_thread(text.id, "thread", b.bot_user.id).id,
        message=message.id,
        user=env.guild.add_member(env.create_user("alice")).id,
    )


def _files(count):
    return [discord.File(io.BytesIO(b"data"), filename=f"{n}.txt") for n in range(count)]


def _fill(count, make):
    for n in range(count):
        make(n)


def _message(w, n):
    return w.b.create_message(w.text, w.user, f"{n}").id


def _copies(store, item, count, key="id"):
    """Fill a store with ``count`` copies, which is quicker than making each one."""
    for n in range(1, count + 1):
        extra = copy.copy(item)
        setattr(extra, key, f"copy{n}" if isinstance(getattr(item, key), str) else n)
        store[n if key == "id" else f"copy{n}"] = extra


def _fill_overwrites(w, count):
    channel = w.b.get_channel(w.text)
    channel.overwrites = [Overwrite(n, OverwriteType.MEMBER) for n in range(1, count + 1)]


#: Resource -> (seed this many, the request for one more, how many already exist).
CASES = {
    "pins": (
        lambda w, n: _fill(n, lambda i: w.b.set_pinned(w.text, _message(w, i), True)),
        lambda w: ("PUT", f"/channels/{w.text}/messages/pins/{w.message}", {}),
        0,
    ),
    "roles": (
        lambda w, n: _fill(n, lambda i: w.b.create_role(w.gid, f"role{i}", position=i + 2)),
        lambda w: ("POST", f"/guilds/{w.gid}/roles", {"json": ONE}),
        2,  # @everyone and the bot's own
    ),
    "channel webhooks": (
        lambda w, n: _fill(n, lambda i: w.b.create_webhook(w.text, f"hook{i}", w.user)),
        lambda w: ("POST", f"/channels/{w.text}/webhooks", {"json": ONE}),
        0,
    ),
    "guild webhooks": (
        lambda w, n: _copies(w.b.webhooks, w.b.create_webhook(w.other, "hook", w.user), n - 1),
        lambda w: ("POST", f"/channels/{w.text}/webhooks", {"json": ONE}),
        0,
    ),
    "application emojis": (
        lambda w, n: _fill(n, lambda i: w.b.create_application_emoji(f"emoji{i}")),
        lambda w: ("POST", f"/applications/{w.b.application_id}/emojis", {"json": ONE}),
        0,
    ),
    "reactions": (
        lambda w, n: _fill(n, lambda i: w.b.add_reaction(w.text, w.message, chr(0x1F600 + i), w.user)),
        lambda w: ("PUT", f"/channels/{w.text}/messages/{w.message}/reactions/👍/@me", {}),
        0,
    ),
    "channels": (
        lambda w, n: _fill(n, lambda i: w.b.create_channel(w.gid, f"text{i}")),
        lambda w: ("POST", f"/guilds/{w.gid}/channels", {"json": ONE}),
        4,
    ),
    "channels in a category": (
        lambda w, n: _fill(n, lambda i: w.b.create_channel(w.gid, f"text{i}", parent_id=w.category)),
        lambda w: ("POST", f"/guilds/{w.gid}/channels", {"json": {**ONE, "parent_id": w.category}}),
        0,
    ),
    "attachments": (
        lambda w, n: setattr(w, "files", _files(n + 1)),
        lambda w: ("POST", f"/channels/{w.text}/messages", {"json": {}, "files": w.files}),
        0,
    ),
    "invites": (
        lambda w, n: _copies(w.b.invites, w.b.create_invite(w.text, w.user), n - 1, key="code"),
        lambda w: ("POST", f"/channels/{w.text}/invites", {"json": {}}),
        0,
    ),
    "thread members": (
        lambda w, n: w.b.get_channel(w.thread).thread_members.update(dict.fromkeys(range(1, n + 1), "")),
        lambda w: ("PUT", f"/channels/{w.thread}/thread-members/{w.user}", {}),
        1,  # the bot
    ),
    "unfinished scheduled events": (
        lambda w, n: _fill(
            n,
            lambda i: w.b.create_scheduled_event(
                w.gid, name="event", entity_type=3, scheduled_start_time=EXTERNAL["scheduled_start_time"]
            ),
        ),
        lambda w: ("POST", f"/guilds/{w.gid}/scheduled-events", {"json": EXTERNAL}),
        0,
    ),
    "forum tags": (
        lambda w, n: setattr(w, "tags", [{"name": f"tag{i}"} for i in range(n + 1)]),
        lambda w: ("PATCH", f"/channels/{w.forum}", {"json": {"available_tags": w.tags}}),
        0,
    ),
    "permission overwrites": (
        _fill_overwrites,
        lambda w: ("PUT", f"/channels/{w.text}/permissions/{w.gid}", {"json": OVERWRITE}),
        0,
    ),
}
#: Limited per scope or per rule; test_command_fidelity.py and test_automod.py hold these.
TESTED_ELSEWHERE = {
    "slash commands",
    "user commands",
    "message commands",
    "keyword rules",
    "mention spam rules",
}


def test_every_limit_is_tested():
    assert CASES.keys() | TESTED_ELSEWHERE == LIMITS.keys()


def _events(w):
    return [name for kind, name, _ in w.b.transcript if kind == "GATEWAY"]


@pytest.mark.parametrize("resource", CASES)
async def test_the_last_one_fits(w, resource):
    seed, one_more, existing = CASES[resource]
    maximum, _ = LIMITS[resource]
    seed(w, maximum - existing - 1)
    method, path, request = one_more(w)
    dispatch(w.b, method, path, **request)


@pytest.mark.parametrize("resource", CASES)
async def test_one_past_the_limit_is_refused(w, resource):
    seed, one_more, existing = CASES[resource]
    maximum, code = LIMITS[resource]
    seed(w, maximum - existing)
    method, path, request = one_more(w)
    events, entries = _events(w), len(w.b.get_guild(w.gid).audit_log_entries)
    with pytest.raises(simcord.BackendError) as caught:
        dispatch(w.b, method, path, **request)
    assert (caught.value.status, caught.value.code) == (400, code)
    assert _events(w) == events
    assert len(w.b.get_guild(w.gid).audit_log_entries) == entries


async def test_repeats_need_no_room(w):
    """What already counts can be sent again when the limit is reached."""
    b = w.b
    CASES["reactions"][0](w, 19)
    CASES["pins"][0](w, 249)
    for request in (CASES["reactions"][1](w), CASES["pins"][1](w)):
        for _ in range(2):
            dispatch(b, request[0], request[1])
    b.get_message(w.text, w.message)
    dispatch(b, "PUT", f"/channels/{w.text}/messages/{w.message}/reactions/{chr(0x1F600)}/@me")
    # A reaction nobody has any more leaves room for another.
    b.remove_reaction(w.text, w.message, chr(0x1F601), w.user)
    dispatch(b, "PUT", f"/channels/{w.text}/messages/{w.message}/reactions/🎂/@me")

    _fill_overwrites(w, 1000)
    dispatch(b, "PUT", f"/channels/{w.text}/permissions/1", json={**OVERWRITE, "type": 1})
    CASES["thread members"][0](w, 999)
    dispatch(b, "PUT", f"/channels/{w.thread}/thread-members/@me")


async def test_moving_into_a_full_place_is_refused(w):
    b = w.b
    inside = b.create_channel(w.gid, "inside", parent_id=w.category).id
    CASES["channels in a category"][0](w, 49)
    # A channel already in the category does not count twice.
    dispatch(b, "PATCH", f"/channels/{inside}", json={"parent_id": str(w.category), "topic": "still here"})
    for method, path, body in (
        ("PATCH", f"/channels/{w.text}", {"parent_id": str(w.category)}),
        ("PATCH", f"/guilds/{w.gid}/channels", [{"id": str(w.text), "parent_id": str(w.category)}]),
    ):
        with pytest.raises(simcord.BackendError) as caught:
            dispatch(b, method, path, json=body)
        assert caught.value.code == 50035
    assert b.get_channel(w.text).parent_id is None

    CASES["channel webhooks"][0](w, 15)
    webhook = b.create_webhook(w.other, "hook", w.user)
    with pytest.raises(simcord.BackendError) as caught:
        dispatch(b, "PATCH", f"/webhooks/{webhook.id}", json={"channel_id": str(w.text)})
    assert caught.value.code == 30007
    assert webhook.channel_id == w.other
    first = next(iter(b.webhooks.values()))
    dispatch(b, "PATCH", f"/webhooks/{first.id}", json={"channel_id": str(w.text), "name": "renamed"})


async def test_an_edit_counts_the_files_it_keeps(env, channel):
    room = env.bot.get_channel(channel.id)
    message = await room.send(files=_files(9))
    message = await message.add_files(*_files(1))
    with pytest.raises(discord.HTTPException) as caught:
        await message.add_files(*_files(1))
    assert caught.value.code == 30015
    assert len(env.backend.get_message(channel.id, message.id).attachments) == 10
    assert len((await message.edit(attachments=[*message.attachments[:4], *_files(6)])).attachments) == 10


async def test_overwrites_are_limited_when_replaced_together(w):
    overwrites = [{**OVERWRITE, "id": str(n), "type": 1} for n in range(1, 1002)]
    for method, path in (("PATCH", f"/channels/{w.text}"), ("POST", f"/guilds/{w.gid}/channels")):
        with pytest.raises(simcord.BackendError) as caught:
            dispatch(w.b, method, path, json={**ONE, "permission_overwrites": overwrites})
        assert caught.value.code == 30060
        dispatch(w.b, method, path, json={**ONE, "permission_overwrites": overwrites[:1000]})


async def test_finished_events_make_room(w):
    CASES["unfinished scheduled events"][0](w, 100)
    event = next(iter(w.b.get_guild(w.gid).scheduled_events))
    w.b.edit_scheduled_event(w.gid, event, {"status": 4})
    method, path, request = CASES["unfinished scheduled events"][1](w)
    dispatch(w.b, method, path, **request)


async def test_expired_invites_make_room(w):
    CASES["invites"][0](w, LIMITS["invites"][0] - 1)
    w.b.create_invite(w.text, w.user, max_age=60)
    w.b.clock.advance(61)
    dispatch(w.b, "POST", f"/channels/{w.text}/invites", json={})


async def test_builders_may_exceed_the_limits(env, channel, alice):
    for n in range(16):
        env.guild.create_webhook(channel, f"Discord {n}")
    message = await alice.send(channel, "react")
    for n in range(21):
        await alice.react(message, chr(0x1F600 + n))
    category = env.guild.create_category("category")
    for n in range(51):
        env.guild.create_text_channel(f"text{n}", category=category)


def _webhook(w):
    return f"/channels/{w.text}/webhooks"


def _own_webhook(w, *, token=False):
    webhook = w.b.create_webhook(w.text, "hook", w.user)
    return f"/webhooks/{webhook.id}" + (f"/{webhook.token}" if token else "")


def _stage(w):
    return w.b.create_channel(w.gid, "stage", type=ChannelType.STAGE_VOICE).id


def _live_stage(w):
    stage = _stage(w)
    w.b.create_stage_instance(stage, "topic")
    return f"/stage-instances/{stage}"


def _role(w):
    return f"/guilds/{w.gid}/roles/{w.b.create_role(w.gid, 'role').id}"


#: (method, path, body for a value, values that fit, values that do not)
_NAMES = (["x", "x" * 80, "Harmony"], ["", "   ", "x" * 81, "My Discord bot", "cLyDe"])
VALUES = {
    "webhook name": ("POST", _webhook, lambda v: {"name": v}, *_NAMES),
    "webhook rename": ("PATCH", _own_webhook, lambda v: {"name": v}, *_NAMES),
    "webhook rename by token": (
        "PATCH",
        lambda w: _own_webhook(w, token=True),
        lambda v: {"name": v},
        *_NAMES,
    ),
    "invite uses": (
        "POST",
        lambda w: f"/channels/{w.text}/invites",
        lambda v: {"max_uses": v},
        [0, 100],
        [-1, 101],
    ),
    "stage topic edit": (
        "PATCH",
        _live_stage,
        lambda v: {"topic": v},
        ["x", "x" * 120],
        ["", "x" * 121],
    ),
    "AFK timeout": (
        "PATCH",
        lambda w: f"/guilds/{w.gid}",
        lambda v: {"afk_timeout": v},
        [60, 300, 900, 1800, 3600],
        [0, 61, 7200],
    ),
    "server name": (
        "PATCH",
        lambda w: f"/guilds/{w.gid}",
        lambda v: {"name": v},
        ["ab", "x" * 100, f" {'x' * 100} "],
        ["", "a", " a ", "x" * 101],
    ),
    "role name": (
        "POST",
        lambda w: f"/guilds/{w.gid}/roles",
        lambda v: {"name": v},
        ["x" * 100],
        ["x" * 101],
    ),
    "role rename": ("PATCH", _role, lambda v: {"name": v}, ["x" * 100], ["x" * 101]),
    "channel name": (
        "POST",
        lambda w: f"/guilds/{w.gid}/channels",
        lambda v: {"name": v},
        ["x", "x" * 100],
        ["", "x" * 101],
    ),
    "channel rename": (
        "PATCH",
        lambda w: f"/channels/{w.text}",
        lambda v: {"name": v},
        ["x", "x" * 100],
        ["", "x" * 101],
    ),
}


@pytest.mark.parametrize("field", VALUES)
async def test_names_and_values_are_bounded(w, field):
    method, target, body, good, bad = VALUES[field]
    path = target(w)
    for value in good:
        dispatch(w.b, method, path, json=body(value))
    events = _events(w)
    for value in bad:
        with pytest.raises(simcord.BackendError) as caught:
            dispatch(w.b, method, path, json=body(value))
        assert (caught.value.status, caught.value.code) == (400, 50035), value
    assert _events(w) == events


async def test_a_stage_needs_a_topic_of_the_right_length(w):
    for topic in ("", "x" * 121):
        with pytest.raises(simcord.BackendError) as caught:
            dispatch(w.b, "POST", "/stage-instances", json={"channel_id": str(_stage(w)), "topic": topic})
        assert caught.value.code == 50035
    assert not w.b.stage_instances
    for topic in ("x", "x" * 120):
        dispatch(w.b, "POST", "/stage-instances", json={"channel_id": str(_stage(w)), "topic": topic})
