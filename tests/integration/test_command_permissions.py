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
