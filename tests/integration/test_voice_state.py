import discord
import pytest


async def test_actor_joins_voice(env, channel, alice):
    voice = env.guild.create_voice_channel("General Voice")
    await env.settle()

    await alice.join_voice(voice, self_mute=True)

    guild = env.bot.get_guild(env.guild.id)
    member = guild.get_member(alice.id)
    assert member.voice is not None
    assert member.voice.channel.id == voice.id
    assert member.voice.self_mute is True
    assert "VOICE_STATE_UPDATE" in env.transcript()


async def test_actor_leaves_voice(env, channel, alice):
    voice = env.guild.create_voice_channel("General Voice")
    await env.settle()
    await alice.join_voice(voice)
    await alice.leave_voice()

    member = env.bot.get_guild(env.guild.id).get_member(alice.id)
    assert member.voice is None
    assert alice.id not in env.guild.voice_states()


async def test_server_mute_via_edit(env, channel, alice):
    voice = env.guild.create_voice_channel("General Voice")
    await env.settle()
    await alice.join_voice(voice)

    guild = env.bot.get_guild(env.guild.id)
    await guild.get_member(alice.id).edit(mute=True)
    await env.settle()

    assert env.guild.voice_states()[alice.id].mute is True


async def test_move_member_between_channels(env, channel, alice):
    first = env.guild.create_voice_channel("First")
    second = env.guild.create_voice_channel("Second")
    await env.settle()
    await alice.join_voice(first)

    guild = env.bot.get_guild(env.guild.id)
    await guild.get_member(alice.id).move_to(guild.get_channel(second.id))
    await env.settle()

    assert env.guild.voice_states()[alice.id].channel_id == second.id
    # The move was recorded in the audit log.
    moves = [e for e in env.guild.audit_log() if e.action_type == 26]
    assert moves


async def test_move_disconnected_member_errors(env, channel, alice):
    voice = env.guild.create_voice_channel("General Voice")
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    with pytest.raises(discord.HTTPException) as exc:
        await guild.get_member(alice.id).move_to(guild.get_channel(voice.id))
    assert exc.value.code == 40032


async def test_leave_voice_when_not_connected_is_noop(env, channel, alice):
    await alice.leave_voice()

    assert "VOICE_STATE_UPDATE" not in env.transcript()
    assert alice.id not in env.guild.voice_states()


async def test_server_mute_recorded_in_audit_log(env, channel, alice):
    voice = env.guild.create_voice_channel("General Voice")
    await env.settle()
    await alice.join_voice(voice)

    guild = env.bot.get_guild(env.guild.id)
    await guild.get_member(alice.id).edit(mute=True)
    await env.settle()

    updates = [e for e in env.guild.audit_log() if e.action_type == 24]  # MEMBER_UPDATE
    assert updates
    assert any(c["key"] == "mute" and c["new_value"] is True for c in updates[-1].changes)


async def test_sample_bot_voice_log_listener(env, alice):
    voice_log = env.guild.create_text_channel("voice-log")
    voice = env.guild.create_voice_channel("General Voice")
    await env.settle()

    await alice.join_voice(voice)
    assert voice_log.last_message.content == "alice joined General Voice"


async def test_invite_member_to_speak_on_stage(env, alice):
    stage = env.guild.create_stage_channel("Stage")
    await env.settle()
    await alice.join_voice(stage)
    # Audience members are suppressed; the bot invites alice to speak.
    env.backend.get_guild(env.guild.id).voice_states[alice.id].suppress = True

    guild = env.bot.get_guild(env.guild.id)
    await guild.get_member(alice.id).edit(suppress=False)
    await env.settle()

    assert env.guild.voice_states()[alice.id].suppress is False


async def test_request_to_speak_as_bot(env):
    stage = env.guild.create_stage_channel("Stage")
    await env.settle()
    # The bot cannot open a real voice connection, so seed its voice state.
    env.backend.set_voice_state(env.guild.id, env.bot.user.id, stage.id, suppress=True)
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    await guild.me.request_to_speak()
    await env.settle()

    assert env.guild.voice_states()[env.bot.user.id].request_to_speak_timestamp is not None


async def test_edit_voice_state_when_disconnected_errors(env, alice):
    env.guild.create_stage_channel("Stage")
    await env.settle()
    guild = env.bot.get_guild(env.guild.id)

    # alice is not connected, so there is no voice state to edit.
    import discord

    with pytest.raises(discord.HTTPException) as exc:
        await guild.get_member(alice.id).edit(suppress=False)
    assert exc.value.code == 40032


