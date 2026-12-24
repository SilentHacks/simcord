"""Threads archive after their wait, and an archived thread allows little until it is reopened."""

import asyncio
import datetime

import discord
import pytest
from discord.ext import commands
from discord.http import Route

import simcord

HOUR = 3600
PUBLIC = discord.ChannelType.public_thread


@pytest.fixture
async def room(env, channel):
    return env.bot.get_channel(channel.id)


async def _is_archived(env, thread) -> bool:
    return (await env.bot.fetch_channel(thread.id)).archived


async def _refused(call, status=400, code=50083):
    with pytest.raises((discord.HTTPException, simcord.BackendError)) as caught:
        await call
    assert (caught.value.status, caught.value.code) == (status, code)


def _events(env, start=0):
    return [(name, body) for kind, name, body in env.backend.transcript[start:] if kind == "GATEWAY"]


@pytest.mark.parametrize("minutes", (60, 1440, 4320, 10080))
async def test_an_idle_thread_archives_exactly_at_its_setting(env, room, minutes):
    thread = await room.create_thread(name="idle", type=PUBLIC, auto_archive_duration=minutes)
    log = len(env.guild.audit_log())
    await env.advance_time(minutes * 60 - 1)
    assert not await _is_archived(env, thread)
    start = len(env.backend.transcript)
    await env.advance_time(1)
    assert await _is_archived(env, thread)
    assert [name for name, _ in _events(env, start)] == ["THREAD_UPDATE"]
    stamp = (await env.bot.fetch_channel(thread.id)).archive_timestamp
    assert stamp == env.now()
    # Nobody asked for it, so the audit log does not mention it.
    assert len(env.guild.audit_log()) == log
    start = len(env.backend.transcript)
    await env.advance_time(minutes * 60 * 2)
    assert _events(env, start) == []


async def test_activity_restarts_the_wait(env, room, channel, alice):
    thread = await room.create_thread(name="busy", type=PUBLIC, auto_archive_duration=60)

    async def by_sending():
        await alice.send(channel.threads[0], "still here")

    async def by_reopening():
        await thread.edit(archived=True)
        await thread.edit(archived=False)

    async def by_changing_the_setting():
        await thread.edit(auto_archive_duration=1440)
        await thread.edit(auto_archive_duration=60)

    await env.advance_time(HOUR - 1)
    for act in (by_sending, by_reopening, by_changing_the_setting):
        await act()
        await env.advance_time(HOUR - 1)
        assert not await _is_archived(env, thread), act.__name__
    await env.advance_time(1)
    assert await _is_archived(env, thread)


async def test_other_changes_do_not_restart_the_wait(env, room):
    thread = await room.create_thread(name="quiet", type=PUBLIC, auto_archive_duration=60)
    message = await thread.send("hello")
    await env.advance_time(HOUR - 1)
    await message.add_reaction("👍")
    await message.edit(content="hello again")
    await message.pin()
    await thread.edit(name="renamed")
    await env.advance_time(1)
    assert await _is_archived(env, thread)


async def test_a_longer_jump_archives_each_thread_at_its_own_time(env, room):
    long = await room.create_thread(name="long", type=PUBLIC, auto_archive_duration=1440)
    short = await room.create_thread(name="short", type=PUBLIC, auto_archive_duration=60)
    made = env.now()
    await env.advance_time(3 * 24 * HOUR)
    waits = {
        thread.id: (thread.archive_timestamp - made).total_seconds()
        async for thread in room.archived_threads()
    }
    assert waits == {long.id: 24 * HOUR, short.id: HOUR}


async def test_a_deleted_thread_does_not_archive(env, room):
    thread = await room.create_thread(name="gone", type=PUBLIC, auto_archive_duration=60)
    await thread.delete()
    start = len(env.backend.transcript)
    await env.advance_time(2 * HOUR)
    assert _events(env, start) == []


async def test_the_wait_survives_a_restart(env, room):
    thread = await room.create_thread(name="idle", type=PUBLIC, auto_archive_duration=60)
    await env.advance_time(HOUR / 2)
    await env.restart_bot(commands.Bot(command_prefix="!", intents=discord.Intents.all()))
    assert env.bot.get_channel(thread.id) is not None
    await env.advance_time(HOUR / 2)
    assert await _is_archived(env, thread)
    await env.restart_bot(commands.Bot(command_prefix="!", intents=discord.Intents.all()))
    assert env.bot.get_channel(thread.id) is None


