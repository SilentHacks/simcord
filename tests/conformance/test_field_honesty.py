"""Write-projection conformance: edit handlers must never silently drop a field.

The route table fails loudly on an unimplemented *route*; this proves the same
guarantee at the *field* level. An unrecognised edit field raises
``UnsupportedField`` (which the transports deliberately do not disguise as an
``HTTPException``, so a broad ``except`` cannot swallow a parity gap), while the
fields a supported area implies are actually wired through to backend state.

Division of labour with ``test_field_honesty_fuzz.py``: the fuzzer sweeps raw
*loudness* (an undeclared key raises) across every honesty-vetted route, so this
file does not re-hand-roll per-route ``dispatch(..., {"made_up": 1})`` cases. What
lives here is what the fuzzer cannot prove — that declared keys reach backend state
(the ``*_fields_apply`` cases), that loudness survives the *real* discord.py client
(not just raw ``dispatch``), and the branches the fuzzer's single-world probe does
not reach (e.g. forum thread create).
"""

from __future__ import annotations

import base64
import copy
import io
from dataclasses import fields

import discord
import pytest
from _world import build_world, resolve, state
from discord.http import Route

from simcord.backend.models import Channel
from simcord.enums import ChannelType
from simcord.http import router


async def test_unsupported_field_is_not_swallowable_as_httpexception(env):
    """The gap must survive a bot's broad ``except discord.HTTPException``."""
    # UnsupportedField is a parity signal, not a Discord error response — so it
    # must not be an HTTPException, exactly like RouteNotImplemented.
    assert not issubclass(router.UnsupportedField, discord.HTTPException)

    guild = env.bot.get_guild(env.guild.id)
    vc = await guild.create_voice_channel("Voice")
    await env.settle()

    # discord.py's VoiceChannel.edit forwards video_quality_mode, which simcord
    # does not model: the edit must raise loudly rather than appear to succeed.
    with pytest.raises(router.UnsupportedField):
        try:
            await vc.edit(video_quality_mode=discord.VideoQualityMode.full)
        except discord.HTTPException:  # pragma: no cover - would mean the gap was swallowed
            pytest.fail("a parity gap was disguised as discord.HTTPException")


async def test_voice_channel_edit_fields_apply(env):
    """Fields a ✅ area implies are wired through, not silently dropped."""
    guild = env.bot.get_guild(env.guild.id)
    vc = await guild.create_voice_channel("Voice")
    await env.settle()

    await vc.edit(bitrate=96000, user_limit=7, rtc_region="us-east")
    await env.settle()

    backend_channel = env.backend.get_channel(vc.id)
    assert backend_channel.bitrate == 96000
    assert backend_channel.user_limit == 7
    assert backend_channel.rtc_region == "us-east"


async def test_text_channel_edit_supported_fields_apply(env, channel):
    """Common TextChannel.edit fields all take effect (none falsely rejected)."""
    dpy_channel = env.bot.get_channel(channel.id)
    await dpy_channel.edit(name="renamed", topic="new topic", slowmode_delay=10)
    await env.settle()

    backend_channel = env.backend.get_channel(channel.id)
    assert backend_channel.name == "renamed"
    assert backend_channel.topic == "new topic"
    assert backend_channel.rate_limit_per_user == 10


async def test_channel_edit_rejects_unknown_fields_before_mutation(env, channel, monkeypatch):
    model = env.backend.get_channel(channel.id)
    before = copy.deepcopy(model)
    assert "nsfw" not in {field.name for field in fields(Channel)}
    assert "nsfw" not in router.dispatch(env.backend, "GET", f"/channels/{channel.id}")
    assert "nsfw_level" not in router.dispatch(env.backend, "GET", f"/guilds/{env.guild.id}")
    events = []
    emit = env.backend.emit

    def capture(event, payload):
        events.append((event, payload))
        emit(event, payload)

    monkeypatch.setattr(env.backend, "emit", capture)
    with pytest.raises(ValueError, match="Unsupported channel field"):
        env.backend.edit_channel(channel.id, {"name": "renamed", "unmodeled": True})

    assert model == before
    assert events == []


