"""Where a webhook message lands: its channel, a thread inside it, or a new forum post."""

import discord
import pytest
from discord.http import Route

from simcord.http.router import UnsupportedField


async def _refused(call, status, code):
    with pytest.raises(discord.HTTPException) as caught:
        await call
    assert (caught.value.status, caught.value.code) == (status, code)


@pytest.fixture
async def hook(env, channel):
    return await env.bot.get_channel(channel.id).create_webhook(name="Alerts")


async def _thread(env, channel, name="reports"):
    room = env.bot.get_channel(channel.id)
    return await room.create_thread(name=name, type=discord.ChannelType.public_thread)


async def test_a_webhook_sends_fetches_edits_and_deletes_in_a_thread(env, channel, hook):
    thread = await _thread(env, channel)
    message = await hook.send("report", thread=thread, wait=True)
    assert message.id not in {m.id for m in channel.history()}
    assert (await thread.fetch_message(message.id)).content == "report"
    assert (await hook.fetch_message(message.id, thread=thread)).content == "report"
    await hook.edit_message(message.id, content="corrected", thread=thread)
    assert (await thread.fetch_message(message.id)).content == "corrected"
    # Without the thread, the message is not in the webhook's channel.
    await _refused(hook.fetch_message(message.id), 404, 10008)
    await _refused(hook.edit_message(message.id, content="no"), 404, 10008)
    await _refused(hook.delete_message(message.id), 404, 10008)
    await hook.delete_message(message.id, thread=thread)
    assert [m async for m in thread.history()] == []


async def test_a_webhook_cannot_reach_a_thread_of_another_channel(env, channel, hook):
    elsewhere = await _thread(env, env.guild.create_text_channel("elsewhere"))
    before = len(env.backend.transcript)
    for target in (elsewhere, discord.Object(channel.id + 1), discord.Object(elsewhere.parent_id)):
        await _refused(hook.send("report", thread=target, wait=True), 404, 10003)
    assert [e for e in env.backend.transcript[before:] if e[0] == "GATEWAY"] == []
    assert channel.history() == [] and [m async for m in elsewhere.history()] == []


async def test_a_webhook_message_wakes_an_archived_thread(env, channel, hook):
    thread = await _thread(env, channel)
    message = await hook.send("first", thread=thread, wait=True)
    await thread.edit(archived=True, locked=True)
    await _refused(hook.edit_message(message.id, content="no", thread=thread), 400, 50083)
    await _refused(hook.delete_message(message.id, thread=thread), 400, 50083)
    assert (await hook.fetch_message(message.id, thread=thread)).content == "first"
    await hook.send("second", thread=thread)
    current = await env.bot.fetch_channel(thread.id)
    assert (current.archived, current.locked) == (False, True)


async def test_a_forum_webhook_starts_a_post(env):
    forum = env.guild.create_forum_channel("help")
    room = env.bot.get_channel(forum.id)
    await room.edit(available_tags=[discord.ForumTag(name="bug")])
    tag = (await env.bot.fetch_channel(forum.id)).available_tags[0]
    hook = await room.create_webhook(name="Alerts")
    message = await hook.send("It broke", thread_name="Outage", applied_tags=[tag], wait=True)
    (post,) = forum.threads
    assert (post.id, post.name) == (message.id, "Outage")
    native = env.bot.get_channel(post.id)
    assert (native.owner_id, native.me, native.applied_tags) == (hook.id, None, [tag])
    assert native.starter_message.id == message.id
    assert await native.fetch_members() == []
    reply = await hook.send("More", thread=native, wait=True)
    assert reply.channel.id == post.id
    entry = env.guild.audit_log()[-1]
    assert (int(entry.action_type), entry.user_id, entry.target_id) == (110, None, post.id)
    await env.restart_bot(type(env.bot)(command_prefix="!", intents=env.bot.intents))
    assert env.bot.get_channel(post.id).name == "Outage"


async def test_a_forum_webhook_needs_exactly_one_destination(env, channel, hook):
    forum = env.guild.create_forum_channel("help")
    forum_hook = await env.bot.get_channel(forum.id).create_webhook(name="Alerts")
    await _refused(forum_hook.send("x", wait=True), 400, 220001)
    message = await forum_hook.send("x", thread_name="Post", wait=True)
    both = Route("POST", f"/webhooks/{forum_hook.id}/{forum_hook.token}")
    body = {"content": "x", "thread_name": "Post"}
    await _refused(env.bot.http.request(both, json=body, params={"thread_id": message.id}), 400, 220002)
    await _refused(hook.send("x", thread_name="Post", wait=True), 400, 220003)
    await _refused(forum_hook.send("x", thread_name="x" * 101, wait=True), 400, 50035)
    await _refused(
        forum_hook.send("x", thread_name="Post", applied_tags=[discord.Object(5)], wait=True), 400, 50035
    )
    with pytest.raises(UnsupportedField):
        await env.bot.http.request(
            both, json={"content": "x", "applied_tags": ["5"]}, params={"thread_id": message.id}
        )
    assert len(forum.threads) == 1 and channel.history() == []


async def test_a_repeated_nonce_does_not_start_a_second_post(env):
    forum = env.guild.create_forum_channel("help")
    hook = await env.bot.get_channel(forum.id).create_webhook(name="Alerts")
    body = {"content": "x", "thread_name": "Post", "nonce": "1", "enforce_nonce": True}
    route = Route("POST", f"/webhooks/{hook.id}/{hook.token}")
    first, second = [await env.bot.http.request(route, json=body, params={"wait": "true"}) for _ in range(2)]
    assert first["id"] == second["id"] and len(forum.threads) == 1
    post = {"name": "Post", "message": {"content": "x", "nonce": "1", "enforce_nonce": True}}
    route = Route("POST", f"/channels/{forum.id}/threads")
    first, second = [await env.bot.http.request(route, json=post) for _ in range(2)]
    assert first["id"] == second["id"] == second["message"]["id"] and len(forum.threads) == 2
    assert len([entry for entry in env.guild.audit_log() if int(entry.action_type) == 110]) == 2


async def test_interaction_messages_stay_in_their_channel(env, channel, alice):
    thread = await _thread(env, channel)
    record = env.backend.new_interaction(
        type=2, channel_id=channel.id, user_id=alice.id, guild_id=env.guild.id
    )
    record.defer_update()
    route = Route("POST", f"/webhooks/{env.backend.application_id}/{record.token}")
    await _refused(
        env.bot.http.request(route, json={"content": "x"}, params={"thread_id": thread.id}), 404, 10003
    )
    with pytest.raises(UnsupportedField) as caught:
        await env.bot.http.request(route, json={"content": "x", "thread_name": "Post"})
    assert caught.value.fields == ["thread_name"]
    sent = await env.bot.http.request(route, json={"content": "x"}, params={"thread_id": channel.id})
    assert sent["channel_id"] == str(channel.id)


async def test_renaming_a_webhook_names_its_new_messages(env, channel, hook):
    room = env.bot.get_channel(channel.id)
    old = await hook.send("one", wait=True)
    renamed = await hook.edit(name="Reports")
    new = await renamed.send("two", wait=True)
    named = await renamed.send("three", username="Custom", wait=True)
    names = [(await room.fetch_message(m.id)).author.name for m in (old, new, named)]
    assert names == ["Alerts", "Reports", "Custom"]
    handle = env.guild.create_webhook(channel, "Builder")
    assert (await handle.send("four")).author.name == "Builder"