async def test_a_bot_waiting_in_a_thread_can_carry_on(env, room, channel, alice):
    """A send reopens the thread, so a slow conversation is not cut off."""
    refused = []

    @env.bot.command()
    async def work(ctx):
        progress = await ctx.send("working")
        await asyncio.sleep(2 * HOUR)
        try:
            await progress.edit(content="done")
        except discord.HTTPException as error:
            refused.append(error.code)
        await ctx.send("done")

    thread = await room.create_thread(name="slow", type=PUBLIC, auto_archive_duration=60)
    await alice.send(channel.threads[0], "!work")
    await env.advance_time(2 * HOUR - 1)
    assert await _is_archived(env, thread)
    await env.advance_time(1)
    assert refused == [50083]
    assert not await _is_archived(env, thread)
    assert [m.content async for m in thread.history(limit=1)] == ["done"]


async def test_a_pinned_post_waits_until_it_is_unpinned(env):
    forum = env.guild.create_forum_channel("help")
    post = (await env.bot.get_channel(forum.id).create_thread(name="rules", content="Read me")).thread
    await post.edit(pinned=True, auto_archive_duration=60)
    await post.send("news")
    await env.advance_time(10 * HOUR)
    assert not await _is_archived(env, post)
    await post.edit(pinned=False)
    await env.advance_time(HOUR - 1)
    assert not await _is_archived(env, post)
    await env.advance_time(1)
    assert await _is_archived(env, post)


async def test_archiving_unpins_a_post_and_moves_its_stamp(env):
    forum = env.guild.create_forum_channel("help")
    post = (await env.bot.get_channel(forum.id).create_thread(name="rules", content="Read me")).thread
    await post.edit(pinned=True)
    await env.advance_time(5)
    await post.edit(archived=True)
    current = await env.bot.fetch_channel(post.id)
    assert (current.archived, current.flags.pinned) == (True, False)
    assert current.archive_timestamp == env.now()
    await env.advance_time(5)
    current = await post.edit(archived=False)
    assert current.archive_timestamp == env.now() and not current.flags.pinned


async def test_an_archived_thread_is_only_edited_by_reopening_it(env, room):
    thread = await room.create_thread(name="before", type=PUBLIC)
    await thread.edit(archived=True)
    before = len(env.backend.transcript), len(env.guild.audit_log())
    for change in (
        {"name": "after"},
        {"locked": True},
        {"slowmode_delay": 5},
        {"auto_archive_duration": 60},
        {"name": "after", "archived": True},
    ):
        await _refused(thread.edit(**change))
    assert _events(env, before[0]) == [] and len(env.guild.audit_log()) == before[1]
    await thread.edit(archived=True)  # already so
    edited = await thread.edit(name="after", archived=False)
    assert (edited.name, edited.archived) == ("after", False)


async def test_members_cannot_act_in_an_archived_thread(env, room, channel, alice):
    @env.bot.tree.command(name="hello", description="Say hello")
    async def hello(interaction):
        await interaction.response.send_message("hello")

    @env.bot.tree.context_menu(name="Quote")
    async def quote(interaction, message: discord.Message):
        await interaction.response.send_message(message.content)

    await env.bot.tree.sync()

    class Form(discord.ui.Modal, title="Report"):
        note = discord.ui.TextInput(label="Note", custom_id="note")

        async def on_submit(self, interaction):
            await interaction.response.send_message(self.note.value)

    class Panel(discord.ui.View):
        @discord.ui.button(label="Report")
        async def report(self, interaction, button):
            await interaction.response.send_modal(Form())

    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions |= discord.Permissions(pin_messages=True).value
    thread = await room.create_thread(name="topic", type=PUBLIC)
    handle = channel.threads[0]
    panel = await thread.send("Panel", view=Panel())
    poll = await thread.send(poll=discord.Poll("Lunch?", datetime.timedelta(hours=1)).add_answer(text="Soup"))
    own = await alice.send(handle, "mine")
    await alice.react(own, "👍")
    form = await alice.click(panel, label="Report")
    assert "hello" in alice.available_commands(handle)
    await thread.edit(archived=True)

    start = len(env.backend.transcript)
    for act in (
        alice.edit(own, "changed"),
        alice.delete(own),
        alice.react(own, "🎉"),
        alice.unreact(own, "👍"),
        alice.set_reaction(own, "👍", reacted=False),
        alice.set_pinned(own, True),
        alice.vote(poll, answer=1),
        alice.remove_vote(poll, answer=1),
        alice.set_poll_votes(poll, answers=[1]),
        alice.context_menu(handle, "Quote", own),
    ):
        await _refused(act)
    with pytest.raises(NotImplementedError, match="archived thread"):
        await alice.click(panel, label="Report")
    assert alice.available_commands(handle) == ()
    with pytest.raises(simcord.SetupError, match="archived-thread"):
        await alice.slash(handle, "hello")
    assert _events(env, start) == []
    assert await _is_archived(env, thread)

    # What was already under way can finish, and sending reopens the thread.
    result = await alice.submit_modal(form, {"note": "All fine"})
    assert result.response.content == "All fine"
    assert not await _is_archived(env, thread)
    await alice.edit(own, "changed")
    await alice.slash(handle, "hello")