async def test_text_channel_edit_rejects_explicit_field_atomically(env, channel, monkeypatch):
    dpy_channel = env.bot.get_channel(channel.id)
    backend_channel = env.backend.get_channel(channel.id)
    before = copy.deepcopy(backend_channel)
    events = []
    emit = env.backend.emit

    def capture(event, payload):
        events.append((event, payload))
        emit(event, payload)

    monkeypatch.setattr(env.backend, "emit", capture)
    with pytest.raises(router.UnsupportedField) as exc:
        await dpy_channel.edit(name="renamed", nsfw=True)

    assert "nsfw" in exc.value.fields
    assert backend_channel == before
    assert events == []


async def test_role_edit_supported_fields_apply(env):
    """Role.edit's full supported field set is honoured."""
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Mods")
    await env.settle()

    await role.edit(
        name="Admins",
        colour=discord.Colour(0x00FF00),
        hoist=True,
        mentionable=True,
        permissions=discord.Permissions(manage_messages=True),
    )
    await env.settle()

    backend_role = env.backend.get_role(guild.id, role.id)
    assert backend_role.name == "Admins"
    assert backend_role.hoist is True
    assert backend_role.mentionable is True
    assert backend_role.permissions == discord.Permissions(manage_messages=True).value


async def test_webhook_edit_supported_fields_apply(env, channel):
    """Webhook.edit(name=...) is honoured (avatar would reject loudly)."""
    dpy_channel = env.bot.get_channel(channel.id)
    webhook = await dpy_channel.create_webhook(name="hook")
    await env.settle()

    await webhook.edit(name="renamed-hook")
    await env.settle()

    assert env.backend.get_webhook(webhook.id).name == "renamed-hook"


async def test_channel_edit_parent_applies(env, channel):
    """Moving a channel into a category wires parent_id through (coerced to int).

    Only ``parent_id`` reaches this handler: a position-carrying edit routes
    through the (unimplemented) bulk-move endpoint, so it is not exercised here.
    """
    guild = env.bot.get_guild(env.guild.id)
    category = await guild.create_category("Cat")
    dpy_channel = env.bot.get_channel(channel.id)
    await env.settle()

    await dpy_channel.edit(category=category)
    await env.settle()

    backend_channel = env.backend.get_channel(channel.id)
    assert backend_channel.parent_id == category.id
    assert isinstance(backend_channel.parent_id, int)


async def test_guild_edit_channel_pointers_apply(env):
    """Guild.edit's rules/public-updates channel pointers are wired through."""
    guild = env.bot.get_guild(env.guild.id)
    rules = await guild.create_text_channel("rules")
    updates = await guild.create_text_channel("mod-updates")
    await env.settle()

    await guild.edit(rules_channel=rules, public_updates_channel=updates)
    await env.settle()

    backend_guild = env.backend.get_guild(guild.id)
    assert backend_guild.rules_channel_id == rules.id
    assert backend_guild.public_updates_channel_id == updates.id


# --- create-projection honesty: the same guarantee at creation time ----------


async def test_create_voice_channel_unmodelled_field_rejected(env):
    """An unmodelled create field surfaces loudly, not as a swallowable error."""
    guild = env.bot.get_guild(env.guild.id)
    with pytest.raises(router.UnsupportedField):
        try:
            await guild.create_voice_channel("V", video_quality_mode=discord.VideoQualityMode.full)
        except discord.HTTPException:  # pragma: no cover - would mean the gap was swallowed
            pytest.fail("a create parity gap was disguised as discord.HTTPException")


async def test_create_text_channel_supported_fields_apply(env):
    """TextChannel create fields are wired through, not silently dropped."""
    guild = env.bot.get_guild(env.guild.id)
    channel = await guild.create_text_channel("support", topic="help here", slowmode_delay=5)
    await env.settle()

    backend_channel = env.backend.get_channel(channel.id)
    assert backend_channel.topic == "help here"
    assert backend_channel.rate_limit_per_user == 5


async def test_create_text_channel_rejects_explicit_field_atomically(env, monkeypatch):
    guild = env.bot.get_guild(env.guild.id)
    backend_guild = env.backend.get_guild(env.guild.id)
    channel_ids = set(env.backend.channels)
    guild_channel_ids = list(backend_guild.channel_ids)
    events = []
    emit = env.backend.emit

    def capture(event, payload):
        events.append((event, payload))
        emit(event, payload)

    monkeypatch.setattr(env.backend, "emit", capture)
    with pytest.raises(router.UnsupportedField) as exc:
        await guild.create_text_channel("explicit", nsfw=True)

    assert "nsfw" in exc.value.fields
    assert set(env.backend.channels) == channel_ids
    assert backend_guild.channel_ids == guild_channel_ids
    assert events == []


