import discord
import pytest
from discord import app_commands
from discord.ext import commands

import simcord


async def test_fetch_command_permissions(env):
    guild = env.bot.get_guild(env.guild.id)
    commands = await env.bot.tree.fetch_commands()
    command = commands[0]

    mods = env.guild.create_role("Mods")
    env.guild.set_command_permissions(command, {mods: True})

    perms = await command.fetch_permissions(guild)
    assert [(p.id, p.permission) for p in perms.permissions] == [(mods.id, True)]


async def test_fetch_command_permissions_not_found_when_default(env):
    guild = env.bot.get_guild(env.guild.id)
    commands = await env.bot.tree.fetch_commands()

    # Unchanged from the guild default: Discord 404s, surfaced as NotFound.
    with pytest.raises(discord.NotFound) as exc:
        await commands[0].fetch_permissions(guild)
    assert exc.value.code == 10066


async def test_fetch_guild_command_permissions_errors_and_sibling_route(env):
    guild_id = env.guild.id
    app_id = env.bot.application_id
    fetch = env.bot.http.get_guild_application_command_permissions

    with pytest.raises(discord.NotFound) as bad_app:
        await fetch(app_id + 1, guild_id)
    assert bad_app.value.code == 10002

    with pytest.raises(discord.NotFound) as bad_guild:
        await fetch(app_id, guild_id + 999999)
    assert bad_guild.value.code == 10004

    # The numeric sibling route /commands/{command_id} still routes normally.
    guild_cmd = env.backend.register_commands(guild_id, [{"name": "local", "description": "Local"}])[0]
    fetched = await env.bot.http.get_guild_command(app_id, guild_id, int(guild_cmd["id"]))
    assert fetched["name"] == "local"


async def test_command_permissions_cleared_on_delete_bulk_drop_and_rename(env):
    """#52: deleting, dropping, or renaming a command purges its stored permissions."""
    guild_id = env.guild.id
    app_id = env.bot.application_id
    role = env.guild.create_role("Mods")

    # 1. Global bulk sync drop clears permissions across all guilds.
    other = env.create_guild("Other")
    other_role = other.create_role("OtherMods")
    commands = await env.bot.tree.fetch_commands()
    target = commands[0]
    env.guild.set_command_permissions(target, {role: True})
    other.set_command_permissions(target, {other_role: False})
    env.bot.tree.clear_commands(guild=None)
    await env.bot.tree.sync()

    assert await env.bot.http.get_guild_application_command_permissions(app_id, guild_id) == []
    assert await env.bot.http.get_guild_application_command_permissions(app_id, other.id) == []
    with pytest.raises(discord.NotFound):
        await env.bot.http.get_application_command_permissions(app_id, guild_id, target.id)

    # 2. Guild command rename via bulk sync drops old command's permissions.
    original = env.backend.register_commands(guild_id, [{"name": "oldcmd", "description": "Old"}])[0]
    old_id = int(original["id"])
    env.guild.set_command_permissions(old_id, {role: True})
    renamed = env.backend.register_commands(guild_id, [{"name": "newcmd", "description": "New"}])[0]
    assert int(renamed["id"]) != old_id
    assert (guild_id, old_id) not in env.backend.command_permissions
    assert await env.bot.http.get_guild_application_command_permissions(app_id, guild_id) == []

    # 3. Direct DELETE of a guild command removes its permissions.
    new_id = int(renamed["id"])
    env.guild.set_command_permissions(new_id, {role: True})
    await env.bot.http.delete_guild_command(app_id, guild_id, new_id)
    assert (guild_id, new_id) not in env.backend.command_permissions
    with pytest.raises(discord.NotFound):
        await env.bot.http.get_application_command_permissions(app_id, guild_id, new_id)


async def test_bulk_permissions_and_sync_pruning(env, alice):
    bot = env.bot
    guild = env.guild

    async def fetch():
        return await bot.http.get_guild_application_command_permissions(bot.application_id, guild.id)

    assert await fetch() == []
    synced = {command.name: command for command in await bot.tree.fetch_commands()}
    kept = synced["tag"]
    removed = synced["guild_greeting"]
    guild.set_command_permissions(removed, {alice: False})
    guild.set_command_permissions(kept, {alice.user: True})
    guild.set_command_permissions(bot.application_id, {guild.all_channels: False})

    bot.tree.remove_command(removed.name)
    await bot.tree.sync()
    common = {"application_id": str(bot.application_id), "guild_id": str(guild.id)}
    assert await fetch() == [
        {
            **common,
            "id": str(bot.application_id),
            "permissions": [{"id": str(guild.id - 1), "type": 3, "permission": False}],
        },
        {
            **common,
            "id": str(kept.id),
            "permissions": [{"id": str(alice.id), "type": 2, "permission": True}],
        },
    ]

    guild.set_command_permissions(kept, {})
    assert await fetch() == [
        {
            **common,
            "id": str(bot.application_id),
            "permissions": [{"id": str(guild.id - 1), "type": 3, "permission": False}],
        },
    ]
    with pytest.raises(discord.NotFound) as exc:
        await kept.fetch_permissions(bot.get_guild(guild.id))
    assert exc.value.code == 10066


