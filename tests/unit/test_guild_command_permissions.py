from dataclasses import FrozenInstanceError

import discord
import pytest

import simcord
from simcord.backend import Backend
from simcord.http.router import dispatch


def test_bulk_permissions_are_guild_scoped_sorted_and_detached():
    backend = Backend()
    guild = backend.create_guild("guild")
    other = backend.create_guild("other")
    path = f"/applications/{backend.application_id}/guilds/{guild.id}/commands/permissions"
    other_entries = [{"id": str(other.id), "type": 1, "permission": False}]
    backend.set_command_permissions(other.id, 42, other_entries)
    assert dispatch(backend, "GET", path) == []

    command = backend.register_commands(None, [{"name": "hello"}])[0]
    entries = [{"id": str(guild.id), "type": 1, "permission": True}]
    app_entries = [{"id": str(guild.id - 1), "type": 3, "permission": False}]
    backend.set_command_permissions(guild.id, int(command["id"]), entries)
    backend.set_command_permissions(guild.id, backend.application_id, app_entries)
    result = dispatch(backend, "GET", path)
    common = {"application_id": str(backend.application_id), "guild_id": str(guild.id)}
    assert result == [
        {**common, "id": str(backend.application_id), "permissions": app_entries},
        {**common, "id": command["id"], "permissions": entries},
    ]
    result[1]["permissions"][0]["permission"] = False
    assert dispatch(backend, "GET", path)[1]["permissions"][0]["permission"] is True

    # Clearing removes the stored entry from bulk and single-command reads.
    backend.set_command_permissions(guild.id, backend.application_id, [])
    assert dispatch(backend, "GET", path) == [
        {**common, "id": command["id"], "permissions": entries},
    ]
    assert backend.get_command_permissions(guild.id, backend.application_id) is None


def test_unknown_guild_rejected_before_read_or_write():
    backend = Backend()
    path = f"/applications/{backend.application_id}/guilds/123/commands/permissions"
    with pytest.raises(simcord.BackendError) as read:
        dispatch(backend, "GET", path)
    assert (read.value.status, read.value.code) == (404, 10004)
    with pytest.raises(simcord.BackendError) as write:
        backend.set_command_permissions(123, 456, [])
    assert (write.value.status, write.value.code) == (404, 10004)
    assert backend.get_command_permissions(123, 456) is None
    assert not any(kind == "GATEWAY" for kind, _, _ in backend.transcript)


@pytest.mark.parametrize("global_command", [True, False])
@pytest.mark.parametrize("operation", ["delete", "sync", "rename"])
def test_command_removal_prunes_only_affected_overrides(global_command, operation):
    backend = Backend()
    guild = backend.create_guild("first")
    other = backend.create_guild("second")
    scope = None if global_command else guild.id
    dropped, kept = backend.register_commands(scope, [{"name": "drop"}, {"name": "keep"}])
    command_id = int(dropped["id"])
    kept_id = int(kept["id"])
    entry = [{"id": str(guild.id), "type": 1, "permission": True}]
    for gid in (guild.id, other.id):
        for target_id in (command_id, kept_id, backend.application_id):
            backend.set_command_permissions(gid, target_id, entry)

    if operation == "sync":
        backend.register_commands(scope, [{"name": "keep", "description": "edited"}])
    elif operation == "rename":
        backend.upsert_command(scope, {"name": "renamed"}, command_id=command_id)
    else:
        backend.delete_command(scope, command_id)

    if operation == "rename":
        # PATCH rename keeps the command ID and preserves saved overrides.
        assert backend.get_command_permissions(guild.id, command_id) == entry
        assert backend.get_command_permissions(other.id, command_id) == entry
    else:
        assert backend.get_command_permissions(guild.id, command_id) is None
        assert backend.get_command_permissions(other.id, command_id) == (None if global_command else entry)
    for gid in (guild.id, other.id):
        assert backend.get_command_permissions(gid, kept_id) == entry
        assert backend.get_command_permissions(gid, backend.application_id) == entry


def test_guild_removal_prunes_command_and_application_overrides():
    backend = Backend()
    guild = backend.create_guild("first")
    other = backend.create_guild("second")
    entry = [{"id": str(other.id), "type": 1, "permission": True}]
    for gid in (guild.id, other.id):
        for target_id in (123, backend.application_id):
            backend.set_command_permissions(gid, target_id, entry)
    backend.remove_guild(guild.id)
    for target_id in (123, backend.application_id):
        assert backend.get_command_permissions(guild.id, target_id) is None
        assert backend.get_command_permissions(other.id, target_id) == entry


def test_all_channels_handle_and_permission_event():
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    guild = env.create_guild()
    target = guild.all_channels
    assert isinstance(target, simcord.AllChannelsHandle)
    assert target.guild is guild
    assert target.id == guild.id - 1
    with pytest.raises(FrozenInstanceError):
        target.guild = guild

    events = []
    env.backend.subscribers.append(lambda event, data: events.append((event, data)))
    guild.set_command_permissions(123, {target: False})
    entries = [{"id": str(guild.id - 1), "type": 3, "permission": False}]
    assert env.backend.get_command_permissions(guild.id, 123) == entries
    assert events == [
        (
            "APPLICATION_COMMAND_PERMISSIONS_UPDATE",
            {
                "id": "123",
                "application_id": str(env.backend.application_id),
                "guild_id": str(guild.id),
                "permissions": entries,
            },
        )
    ]


def test_permission_limit_is_atomic():
    env = simcord.Env(discord.Client(intents=discord.Intents.none()))
    guild = env.create_guild()
    permissions = {env.create_user(str(i)): True for i in range(100)}
    guild.set_command_permissions(123, permissions)
    assert len(env.backend.get_command_permissions(guild.id, 123)) == 100
    before = len(env.backend.transcript)
    with pytest.raises(simcord.SetupError, match="100"):
        guild.set_command_permissions(123, {**permissions, guild.all_channels: False})
    assert len(env.backend.get_command_permissions(guild.id, 123)) == 100
    assert len(env.backend.transcript) == before