async def test_category_clone_discards_sdk_default_field(env):
    guild = env.bot.get_guild(env.guild.id)
    category = await guild.create_category("original")
    cloned = await category.clone(name="copy")
    await env.settle()

    assert isinstance(cloned, discord.CategoryChannel)
    assert env.bot.get_channel(cloned.id).name == "copy"
    assert "nsfw" not in vars(env.backend.get_channel(cloned.id))
    assert "nsfw" not in router.dispatch(env.backend, "GET", f"/channels/{cloned.id}")


@pytest.mark.parametrize("value", [True, 0, None])
async def test_category_create_rejects_nondefault_field_atomically(env, value):
    channel_ids = set(env.backend.channels)
    reserved_ids = set(env.backend._reserved_ids)
    with pytest.raises(router.UnsupportedField) as exc:
        router.dispatch(
            env.backend,
            "POST",
            f"/guilds/{env.guild.id}/channels",
            json={"name": "explicit", "type": ChannelType.CATEGORY, "nsfw": value},
        )

    assert exc.value.fields == ["nsfw"]
    assert set(env.backend.channels) == channel_ids
    assert env.backend._reserved_ids == reserved_ids


async def test_create_role_colour_applies(env):
    """Role create honours colour — discord.py sends the gradient ``colors``
    object, so reading the legacy ``color`` key would silently drop it."""
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(
        name="Coloured",
        colour=discord.Colour(0x00FF00),
        hoist=True,
        permissions=discord.Permissions(manage_messages=True),
    )
    await env.settle()

    backend_role = env.backend.get_role(guild.id, role.id)
    assert backend_role.color == 0x00FF00
    assert backend_role.hoist is True
    assert backend_role.permissions == discord.Permissions(manage_messages=True).value


async def test_create_sticker_multipart_fields_apply(env):
    """Sticker multipart metadata and image bytes reach the stored expression."""
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j9doAAAAASUVORK5CYII="
    )
    guild = env.bot.get_guild(env.guild.id)
    sticker = await guild.create_sticker(
        name="wave",
        description="a wave",
        emoji="👋",
        file=discord.File(io.BytesIO(png), filename="wave.png"),
    )
    await env.settle()

    backend_sticker = env.backend.get_guild(guild.id).stickers[sticker.id]
    assert backend_sticker.name == "wave"
    assert backend_sticker.description == "a wave"
    assert backend_sticker.tags == "👋"
    assert backend_sticker.format_type == 1
    assert backend_sticker.content_type == "image/png"
    assert backend_sticker.size == len(png)
    assert backend_sticker.url is not None
    assert env.backend.cdn.get(backend_sticker.url) == png


# --- behaviour beyond loudness (loudness itself is swept by the fuzzer) -------
# Per-route "an undeclared key raises" cases now live in test_field_honesty_fuzz.py
# (bulk-array reorders, permission overwrite, bulk-ban, prune, voice-state and the
# prune include_roles reject reason are all covered there). What remains here is
# behaviour the fuzzer does not assert.


async def test_prune_count_can_be_suppressed(env):
    """compute_prune_count arrives as the string "false"; the count is then
    omitted (returned as None) rather than always computed."""
    suppressed = router.dispatch(
        env.backend,
        "POST",
        f"/guilds/{env.guild.id}/prune",
        json={"days": 7, "compute_prune_count": "false"},
    )
    assert suppressed["pruned"] is None
    counted = router.dispatch(
        env.backend,
        "POST",
        f"/guilds/{env.guild.id}/prune",
        json={"days": 7, "compute_prune_count": "true"},
    )
    assert counted["pruned"] is not None


# --- forum thread create: the branch the fuzzer's single-world probe misses ---
# create_thread has two field contracts (text-channel vs forum); the fuzzer probes
# one world, reaching the text-channel branch, so the forum branch's honesty is
# pinned here directly.


