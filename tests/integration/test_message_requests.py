"""What Discord refuses, repeats or leaves out when a bot sends, edits and deletes messages."""

from datetime import timedelta

import discord
import pytest
from discord.http import Route

import simcord


def _events(env, name):
    return [payload for kind, event, payload in env.backend.transcript if (kind, event) == ("GATEWAY", name)]


def _revoke(env, **permissions):
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= ~discord.Permissions(**permissions).value


@pytest.fixture
def room(env, channel):
    return env.bot.get_channel(channel.id)


async def _refused(call, status, code):
    with pytest.raises(discord.HTTPException) as caught:
        await call
    assert (caught.value.status, caught.value.code) == (status, code)


# ------------------------------------------------------------------ nonces


async def test_an_enforced_nonce_sends_once(env, channel, room):
    first = await room.send("retry", nonce=778)
    sent = len(env.backend.transcript)
    again = await room.send("retry, reworded", nonce=778)
    assert (again.id, again.content, again.nonce) == (first.id, "retry", "778")
    assert [m.id for m in channel.history()] == [first.id]
    assert [entry[1] for entry in env.backend.transcript[sent:] if entry[0] == "GATEWAY"] == []
    # The nonce counts for five minutes, and only while the message exists.
    await env.advance_time(299)
    assert (await room.send("retry", nonce=778)).id == first.id
    await env.advance_time(1)
    second = await room.send("retry", nonce=778)
    assert second.id != first.id
    await second.delete()
    assert (await room.send("retry", nonce=778)).id not in {first.id, second.id}


async def test_a_nonce_that_is_not_enforced_is_only_echoed(env, room):
    path = f"/channels/{room.id}/messages"
    body = {"content": "hello", "nonce": "abc"}
    first, second = [await env.bot.http.request(Route("POST", path), json=body) for _ in range(2)]
    assert first["id"] != second["id"] and first["nonce"] == "abc"
    assert _events(env, "MESSAGE_CREATE")[-1]["nonce"] == "abc"
    await _refused(env.bot.http.request(Route("POST", path), json={**body, "nonce": "x" * 26}), 400, 50035)
    longest = await env.bot.http.request(Route("POST", path), json={**body, "nonce": "x" * 25})
    assert longest["nonce"] == "x" * 25


async def test_nonces_belong_to_one_author(env, room):
    hook = await room.create_webhook(name="Alerts")
    body = {"content": "report", "nonce": "7", "enforce_nonce": True}
    route = Route("POST", f"/webhooks/{hook.id}/{hook.token}")
    own = await room.send("hello", nonce=7)
    first, second = [await env.bot.http.request(route, json=body, params={"wait": "true"}) for _ in range(2)]
    assert first["id"] == second["id"] != str(own.id)


async def test_interaction_responses_honour_an_enforced_nonce(env, channel, alice):
    data = {"content": "done", "nonce": "9", "enforce_nonce": True}
    ids = []
    for _ in range(2):
        record = env.backend.new_interaction(
            type=2, channel_id=channel.id, user_id=alice.id, guild_id=env.guild.id
        )
        await env.bot.http.request(
            Route("POST", f"/interactions/{record.id}/{record.token}/callback"),
            json={"type": 4, "data": data},
        )
        ids.append(record.message_id)
        followup = Route("POST", f"/webhooks/{env.backend.application_id}/{record.token}")
        for _ in range(2):
            ids.append(int((await env.bot.http.request(followup, json=data))["id"]))
    assert len(set(ids)) == 1
    assert len(channel.history()) == 1


# ----------------------------------------------------------------- replies


async def test_replying_to_a_missing_message(env, channel, room):
    message = await room.send("hello")
    await message.delete()
    await _refused(message.reply("too late"), 400, 50035)
    assert channel.history() == []
    sent = await room.send("anyway", reference=message.to_reference(fail_if_not_exists=False))
    assert (sent.type, sent.reference) == (discord.MessageType.default, None)


async def test_system_messages_cannot_be_replied_to(env, room):
    message = await room.send("rules")
    await message.pin()
    (notice,) = [m async for m in room.history() if m.type is discord.MessageType.pins_add]
    await _refused(notice.reply("noted"), 400, 50035)


async def test_a_reply_says_when_its_original_is_gone(env, room, alice, channel):
    original = await alice.send(channel, "question")
    reply = await room.get_partial_message(original.id).reply("answer")
    thread = await room.get_partial_message(original.id).create_thread(name="topic")
    assert (await room.fetch_message(reply.id)).reference.resolved.content == "question"
    await alice.delete(original)
    fetched = await room.fetch_message(reply.id)
    assert isinstance(fetched.reference.resolved, discord.DeletedReferencedMessage)
    (starter,) = [m async for m in thread.history()]
    assert isinstance(starter.reference.resolved, discord.DeletedReferencedMessage)
    route = Route("GET", f"/channels/{room.id}/messages/{(await room.send('plain')).id}")
    assert "referenced_message" not in await env.bot.http.request(route)