async def test_edit_others_voice_state_requires_mute_members(env, alice):
    stage = env.guild.create_stage_channel("Stage")
    await env.settle()
    await alice.join_voice(stage)
    mask = ~discord.Permissions(mute_members=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask

    guild = env.bot.get_guild(env.guild.id)
    with pytest.raises(discord.Forbidden) as exc:
        await guild.get_member(alice.id).edit(suppress=False)
    assert exc.value.code == 50013


async def test_fetch_other_voice_state_requires_connect_and_stage_suppress_requires_stage_channel(env, alice):
    """S50 & S51: fetching another member's voice state requires CONNECT; suppress edits require a stage channel."""
    from discord.http import Route

    voice = env.guild.create_voice_channel("Voice")
    await env.settle()
    await alice.join_voice(voice)

    # S51: cannot apply stage suppression to a user in an ordinary voice channel.
    with pytest.raises(discord.HTTPException) as exc:
        await env.bot.http.request(
            Route(
                "PATCH", "/guilds/{guild_id}/voice-states/{user_id}", guild_id=env.guild.id, user_id=alice.id
            ),
            json={"channel_id": str(voice.id), "suppress": True},
        )
    assert exc.value.code == 50024

    # S50: fetching another member's voice state requires connect on their voice channel.
    fetched = await env.bot.http.get_voice_state(env.guild.id, alice.id)
    assert fetched["channel_id"] == str(voice.id)

    mask = ~discord.Permissions(connect=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask
    with pytest.raises(discord.Forbidden) as exc:
        await env.bot.http.get_voice_state(env.guild.id, alice.id)
    assert exc.value.code == 50013

    # Self voice state (@me) stays readable without connect.
    env.backend.set_voice_state(env.guild.id, env.bot.user.id, voice.id)
    own = await env.bot.http.request(
        Route("GET", "/guilds/{guild_id}/voice-states/@me", guild_id=env.guild.id)
    )
    assert own["channel_id"] == str(voice.id)


async def test_voice_disconnect_on_kick_ban_prune_leave_and_channel_delete(env, alice):
    """S22: kicked, banned, pruned, departed members and deleted-VC occupants disconnect cleanly."""
    vc = env.guild.create_voice_channel("Voice")
    bob = env.guild.add_member(env.create_user("bob"))
    carol = env.guild.add_member(env.create_user("carol"))
    dave = env.guild.add_member(env.create_user("dave"))
    erin = env.guild.add_member(env.create_user("erin"))
    idle = env.guild.add_member(env.create_user("idle"))
    # Give bob/carol/erin a role so prune targets only dave and idle.
    keep_role = env.guild.create_role("Keep")
    for member in (alice, bob, carol, erin):
        env.backend.add_member_role(env.guild.id, member.id, keep_role.id)
    await env.settle()

    for member in (alice, bob, carol, dave, erin):
        await member.join_voice(vc)

    events: list[tuple[str, int, int | None]] = []

    @env.bot.listen()
    async def on_voice_state_update(member, before, after):
        events.append(("voice", member.id, after.channel.id if after.channel else None))

    @env.bot.listen()
    async def on_member_remove(member):
        events.append(
            ("remove", member.id, member.voice.channel.id if member.voice and member.voice.channel else None)
        )

    guild = env.bot.get_guild(env.guild.id)

    # 1. Kick: VOICE_STATE_UPDATE (None) precedes GUILD_MEMBER_REMOVE.
    await guild.kick(discord.Object(alice.id))
    await env.settle()
    assert events[-2:] == [("voice", alice.id, None), ("remove", alice.id, None)]

    # 2. Ban: VOICE_STATE_UPDATE (None) precedes GUILD_MEMBER_REMOVE.
    await guild.ban(discord.Object(bob.id))
    await env.settle()
    assert events[-2:] == [("voice", bob.id, None), ("remove", bob.id, None)]

    # 3. Member leave: VOICE_STATE_UPDATE (None) precedes GUILD_MEMBER_REMOVE.
    env.guild.remove_member(carol)
    await env.settle()
    assert events[-2:] == [("voice", carol.id, None), ("remove", carol.id, None)]

    # 4. Prune: disconnects connected dave; disconnected idle emits no spurious voice update.
    events.clear()
    await guild.prune_members(days=7)
    await env.settle()
    assert ("voice", dave.id, None) in events
    assert ("remove", dave.id, None) in events
    assert all(ev != ("voice", idle.id, None) for ev in events)

    # 5. Delete voice channel: disconnects remaining occupant erin before CHANNEL_DELETE.
    events.clear()
    await env.bot.get_channel(vc.id).delete()
    await env.settle()
    assert events == [("voice", erin.id, None)]
    assert env.guild.voice_states() == {}
    assert guild.get_member(erin.id).voice is None
    with pytest.raises(discord.HTTPException) as exc:
        await env.bot.http.get_voice_state(env.guild.id, erin.id)
    assert exc.value.code == 40032