async def test_forum_thread_create_field_honesty(env):
    """The forum branch of thread-create honours name/message/applied_tags and
    fails loudly on anything else, rather than silently dropping it."""
    forum = env.backend.create_channel(env.guild.id, "forum", type=ChannelType.FORUM)

    with pytest.raises(router.UnsupportedField) as exc:
        router.dispatch(
            env.backend,
            "POST",
            f"/channels/{forum.id}/threads",
            json={"name": "post", "message": {"content": "hi"}, "made_up_field": 1},
        )
    assert "made_up_field" in exc.value.fields

    # The declared fields are accepted (no false rejection) and the starter message
    # — itself vetted by bot_message — is created.
    thread = router.dispatch(
        env.backend,
        "POST",
        f"/channels/{forum.id}/threads",
        json={"name": "post", "message": {"content": "hi"}, "applied_tags": []},
    )
    assert thread["message"]["content"] == "hi"


@pytest.mark.parametrize(
    "params",
    [
        {"after": "bad"},
        {"before": -1},
        {"around": 1.5},
        {"after": 1, "before": 2},
        {"around": 1, "before": 2},
        {"around": 1, "after": 2},
        {"limit": 0},
        {"limit": 101},
    ],
)
async def test_invalid_history_query_raises_discord_400(env, channel, params):
    before = state(env.backend)
    with pytest.raises(discord.HTTPException) as caught:
        await env.bot.http.request(Route("GET", f"/channels/{channel.id}/messages"), params=params)
    assert (caught.value.status, caught.value.code) == (400, 50035)
    assert state(env.backend) == before


@pytest.mark.parametrize("limit", [1, 100])
def test_history_accepts_both_limit_boundaries(limit):
    world = build_world()
    rows = router.dispatch(world.backend, "GET", f"/channels/{world.text}/messages", params={"limit": limit})
    assert len(rows) == min(limit, len(world.backend.messages[world.text]))


async def test_unknown_inline_query_is_not_discarded(env, channel):
    with pytest.raises(router.UnsupportedField) as caught:
        await env.bot.http.request(Route("GET", f"/channels/{channel.id}/messages?unknown_option=1"))
    assert caught.value.fields == ["unknown_option"]


@pytest.mark.parametrize(
    "method,template,body",
    [
        ("POST", "/guilds/{guild_id}/scheduled-events", {}),
        ("POST", "/stage-instances", {"topic": "Meeting"}),
        ("POST", "/channels/{channel_id}/threads", {}),
        ("POST", "/guilds/{guild_id}/auto-moderation/rules", {}),
    ],
)
async def test_missing_fields_raise_discord_400(env, channel, method, template, body):
    path = template.format(guild_id=env.guild.id, channel_id=channel.id)
    before = state(env.backend)
    with pytest.raises(discord.HTTPException) as caught:
        await env.bot.http.request(Route(method, path), json=body)
    assert (caught.value.status, caught.value.code) == (400, 50035)
    assert state(env.backend) == before


