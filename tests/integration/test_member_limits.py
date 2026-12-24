"""Channel limits that hold simulated members back, but not the bot or the builders."""

import discord
import pytest

import simcord


async def _refused(attempt, code=20016):
    with pytest.raises(simcord.BackendError) as caught:
        await attempt
    assert caught.value.code == code


async def test_slowmode_makes_a_member_wait(env, channel, alice):
    room = env.bot.get_channel(channel.id)
    await room.edit(slowmode_delay=60)
    first = await alice.send(channel, "one")
    await _refused(alice.send(channel, "two"))
    await _refused(alice.forward(first, channel))
    # The wait is per member and per channel, and never holds the bot back.
    await env.guild.add_member(env.create_user("bob")).send(channel, "mine")
    await alice.send(env.guild.create_text_channel("elsewhere"), "here")
    await room.send("a")
    await room.send("b")
    await alice.delete(first)
    await _refused(alice.send(channel, "two"))
    await env.advance_time(59)
    await _refused(alice.send(channel, "two"))
    await env.advance_time(1)
    await alice.send(channel, "two")
    await env.bot.get_channel(channel.id).edit(slowmode_delay=0)
    await alice.send(channel, "three")


@pytest.mark.parametrize(
    ("permission", "exempt"),
    [("bypass_slowmode", True), ("administrator", True), ("manage_messages", False)],
)
async def test_only_bypass_slowmode_lifts_the_wait(env, channel, permission, exempt):
    # change-log.mdx: since February 23, 2026 Manage Messages no longer does.
    role = env.guild.create_role("Helper", permissions=discord.Permissions(**{permission: True}))
    helper = env.guild.add_member(env.create_user("helper"), roles=[role])
    await env.bot.get_channel(channel.id).edit(slowmode_delay=60)
    await helper.send(channel, "one")
    if exempt:
        await helper.send(channel, "two")
    else:
        await _refused(helper.send(channel, "two"))


async def test_a_blocked_message_starts_no_wait(env, channel, alice):
    await env.bot.get_channel(channel.id).edit(slowmode_delay=60)
    await env.bot.get_guild(env.guild.id).create_automod_rule(
        name="Rule",
        event_type=discord.AutoModRuleEventType.message_send,
        trigger=discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.keyword, keyword_filter=["spam"]),
        actions=[discord.AutoModRuleAction()],
        enabled=True,
    )
    await alice.send(channel, "spam")
    await alice.send(channel, "hello")
    assert [m.content for m in channel.history()] == ["hello"]


async def test_a_full_voice_channel_refuses_members(env, alice):
    voice = env.guild.create_voice_channel("Room", user_limit=1)
    await alice.join_voice(voice)
    bob = env.guild.add_member(env.create_user("bob"))
    with pytest.raises(simcord.SetupError, match="full"):
        await bob.join_voice(voice)
    assert bob.id not in env.backend.guilds[env.guild.id].voice_states
    await alice.join_voice(voice, self_mute=True)  # already inside
    mover = env.guild.create_role("Mover", permissions=discord.Permissions(move_members=True))
    await env.guild.add_member(env.create_user("carol"), roles=[mover]).join_voice(voice)
    await alice.leave_voice()
    with pytest.raises(simcord.SetupError, match="full"):
        await bob.join_voice(voice)
    unlimited = env.guild.create_voice_channel("Open")
    await alice.join_voice(unlimited)
    await bob.join_voice(unlimited)
