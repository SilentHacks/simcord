import discord
import pytest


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
    with pytest.raises(discord.NotFound):
        await commands[0].fetch_permissions(guild)


async def test_fetch_guild_command_permissions(env):
    guild_id = env.guild.id
    app_id = env.bot.application_id
    fetch = env.bot.http.get_guild_application_command_permissions
    assert await fetch(app_id, guild_id) == []

    command = (await env.bot.tree.fetch_commands())[0]
    mods = env.guild.create_role("Mods")
    env.guild.set_command_permissions(command, {mods: True})
    other_guild = env.create_guild()
    other_guild.set_command_permissions(command, {other_guild.create_role("Elsewhere"): False})
    assert await fetch(app_id, guild_id) == [
        {
            "id": str(command.id),
            "application_id": str(app_id),
            "guild_id": str(guild_id),
            "permissions": [{"id": str(mods.id), "type": 1, "permission": True}],
        }
    ]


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


async def test_command_permissions_all_channels_target_and_100_entry_cap(env, channel, alice):
    """#52: AllChannels target (guild_id - 1) works end-to-end and >100 entries are rejected."""
    import simcord

    guild = env.bot.get_guild(env.guild.id)
    commands = await env.bot.tree.fetch_commands()
    tag_cmd = next(c for c in commands if c.name == "tag")
    other_channel = env.guild.create_text_channel("allowed")
    await env.settle()

    # Deny AllChannels via discord.app_commands.AllChannels, allow one specific channel.
    all_ch = discord.app_commands.AllChannels(guild)
    env.guild.set_command_permissions(tag_cmd, {all_ch: False, other_channel: True})
    perms = await tag_cmd.fetch_permissions(guild)
    by_id = {p.id: p for p in perms.permissions}
    assert isinstance(by_id[guild.id - 1].target, discord.app_commands.AllChannels)
    assert by_id[guild.id - 1].type is discord.AppCommandPermissionType.channel
    assert by_id[guild.id - 1].permission is False

    # Channel access honors AllChannels deny and explicit channel allow.
    with pytest.raises(simcord.SetupError, match="channel-denied"):
        await alice.slash(channel, "tag", name="python")
    res = await alice.slash(other_channel, "tag", name="python")
    assert res.response.content == "Tag: python"

    # Negative case: AllChannels for a different guild is rejected without mutating.
    foreign_guild = env.create_guild("Foreign")
    await env.settle()
    before = list(env.backend.command_permissions[(env.guild.id, tag_cmd.id)])
    with pytest.raises(simcord.SetupError, match="guild"):
        env.guild.set_command_permissions(
            tag_cmd, {discord.app_commands.AllChannels(env.bot.get_guild(foreign_guild.id)): False}
        )
    assert env.backend.command_permissions[(env.guild.id, tag_cmd.id)] == before

    # Boundary: exactly 100 entries passes; 101 entries fails with 50035 and leaves prior state intact.
    roles = [env.guild.create_role(f"r{i}") for i in range(101)]
    env.guild.set_command_permissions(tag_cmd, {role: True for role in roles[:100]})
    assert len((await tag_cmd.fetch_permissions(guild)).permissions) == 100
    with pytest.raises(simcord.BackendError) as exc:
        env.guild.set_command_permissions(tag_cmd, {role: True for role in roles})
    assert (exc.value.status, exc.value.code) == (400, 50035)
    assert len(env.backend.command_permissions[(env.guild.id, tag_cmd.id)]) == 100