@pytest.mark.parametrize(
    "method,template,make_body",
    [
        ("POST", "/users/@me/channels", lambda w: {"recipient_id": "bad"}),
        ("POST", "/channels/{channel_id}/messages", lambda w: {"poll": {"question": ["bad"]}}),
        ("POST", "/channels/{channel_id}/messages/bulk-delete", lambda w: {"messages": [w.msg, "bad"]}),
        ("PATCH", "/guilds/{guild_id}/channels", lambda w: [{"id": w.text, "position": 42}, {"position": 3}]),
        (
            "PATCH",
            "/guilds/{guild_id}/channels",
            lambda w: [{"id": w.text, "position": 42}, {"id": w.voice, "parent_id": "bad"}],
        ),
        ("PATCH", "/guilds/{guild_id}/roles", lambda w: [{"id": w.role, "position": 1}, []]),
        (
            "PUT",
            "/applications/{application_id}/guilds/{guild_id}/commands",
            lambda w: [{"name": "new"}, {"type": 1}],
        ),
        ("PUT", "/channels/{channel_id}/permissions/{target_id}", lambda w: {"type": 0, "id": w.member_uid}),
        ("POST", "/interactions/{interaction_id}/{token}/callback", lambda w: {"type": 4, "data": []}),
        (
            "POST",
            "/guilds/{guild_id}/channels",
            lambda w: {"name": "new", "permission_overwrites": [{"type": 0}]},
        ),
        (
            "POST",
            "/guilds/{guild_id}/scheduled-events",
            lambda w: {
                "name": "Meeting",
                "privacy_level": 2,
                "entity_type": 2,
                "channel_id": w.voice,
                "scheduled_start_time": "bad",
            },
        ),
        (
            "PATCH",
            "/guilds/{guild_id}/scheduled-events/{event_id}",
            lambda w: {"name": "Renamed", "scheduled_end_time": "bad"},
        ),
        (
            "PATCH",
            "/guilds/{guild_id}/voice-states/{user_id}",
            lambda w: {"channel_id": w.voice, "suppress": True},
        ),
        ("PATCH", "/channels/{channel_id}", lambda w: {"name": ""}),
        ("POST", "/guilds/{guild_id}/channels", lambda w: {"name": ""}),
        ("POST", "/channels/{channel_id}/threads", lambda w: {"name": ""}),
        ("POST", "/channels/{channel_id}/messages/{message_id}/threads", lambda w: {"name": ""}),
        ("POST", "/channels/{channel_id}/threads", lambda w: {"name": "x", "type": 5}),
        ("POST", "/channels/{channel_id}/threads", lambda w: {"name": "x", "type": 0}),
        ("POST", "/channels/{channel_id}/threads", lambda w: {"name": "x", "type": -1}),
        ("PATCH", "/guilds/{guild_id}", lambda w: {"name": 5}),
        ("PATCH", "/guilds/{guild_id}", lambda w: {"verification_level": "bad"}),
        ("PATCH", "/channels/{channel_id}", lambda w: {"bitrate": "bad"}),
        ("PATCH", "/channels/{channel_id}", lambda w: {"user_limit": [1]}),
        ("PATCH", "/webhooks/{webhook_id}", lambda w: {"name": 5}),
        ("PATCH", "/webhooks/{webhook_id}/{token}", lambda w: {"name": 5}),
        ("PATCH", "/guilds/{guild_id}/scheduled-events/{event_id}", lambda w: {"status": 77}),
        ("PATCH", "/guilds/{guild_id}/scheduled-events/{event_id}", lambda w: {"entity_type": 99}),
        ("PATCH", "/guilds/{guild_id}/scheduled-events/{event_id}", lambda w: {"description": 5}),
        ("PATCH", "/guilds/{guild_id}/auto-moderation/rules/{rule_id}", lambda w: {"enabled": "no"}),
    ],
)
def test_malformed_body_does_not_change_existing_state(method, template, make_body):
    world = build_world()
    path = resolve(template, world)
    before = state(world.backend)
    with pytest.raises(router.BackendError) as caught:
        router.dispatch(world.backend, method, path, json=make_body(world))
    assert (caught.value.status, caught.value.code) == (400, 50035)
    assert state(world.backend) == before


async def test_rejected_channel_and_thread_sdk_calls_leave_state_unchanged(env, channel):
    cached = env.bot.get_channel(channel.id)
    for call in (
        lambda: cached.edit(name=""),
        lambda: cached.create_thread(name=""),
        lambda: cached.create_thread(name="x", type=discord.ChannelType.text),
    ):
        before = state(env.backend)
        with pytest.raises(discord.HTTPException) as caught:
            await call()
        assert (caught.value.status, caught.value.code) == (400, 50035)
        assert state(env.backend) == before


@pytest.mark.parametrize("wait", [None, "false", "true"])
async def test_response_switches_do_not_change_webhook_delivery(env, channel, wait):
    webhook = await env.bot.get_channel(channel.id).create_webhook(name="Test")
    response = await env.bot.http.request(
        Route("POST", f"/webhooks/{webhook.id}/{webhook.token}"),
        json={"content": "Delivered"},
        params={} if wait is None else {"wait": wait},
    )
    assert (response is not None) == (wait == "true")
    assert channel.history()[-1].content == "Delivered"


@pytest.mark.parametrize("with_response", [None, "0", "1"])
async def test_interaction_response_switch_preserves_acknowledgement(env, channel, alice, with_response):
    record = env.backend.new_interaction(
        type=2, channel_id=channel.id, user_id=alice.id, guild_id=env.guild.id
    )
    response = await env.bot.http.request(
        Route("POST", f"/interactions/{record.id}/{record.token}/callback"),
        json={"type": 4, "data": {"content": "Delivered"}},
        params={} if with_response is None else {"with_response": with_response},
    )
    assert (response is not None) == (with_response == "1")
    assert record.responded
    assert env.backend.get_message(channel.id, record.message_id).content == "Delivered"


