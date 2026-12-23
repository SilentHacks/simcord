import datetime

import discord
import pytest

UTC = datetime.UTC
START = datetime.datetime(2027, 1, 1, 18, 0, tzinfo=UTC)
END = datetime.datetime(2027, 1, 1, 20, 0, tzinfo=UTC)


async def test_create_external_event(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    event = await guild.create_scheduled_event(
        name="Community Meetup",
        start_time=START,
        end_time=END,
        entity_type=discord.EntityType.external,
        location="Online",
    )
    await env.settle()

    assert event.id in env.backend.get_guild(env.guild.id).scheduled_events
    fetched = await guild.fetch_scheduled_events()
    assert [e.name for e in fetched] == ["Community Meetup"]


async def test_create_event_requires_create_events(env, channel):
    """Creating an external event requires CREATE_EVENTS (guild-scheduled-event.mdx 495-497)."""
    guild = env.bot.get_guild(env.guild.id)
    mask = ~discord.Permissions(create_events=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask
    with pytest.raises(discord.Forbidden):
        await guild.create_scheduled_event(
            name="nope",
            start_time=START,
            end_time=END,
            entity_type=discord.EntityType.external,
            location="Online",
        )


async def test_subscribe_and_status_change(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    event = await guild.create_scheduled_event(
        name="Standup",
        start_time=START,
        end_time=END,
        entity_type=discord.EntityType.external,
        location="HQ",
    )
    await env.settle()

    await alice.subscribe_event(event.id)
    users = [u async for u in event.users()]
    assert [u.id for u in users] == [alice.id]
    assert "GUILD_SCHEDULED_EVENT_USER_ADD" in env.transcript()

    await event.edit(status=discord.EventStatus.active)
    await env.settle()
    assert env.backend.get_guild(env.guild.id).scheduled_events[event.id].status == 2

    await event.delete()
    await env.settle()
    assert event.id not in env.backend.get_guild(env.guild.id).scheduled_events


async def test_repeated_subscription_changes_nothing(env, alice):
    bob = env.guild.add_member(env.create_user("bob"))
    event = env.guild.create_scheduled_event(
        "Standup", start_time=START.isoformat(), channel=env.guild.create_voice_channel("Hall")
    )
    seen = []

    async def on_add(_event, user):
        seen.append(("add", user.id))

    async def on_remove(_event, user):
        seen.append(("remove", user.id))

    env.bot.add_listener(on_add, "on_scheduled_event_user_add")
    env.bot.add_listener(on_remove, "on_scheduled_event_user_remove")
    await alice.unsubscribe_event(event)  # never subscribed
    await alice.subscribe_event(event)
    await alice.subscribe_event(event)
    await bob.subscribe_event(event)
    await alice.unsubscribe_event(event)
    await alice.unsubscribe_event(event)
    await env.settle()
    assert seen == [("add", alice.id), ("add", bob.id), ("remove", alice.id)]


async def test_voice_channel_event(env, channel):
    voice = env.guild.create_voice_channel("Stage Hall")
    await env.settle()
    guild = env.bot.get_guild(env.guild.id)
    vc = guild.get_channel(voice.id)
    event = await guild.create_scheduled_event(
        name="Voice Hangout",
        start_time=START,
        entity_type=discord.EntityType.voice,
        channel=vc,
    )
    await env.settle()
    assert env.backend.get_guild(env.guild.id).scheduled_events[event.id].channel_id == voice.id


async def test_event_auto_activates_on_advance_time(env):
    start = env.backend.iso_after(60)
    end = env.backend.iso_after(3600)
    event = env.guild.create_scheduled_event(
        "Soon", start_time=start, entity_type=3, location="Online", end_time=end
    )
    await env.settle()
    assert env.backend.get_guild(env.guild.id).scheduled_events[event.id].status == 1

    await env.advance_time(120)

    assert env.backend.get_guild(env.guild.id).scheduled_events[event.id].status == 2
    assert "GUILD_SCHEDULED_EVENT_UPDATE" in env.transcript()


async def test_event_auto_completes_after_end(env):
    event = env.guild.create_scheduled_event(
        "Brief",
        start_time=env.backend.iso_after(60),
        entity_type=3,
        location="Online",
        end_time=env.backend.iso_after(120),
    )
    await env.settle()

    await env.advance_time(300)

    assert env.backend.get_guild(env.guild.id).scheduled_events[event.id].status == 3


def _set_bot_perms(env, **bits: bool) -> None:
    guild = env.backend.get_guild(env.guild.id)
    for role in guild.roles.values():
        role.permissions = 0
    role_ids = guild.members[env.bot.user.id].role_ids
    guild.roles[role_ids[0]].permissions = discord.Permissions(**bits).value


async def test_scheduled_event_create_list_fetch_edit_delete_permissions(env):
    """S23: create_events vs manage_events, own vs others' events, and hidden channel filtering."""
    guild = env.bot.get_guild(env.guild.id)
    alice = env.guild.add_member(env.create_user("alice"))
    visible_vc = env.guild.create_voice_channel("Public Voice")
    hidden_vc = env.guild.create_voice_channel("Hidden Voice")
    stage = env.guild.create_stage_channel("Stage")
    await env.settle()

    # Hide hidden_vc from the bot.
    await env.bot.get_channel(hidden_vc.id).set_permissions(guild.me, view_channel=False)
    hidden_event = env.guild.create_scheduled_event(
        "Private", channel=hidden_vc, start_time=START.isoformat()
    )
    visible_event = env.guild.create_scheduled_event("Open", channel=visible_vc, start_time=START.isoformat())
    other_ext = env.backend.create_scheduled_event(
        env.guild.id,
        name="Alice Event",
        entity_type=3,
        scheduled_start_time=START.isoformat(),
        scheduled_end_time=END.isoformat(),
        creator_id=alice.id,
        entity_metadata={"location": "Hall"},
    )

    # List filters out hidden-channel events while keeping visible and external events.
    listed_ids = {e.id for e in await guild.fetch_scheduled_events()}
    assert listed_ids == {visible_event.id, other_ext.id}
    with pytest.raises(discord.Forbidden) as exc:
        await guild.fetch_scheduled_event(hidden_event.id)
    assert exc.value.code == 50001

    # Create Events alone can create, edit, and delete the bot's own external event,
    # but cannot edit or delete someone else's event.
    _set_bot_perms(env, create_events=True)
    own = await guild.create_scheduled_event(
        name="Own",
        start_time=START,
        end_time=END,
        entity_type=discord.EntityType.external,
        location="Somewhere",
    )
    await own.edit(name="Own Renamed")
    with pytest.raises(discord.Forbidden):
        await (await guild.fetch_scheduled_event(other_ext.id)).edit(name="Blocked")
    with pytest.raises(discord.Forbidden):
        await (await guild.fetch_scheduled_event(other_ext.id)).delete()
    await own.delete()

    # Manage Events alone cannot create, but can edit/delete another user's external event.
    _set_bot_perms(env, manage_events=True)
    with pytest.raises(discord.Forbidden):
        await guild.create_scheduled_event(
            name="Blocked",
            start_time=START,
            end_time=END,
            entity_type=discord.EntityType.external,
            location="Somewhere",
        )
    await (await guild.fetch_scheduled_event(other_ext.id)).edit(name="Moderated")
    await (await guild.fetch_scheduled_event(other_ext.id)).delete()

    # Voice event creation requires create_events + view_channel + connect.
    _set_bot_perms(env, create_events=True, view_channel=True)
    with pytest.raises(discord.Forbidden):
        await guild.create_scheduled_event(
            name="No Connect",
            start_time=START,
            entity_type=discord.EntityType.voice,
            channel=guild.get_channel(visible_vc.id),
        )
    _set_bot_perms(env, create_events=True, view_channel=True, connect=True)
    vc_ev = await guild.create_scheduled_event(
        name="With Connect",
        start_time=START,
        entity_type=discord.EntityType.voice,
        channel=guild.get_channel(visible_vc.id),
    )
    await vc_ev.delete()

    # Stage event creation requires create_events + stage moderator permissions.
    _set_bot_perms(env, create_events=True, view_channel=True, manage_channels=True, move_members=True)
    with pytest.raises(discord.Forbidden):
        await guild.create_scheduled_event(
            name="No Mute",
            start_time=START,
            entity_type=discord.EntityType.stage_instance,
            channel=guild.get_channel(stage.id),
        )
    _set_bot_perms(
        env,
        create_events=True,
        view_channel=True,
        manage_channels=True,
        mute_members=True,
        move_members=True,
    )
    st_ev = await guild.create_scheduled_event(
        name="Stage Event",
        start_time=START,
        entity_type=discord.EntityType.stage_instance,
        channel=guild.get_channel(stage.id),
    )
    await st_ev.delete()


_SCHEDULED, _ACTIVE, _COMPLETED, _CANCELED = discord.EventStatus


@pytest.mark.parametrize("new", list(discord.EventStatus))
@pytest.mark.parametrize("old", list(discord.EventStatus))
async def test_event_status_moves_only_forward(env, old, new):
    guild = env.bot.get_guild(env.guild.id)
    event = await guild.create_scheduled_event(
        name="Standup",
        start_time=START,
        end_time=END,
        entity_type=discord.EntityType.external,
        location="HQ",
    )
    if old is not _SCHEDULED:
        await env.bot.http.edit_scheduled_event(
            guild.id, event.id, status=(old if old is not _COMPLETED else _ACTIVE).value
        )
    if old is _COMPLETED:
        await env.bot.http.edit_scheduled_event(guild.id, event.id, status=old.value)
    model = env.backend.get_scheduled_event(guild.id, event.id)
    seen, entries = len(env.backend.transcript), len(env.guild.audit_log())

    change = env.bot.http.edit_scheduled_event(guild.id, event.id, name="Changed", status=new.value)
    allowed = {(_SCHEDULED, _ACTIVE), (_ACTIVE, _COMPLETED), (_SCHEDULED, _CANCELED)}
    allowed |= {(_SCHEDULED, _SCHEDULED), (_ACTIVE, _ACTIVE)}  # saying the same again
    if (old, new) in allowed:
        await change
        assert (model.name, model.status) == ("Changed", new.value)
        return
    with pytest.raises(discord.HTTPException) as caught:
        await change
    final = old in (_COMPLETED, _CANCELED)
    assert (caught.value.status, caught.value.code) == (400, 180000 if final else 50035)
    assert (model.name, model.status) == ("Standup", old.value)
    assert [name for kind, name, _ in env.backend.transcript[seen:] if kind == "GATEWAY"] == []
    assert len(env.guild.audit_log()) == entries


async def test_a_finished_event_can_still_be_deleted_but_not_renamed(env):
    guild = env.bot.get_guild(env.guild.id)
    hall = env.guild.create_voice_channel("Hall")
    event = env.guild.create_scheduled_event(
        "Standup", start_time=env.backend.iso_after(60), end_time=env.backend.iso_after(120), channel=hall
    )
    await env.advance_time(120)
    fetched = await guild.fetch_scheduled_event(event.id)
    assert fetched.status is _COMPLETED
    with pytest.raises(discord.HTTPException) as caught:
        await fetched.edit(name="Changed")
    assert caught.value.code == 180000
    await fetched.delete()
    assert event.id not in env.backend.get_guild(guild.id).scheduled_events