async def test_guild_command_rename_preserves_and_delete_clears_permissions(env):
    bot = env.bot
    guild = env.guild
    cached = bot.get_guild(guild.id)
    bot.tree.copy_global_to(guild=cached)
    command = (await bot.tree.sync(guild=cached))[0]
    with pytest.raises(simcord.SetupError, match="guild"):
        env.create_guild().set_command_permissions(command, {})
    guild.set_command_permissions(command, {guild.default_role: False})
    renamed = await command.edit(name="renamed")
    assert renamed.id == command.id
    rows = await bot.http.get_guild_application_command_permissions(bot.application_id, guild.id)
    assert [(r["id"], r["permissions"]) for r in rows] == [
        (str(command.id), [{"id": str(guild.id), "type": 1, "permission": False}])
    ]
    await renamed.delete()
    assert await bot.http.get_guild_application_command_permissions(bot.application_id, guild.id) == []
    with pytest.raises(discord.NotFound) as exc:
        await renamed.fetch_permissions(cached)
    assert exc.value.code == 10066


@pytest.mark.parametrize("native", [False, True])
async def test_all_channels_denial_with_channel_exception(env, channel, alice, native):
    guild = env.guild
    cached = env.bot.get_guild(guild.id)
    command = next(c for c in await env.bot.tree.fetch_commands() if c.name == "guild_greeting")
    target = app_commands.AllChannels(cached) if native else guild.all_channels
    guild.set_command_permissions(command, {target: False})

    (permission,) = (await command.fetch_permissions(cached)).permissions
    assert isinstance(permission.target, app_commands.AllChannels)
    assert permission.target.guild is cached
    assert permission.id == guild.id - 1
    assert permission.permission is False
    assert command.name not in alice.available_commands(channel)
    with pytest.raises(simcord.SetupError, match="reason: channel-denied"):
        await alice.slash(channel, command.name)

    guild.set_command_permissions(command, {target: False, channel: True})
    assert command.name in alice.available_commands(channel)
    assert command.name not in alice.available_commands(guild.create_text_channel("elsewhere"))
    assert (await alice.slash(channel, command.name)).response.content == "Hello from the guild"


async def test_all_channels_rejects_other_guilds(env):
    guild = env.guild
    other = env.create_guild()
    for target in (other.all_channels, app_commands.AllChannels(env.bot.get_guild(other.id))):
        with pytest.raises(simcord.SetupError, match="guild"):
            guild.set_command_permissions(env.bot.application_id, {target: True})


async def test_all_channels_rejects_same_guild_id_in_other_env():
    async with simcord.run(discord.Client(intents=discord.Intents.default())) as foreign:
        other = foreign.create_guild()
        native = app_commands.AllChannels(foreign.bot.get_guild(other.id))
    async with simcord.run(discord.Client(intents=discord.Intents.default())) as env:
        guild = env.create_guild(id=other.id)
        for target in (other.all_channels, native):
            with pytest.raises(simcord.SetupError, match="environment"):
                guild.set_command_permissions(env.bot.application_id, {target: True})


async def test_raw_permission_update_resolves_cached_targets(env, channel, alice):
    guild = env.guild
    cached = env.bot.get_guild(guild.id)
    role = guild.create_role("Mods")
    command = (await env.bot.tree.fetch_commands())[0]
    received = []

    @env.bot.event
    async def on_raw_app_command_permissions_update(payload):
        received.append(payload)

    guild.set_command_permissions(
        command, {guild.all_channels: False, role: True, alice: False, channel: True}
    )
    guild.set_command_permissions(command, {})
    await env.settle()
    payload, cleared = received
    assert cleared.target_id == command.id
    assert cleared.permissions == []
    assert isinstance(payload, discord.RawAppCommandPermissionsUpdateEvent)
    assert payload.target_id == command.id
    assert payload.application_id == env.bot.application_id
    assert payload.guild is cached
    all_channels, mods, member, text = payload.permissions
    assert isinstance(all_channels.target, app_commands.AllChannels)
    assert all_channels.target.guild is cached
    assert isinstance(mods.target, discord.Role) and mods.target.id == role.id
    assert isinstance(member.target, discord.Member) and member.target.id == alice.id
    assert isinstance(text.target, discord.abc.GuildChannel) and text.target.id == channel.id
    assert [p.permission for p in payload.permissions] == [False, True, False, True]


async def test_raw_application_permission_update_without_intents_only_reaches_owning_shard():
    bot = commands.AutoShardedBot(
        command_prefix="!", intents=discord.Intents.none(), shard_count=3, shard_ids=[1]
    )
    received = []

    @bot.event
    async def on_raw_app_command_permissions_update(payload):
        received.append(payload)

    async with simcord.run(bot) as env:
        owned = env.create_guild(shard_id=1)
        unowned = env.create_guild(shard_id=2)
        for guild in (owned, unowned):
            guild.set_command_permissions(bot.application_id, {guild.all_channels: False})
        await env.settle()
        (payload,) = received
        assert isinstance(payload, discord.RawAppCommandPermissionsUpdateEvent)
        assert payload.guild.id == owned.id
        assert payload.target_id == payload.application_id == bot.application_id
        assert isinstance(payload.permissions[0].target, app_commands.AllChannels)