def test_ban_body_validates_delete_message_seconds_and_rejects_unknown():
    world = build_world()
    path = f"/guilds/{world.gid}/bans/{world.member_uid}"
    before = state(world.backend)
    with pytest.raises(router.UnsupportedField) as caught:
        router.dispatch(world.backend, "PUT", path, json={"zz_unknown": 1})
    assert caught.value.fields == ["zz_unknown"]
    assert state(world.backend) == before

    for bad in (-1, 604801, "bad"):
        with pytest.raises(router.BackendError) as err:
            router.dispatch(world.backend, "PUT", path, json={"delete_message_seconds": bad})
        assert (err.value.status, err.value.code) == (400, 50035)
        assert state(world.backend) == before

    router.dispatch(world.backend, "PUT", path, json={"delete_message_seconds": 60})
    assert world.member_uid in world.backend.get_guild(world.gid).bans


@pytest.mark.parametrize(("callback_type", "interaction_type"), [(1, 1), (5, 2), (6, 3)])
def test_interaction_callback_types_1_5_6_vet_data_body(callback_type, interaction_type):
    world = build_world()
    world.backend.interactions[world.callback_id].type = interaction_type
    path = f"/interactions/{world.callback_id}/{world.callback_token}/callback"
    before = state(world.backend)
    with pytest.raises(router.UnsupportedField) as caught:
        router.dispatch(
            world.backend,
            "POST",
            path,
            json={"type": callback_type, "data": {"content": "dropped", "zz": 1}},
        )
    assert caught.value.fields == ["content", "zz"]
    assert state(world.backend) == before


def test_deferred_callback_type_5_rejects_unsupported_flags():
    world = build_world()
    path = f"/interactions/{world.callback_id}/{world.callback_token}/callback"
    before = state(world.backend)
    with pytest.raises(router.UnsupportedField) as caught:
        router.dispatch(world.backend, "POST", path, json={"type": 5, "data": {"flags": 1 << 2}})
    assert caught.value.fields == ["flags"]
    assert state(world.backend) == before

    router.dispatch(world.backend, "POST", path, json={"type": 5, "data": {"flags": 1 << 6}})
    assert world.backend.interactions[world.callback_id].ephemeral is True


def _autocomplete_body(world):
    world.backend.interactions[world.callback_id].type = 4
    return {"type": 8, "data": {"choices": [{"name": "a", "value": "a", "zz": 1}]}}


@pytest.mark.parametrize(
    "method,template,make_body",
    [
        (
            "POST",
            "/guilds/{guild_id}/channels",
            lambda w: {"name": "c", "permission_overwrites": [{"id": w.role, "type": 0, "zz": 1}]},
        ),
        (
            "PATCH",
            "/channels/{channel_id}",
            lambda w: {"available_tags": [{"name": "tag", "zz": 1}]},
        ),
        (
            "POST",
            "/channels/{channel_id}/messages",
            lambda w: {
                "poll": {
                    "question": {"text": "Q?"},
                    "answers": [{"poll_media": {"text": "A"}}],
                    "zz": 1,
                }
            },
        ),
        (
            "POST",
            "/channels/{channel_id}/messages",
            lambda w: {
                "poll": {
                    "question": {"text": "Q?"},
                    "answers": [{"poll_media": {"text": "A", "zz": 1}}],
                }
            },
        ),
        (
            "POST",
            "/channels/{channel_id}/messages",
            lambda w: {"embeds": [{"title": "E", "zz": 1}]},
        ),
        (
            "POST",
            "/channels/{channel_id}/messages",
            lambda w: {"embeds": [{"title": "E", "footer": {"text": "f", "zz": 1}}]},
        ),
        (
            "POST",
            "/channels/{channel_id}/messages",
            lambda w: {
                "content": "hi",
                "components": [
                    {
                        "type": 1,
                        "components": [{"type": 2, "style": 1, "custom_id": "b", "label": "B", "zz": 1}],
                    }
                ],
            },
        ),
        (
            "POST",
            "/interactions/{interaction_id}/{token}/callback",
            lambda w: {
                "type": 9,
                "data": {
                    "custom_id": "m",
                    "title": "Modal",
                    "zz": 1,
                    "components": [
                        {
                            "type": 1,
                            "components": [{"type": 4, "custom_id": "t", "style": 1, "label": "L"}],
                        }
                    ],
                },
            },
        ),
        (
            "POST",
            "/interactions/{interaction_id}/{token}/callback",
            _autocomplete_body,
        ),
        (
            "POST",
            "/guilds/{guild_id}/auto-moderation/rules",
            lambda w: {
                "name": "r",
                "event_type": 1,
                "trigger_type": 1,
                "trigger_metadata": {"keyword_filter": ["x"], "zz": 1},
                "actions": [],
            },
        ),
        (
            "POST",
            "/guilds/{guild_id}/auto-moderation/rules",
            lambda w: {
                "name": "r",
                "event_type": 1,
                "trigger_type": 1,
                "actions": [{"type": 1, "metadata": {"custom_message": "no", "zz": 1}}],
            },
        ),
        (
            "PATCH",
            "/guilds/{guild_id}/scheduled-events/{event_id}",
            lambda w: {"entity_metadata": {"location": "Hall", "zz": 1}},
        ),
        (
            "PATCH",
            "/channels/{channel_id}/messages/{message_id}",
            lambda w: {"attachments": [{"id": "0", "zz": 1}]},
        ),
    ],
)
def test_unknown_keys_in_nested_objects_raise_unsupported_field(method, template, make_body):
    world = build_world()
    path = resolve(template, world)
    assert path is not None
    body = make_body(world)
    before = state(world.backend)
    with pytest.raises(router.UnsupportedField) as caught:
        router.dispatch(world.backend, method, path, json=body)
    assert caught.value.fields == ["zz"]
    assert state(world.backend) == before