async def test_members_still_send_and_forward_unless_the_thread_is_locked(env, room, channel, alice):
    thread = await room.create_thread(name="topic", type=PUBLIC)
    handle = channel.threads[0]
    source = await alice.send(channel, "news")
    for locked in (False, True):
        for act in (lambda: alice.send(handle, "hi"), lambda: alice.forward(source, handle)):
            await thread.edit(archived=False)
            await thread.edit(archived=True, locked=locked)
            if locked:
                await _refused(act(), 403, 50001)
            else:
                await act()
            assert await _is_archived(env, thread) is locked


async def test_a_service_notice_does_not_reopen_an_archived_thread(env, room, alice):
    thread = await room.create_thread(name="old", type=PUBLIC)
    await thread.edit(archived=True)
    await thread.add_user(discord.Object(alice.id))
    assert (await anext(thread.history())).type is discord.MessageType.recipient_add
    assert await _is_archived(env, thread)


async def test_deleting_an_archived_thread_reaches_the_bot(env, room):
    seen = []

    @env.bot.listen()
    async def on_raw_thread_delete(payload):
        seen.append(payload.thread_id)

    thread = await room.create_thread(name="old", type=PUBLIC)
    await thread.edit(archived=True)
    env.backend.delete_channel(thread.id)
    await env.settle()
    assert seen == [thread.id]


async def test_the_bot_is_not_told_of_threads_it_could_never_see(env, channel, alice):
    everyone = env.backend.get_guild(env.guild.id).roles[env.guild.id]
    everyone.permissions &= ~discord.Permissions(manage_threads=True, administrator=True).value
    for role_id in list(env.backend.get_member(env.guild.id, env.bot.user.id).role_ids):
        env.backend.get_guild(env.guild.id).roles[role_id].permissions = everyone.permissions
    thread = env.backend.create_thread(channel.id, "secret", alice.id, type=12, auto_archive_duration=60)
    seen = []

    @env.bot.listen()
    async def on_socket_event_type(name):
        seen.append(name)

    dropped = len(env.backend.transcript)
    await env.advance_time(HOUR)
    assert env.backend.get_channel(thread.id).thread_metadata.archived
    env.backend.delete_channel(thread.id)
    await env.settle()
    assert [entry[1] for entry in env.backend.transcript[dropped:] if entry[0] == "DROPPED"] == [
        "THREAD_UPDATE",
        "THREAD_DELETE",
    ]


async def test_a_thread_archives_quietly_during_an_outage(env, room):
    thread = await room.create_thread(name="idle", type=PUBLIC, auto_archive_duration=60)
    await env.guild.set_unavailable()
    await env.advance_time(HOUR)
    await env.guild.set_available()
    assert await _is_archived(env, thread)


@pytest.mark.parametrize("minutes", (0, 59, 61, 123, 10081))
async def test_only_documented_waits_are_accepted(env, room, minutes):
    thread = await room.create_thread(name="topic", type=PUBLIC)
    message = await room.send("hello")
    body = {"name": "x", "auto_archive_duration": minutes}
    for method, path, extra in (
        ("POST", f"/channels/{room.id}/threads", {"type": 11}),
        ("POST", f"/channels/{room.id}/messages/{message.id}/threads", {}),
        ("PATCH", f"/channels/{thread.id}", {}),
    ):
        await _refused(env.bot.http.request(Route(method, path), json={**body, **extra}), 400, 50035)
    assert env.backend.get_guild(env.guild.id).thread_ids == [thread.id]
