import discord
import pytest


async def test_stage_instance_lifecycle(env):
    stage = env.guild.create_stage_channel("Town Hall")
    await env.settle()

    cached = env.bot.get_channel(stage.id)
    instance = await cached.create_instance(topic="Weekly Q&A")
    await env.settle()
    assert instance.topic == "Weekly Q&A"

    fetched = await cached.fetch_instance()
    assert fetched.topic == "Weekly Q&A"

    await instance.edit(topic="Updated")
    await env.settle()
    assert (await cached.fetch_instance()).topic == "Updated"

    await instance.delete()
    await env.settle()
    http = env.bot.http
    for attempt in (
        cached.fetch_instance,
        lambda: http.edit_stage_instance(stage.id, topic="Again"),
        lambda: http.delete_stage_instance(stage.id),
    ):
        with pytest.raises(discord.NotFound) as caught:
            await attempt()
        assert caught.value.code == 10067
    with pytest.raises(discord.NotFound) as caught:
        await http.get_stage_instance(123)
    assert caught.value.code == 10003


async def test_duplicate_stage_instance_rejected(env):
    stage = env.guild.create_stage_channel("Town Hall")
    await env.settle()
    cached = env.bot.get_channel(stage.id)
    await cached.create_instance(topic="first")
    await env.settle()

    with pytest.raises(discord.HTTPException) as exc:
        await cached.create_instance(topic="second")
    assert exc.value.code == 150006


async def test_deleting_stage_channel_closes_instance(env):
    stage = env.guild.create_stage_channel("Town Hall")
    await env.settle()
    cached = env.bot.get_channel(stage.id)
    await cached.create_instance(topic="live")
    await env.settle()

    await cached.delete()
    await env.settle()
    assert stage.id not in env.backend.stage_instances


async def test_stage_instance_links_matching_scheduled_event_and_rejects_mismatch(env):
    stage = env.guild.create_stage_channel("Town Hall")
    other_stage = env.guild.create_stage_channel("Side Room")
    matching = env.guild.create_scheduled_event(
        "Town Hall Live",
        start_time="2030-01-01T12:00:00+00:00",
        channel=stage,
        entity_type=1,
    )
    wrong = env.guild.create_scheduled_event(
        "Side Room Live",
        start_time="2030-01-01T12:00:00+00:00",
        channel=other_stage,
        entity_type=1,
    )
    await env.settle()

    cached = env.bot.get_channel(stage.id)
    with pytest.raises(discord.HTTPException) as mismatch:
        await env.bot.http.request(
            discord.http.Route("POST", "/stage-instances"),
            json={"channel_id": stage.id, "topic": "Mismatch", "guild_scheduled_event_id": wrong.id},
        )
    assert (mismatch.value.status, mismatch.value.code) == (400, 50035)
    assert stage.id not in env.backend.stage_instances

    created = await env.bot.http.request(
        discord.http.Route("POST", "/stage-instances"),
        json={"channel_id": stage.id, "topic": "Linked", "guild_scheduled_event_id": matching.id},
    )
    assert created["guild_scheduled_event_id"] == str(matching.id)
    assert (await cached.fetch_instance()).topic == "Linked"


@pytest.mark.parametrize("missing", ["manage_channels", "mute_members", "move_members"])
async def test_stage_moderator_permissions_enforced_individually(env, missing):
    """S52: stage create/edit/delete require all three stage moderator permissions."""
    stage = env.guild.create_stage_channel("Town Hall")
    await env.settle()
    cached = env.bot.get_channel(stage.id)
    mask = ~getattr(discord.Permissions, missing).flag
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask

    with pytest.raises(discord.Forbidden) as exc:
        await cached.create_instance(topic="Blocked")
    assert exc.value.code == 50013

    env.backend.create_stage_instance(stage.id, "Seeded")
    instance = await cached.fetch_instance()
    with pytest.raises(discord.Forbidden) as exc:
        await instance.edit(topic="Blocked Edit")
    assert exc.value.code == 50013
    with pytest.raises(discord.Forbidden) as exc:
        await instance.delete()
    assert exc.value.code == 50013