def test_echoed_response_keys_in_embed_and_component_are_accepted():
    world = build_world()
    path = f"/channels/{world.text}/messages"
    # Echoing response-only keys (proxy_url, width, height, proxy_icon_url, provider, flags)
    # when re-sending a received embed must succeed.
    sent = router.dispatch(
        world.backend,
        "POST",
        path,
        json={
            "embeds": [
                {
                    "title": "Echo",
                    "type": "rich",
                    "flags": 0,
                    "author": {"name": "A", "proxy_icon_url": "https://cdn.example/a.png"},
                    "footer": {"text": "F", "proxy_icon_url": "https://cdn.example/f.png"},
                    "image": {
                        "url": "https://cdn.example/i.png",
                        "proxy_url": "https://p/i.png",
                        "width": 10,
                        "height": 10,
                    },
                    "provider": {"name": "P", "url": "https://example.com"},
                }
            ]
        },
    )
    assert sent["embeds"][0]["title"] == "Echo"
    # Echoing response-only keys on a V2 File component (name, size, proxy_url, loading_state).
    sent_v2 = router.dispatch(
        world.backend,
        "POST",
        path,
        json={
            "flags": 1 << 15,
            "components": [
                {
                    "type": 13,
                    "name": "doc.txt",
                    "size": 12,
                    "file": {
                        "url": "https://cdn.example/doc.txt",
                        "proxy_url": "https://p/doc.txt",
                        "content_type": "text/plain",
                        "loading_state": 2,
                    },
                }
            ],
        },
    )
    assert sent_v2["components"][0]["type"] == 13


@pytest.mark.parametrize("callback_type", [10, 12])
def test_unimplemented_documented_callback_types_raise_unsupported_field(callback_type):
    world = build_world()
    path = f"/interactions/{world.callback_id}/{world.callback_token}/callback"
    before = state(world.backend)
    with pytest.raises(router.UnsupportedField) as caught:
        router.dispatch(world.backend, "POST", path, json={"type": callback_type})
    assert caught.value.fields == ["type"]
    assert state(world.backend) == before


async def test_launch_activity_callback_raises_unsupported_field_not_httpexception(env, channel, alice):
    caught_exc: list[BaseException] = []

    @env.bot.tree.command(name="launch")
    async def launch(interaction: discord.Interaction):
        try:
            await interaction.response.launch_activity()
        except discord.HTTPException:  # pragma: no cover - would disguise a parity gap
            pytest.fail("unimplemented callback type was disguised as discord.HTTPException")
        except BaseException as exc:
            caught_exc.append(exc)

    await env.bot.tree.sync()
    await alice.slash(channel, "launch")
    assert len(caught_exc) == 1
    assert isinstance(caught_exc[0], router.UnsupportedField)
    assert caught_exc[0].fields == ["type"]