async def test_a_message_command_response_points_at_its_message(env, channel, alice):
    @env.bot.tree.context_menu(name="Quote")
    async def quote(interaction: discord.Interaction, message: discord.Message) -> None:
        await interaction.response.send_message("quoted")
        await interaction.followup.send("more")

    await env.bot.tree.sync()
    target = await alice.send(channel, "original")
    result = await alice.context_menu(channel, "Quote", target)
    room = env.bot.get_channel(channel.id)
    response = await room.fetch_message(result.response.id)
    assert response.type is discord.MessageType.context_menu_command
    assert response.reference.resolved.content == "original"
    assert (await room.fetch_message(result.followups[0].id)).reference is None
    await alice.delete(target)
    response = await room.fetch_message(result.response.id)
    assert isinstance(response.reference.resolved, discord.DeletedReferencedMessage)


# ------------------------------------------------------------------- edits


async def test_moderators_may_only_hide_embeds_on_other_peoples_messages(env, channel, room, alice):
    message = await room.fetch_message((await alice.send(channel, "https://example.org")).id)
    assert (await message.edit(suppress=True)).flags.suppress_embeds
    assert not (await message.edit(suppress=False)).flags.suppress_embeds
    await _refused(message.edit(content="changed"), 403, 50005)
    await _refused(message.edit(content="changed", suppress=True), 403, 50005)
    _revoke(env, administrator=True, manage_messages=True)
    before = len(_events(env, "MESSAGE_UPDATE"))
    await _refused(message.edit(suppress=True), 403, 50013)
    assert len(_events(env, "MESSAGE_UPDATE")) == before
    assert (await (await room.send("mine")).edit(suppress=True)).flags.suppress_embeds


async def test_poll_messages_cannot_be_edited(env, room):
    poll = discord.Poll(question="Lunch?", duration=timedelta(hours=1)).add_answer(text="Soup")
    message = await room.send(poll=poll)
    await _refused(message.edit(content="changed"), 400, 520003)
    assert _events(env, "MESSAGE_UPDATE") == []
    assert (await message.end_poll()).poll.is_finalised()


async def test_edit_and_publish_responses_keep_the_bots_own_reaction(env, room):
    news = env.bot.get_channel(env.guild.create_news_channel("news").id)
    for target in (room, news):
        message = await target.send("hello")
        await message.add_reaction("👍")
        assert (await message.edit(content="edited")).reactions[0].me
    published = await env.bot.http.request(
        Route("POST", f"/channels/{news.id}/messages/{message.id}/crosspost")
    )
    assert published["reactions"][0]["me"] is True
    assert _events(env, "MESSAGE_UPDATE")[-1]["reactions"][0]["me"] is True


# ---------------------------------------------------------- bulk deletion


async def test_bulk_delete_refuses_duplicates_and_old_messages(env, channel, room):
    old = await room.send("old")
    await env.advance_time(14 * 86400)
    new = await room.send("new")
    await _refused(room.delete_messages([new, new]), 400, 50035)
    assert len(channel.history()) == 2
    await env.advance_time(1)
    await _refused(room.delete_messages([old, new]), 400, 50034)
    # An ID says when it was made, so a missing message can be too old as well.
    await old.delete()
    await _refused(room.delete_messages([old, new]), 400, 50034)
    assert [m.id for m in channel.history()] == [new.id]
    assert _events(env, "MESSAGE_DELETE_BULK") == []


async def test_bulk_delete_takes_messages_up_to_two_weeks_old(env, channel, room):
    messages = [await room.send("note") for _ in range(2)]
    await env.advance_time(14 * 86400)
    await room.delete_messages(messages)
    assert channel.history() == []


async def test_bulk_delete_is_refused_in_dms(env, alice):
    dm = await (await env.bot.fetch_user(alice.id)).create_dm()
    ids = [(await dm.send("note")).id for _ in range(2)]
    await _refused(env.bot.http.delete_messages(dm.id, ids), 400, 50003)
    assert len([m async for m in dm.history()]) == 2


# --------------------------------------------------------------- reactions


@pytest.mark.parametrize("emoji", ["not_an_emoji", "hello", "5", "é", "👍 ok", "name:", ":1:", "👍👍"])
async def test_text_that_is_not_an_emoji_cannot_be_a_reaction(env, channel, room, alice, emoji):
    message = await room.send("hello")
    with pytest.raises(discord.HTTPException) as caught:
        await env.bot.http.add_reaction(room.id, message.id, emoji)
    assert caught.value.code == 10014
    with pytest.raises(simcord.BackendError):
        await alice.react(message, emoji)
    assert (await room.fetch_message(message.id)).reactions == []


@pytest.mark.parametrize(
    "emoji", ["👍🏽", "❤️", "❤", "1️⃣", "🇫🇷", "🇦", "👩‍💻", "🏴󠁧󠁢󠁳󠁣󠁴󠁿", "\u2139\ufe0f", "party:123456789012345678"]
)
async def test_every_shape_of_emoji_can_be_a_reaction(room, emoji):
    message = await room.send("hello")
    await message.add_reaction(emoji)
    assert len((await room.fetch_message(message.id)).reactions) == 1


# --------------------------------------------------------------- responses


async def test_a_webhook_upload_always_answers_with_the_message(env, room):
    hook = await room.create_webhook(name="Alerts")
    route = Route("POST", f"/webhooks/{hook.id}/{hook.token}")
    assert await env.bot.http.request(route, json={"content": "hi"}, params={"wait": "false"}) is None
    router = simcord.http.router
    file = discord.File(__file__, filename="report.txt")
    sent = router.dispatch(env.backend, "POST", route.url.split("/v10")[1], json={}, files=[file])
    assert sent["attachments"][0]["filename"] == "report.txt"
