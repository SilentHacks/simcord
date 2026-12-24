"""Command REST storage and shared sync validation fidelity."""

import discord
import pytest
from discord import app_commands

from simcord.backend.errors import BackendError
from simcord.http.router import UnsupportedField, dispatch


async def test_guild_command_lifecycle_preserves_identity(env):
    scope = f"/applications/{env.backend.application_id}/guilds/{env.guild.id}/commands"
    payload = {"name": "fidelity-command", "description": "original"}
    created = dispatch(env.backend, "POST", scope, json=payload)
    command_id = created["id"]
    assert created["application_id"] == str(env.backend.application_id)
    assert created["guild_id"] == str(env.guild.id)
    assert created == {
        **payload,
        "id": command_id,
        "version": created["version"],
        "application_id": str(env.backend.application_id),
        "guild_id": str(env.guild.id),
        "type": 1,
        "default_member_permissions": None,
        "nsfw": False,
        "name_localizations": None,
        "description_localizations": None,
    }
    assert created["version"] != command_id
    assert dispatch(env.backend, "POST", scope, json=payload)["version"] == created["version"]
    assert dispatch(env.backend, "GET", f"{scope}/{command_id}") == created
    edited = dispatch(env.backend, "PATCH", f"{scope}/{command_id}", json={"description": "edited"})
    assert edited["id"] == command_id and edited["description"] == "edited"
    assert edited["version"] != created["version"]
    upserted = dispatch(env.backend, "POST", scope, json=payload)
    assert upserted["id"] == command_id
    fetched = await env.bot.tree.fetch_command(int(command_id), guild=discord.Object(env.guild.id))
    assert fetched.name == "fidelity-command"
    await fetched.delete()
    assert not any(command["id"] == command_id for command in dispatch(env.backend, "GET", scope))
    with pytest.raises(discord.NotFound) as caught:
        await env.bot.tree.fetch_command(int(command_id), guild=discord.Object(env.guild.id))
    assert caught.value.code == 10063


async def test_bulk_command_validation_is_atomic_after_sdk_sync(env):
    guild = discord.Object(env.guild.id)

    async def callback(interaction: discord.Interaction):
        pass

    command = app_commands.Command(name="valid-first", description="valid", callback=callback)
    env.bot.tree.add_command(command, guild=guild)
    await env.bot.tree.sync(guild=guild)
    before = dict(env.backend.commands[env.guild.id])
    scope = f"/applications/{env.backend.application_id}/guilds/{env.guild.id}/commands"
    options = [{"type": 3, "name": f"option-{index}", "description": "option"} for index in range(26)]
    invalid = {"name": "invalid-second", "description": "invalid", "type": 1, "options": options}
    with pytest.raises(BackendError) as caught:
        dispatch(
            env.backend,
            "PUT",
            scope,
            json=[
                {"name": "valid-first", "description": "valid", "type": 1},
                invalid,
            ],
        )
    assert caught.value.code == 50035
    assert caught.value.errors["1"]["options"]["_errors"][0]["code"] == "BASE_TYPE_MAX_LENGTH"
    assert env.backend.commands[env.guild.id] == before


@pytest.mark.parametrize("invalid", ["count", "order"])
async def test_command_option_validation_matches_live_error_tree(env, invalid):
    scope = f"/applications/{env.backend.application_id}/guilds/{env.guild.id}/commands"
    options = [{"type": 3, "name": f"opt{i}", "description": "option"} for i in range(25)]
    valid = dispatch(
        env.backend,
        "POST",
        scope,
        json={"name": "option-boundary", "description": "command", "options": options},
    )
    assert len(valid["options"]) == 25
    assert valid["options"][0] == {
        **options[0],
        "name_localizations": None,
        "description_localizations": None,
    }
    if invalid == "count":
        options.append({"type": 3, "name": "over", "description": "option"})
        expected = {
            "_errors": [{"code": "BASE_TYPE_MAX_LENGTH", "message": "Must be 25 or fewer in length."}]
        }
    else:
        options = [{**options[0], "required": False}, {**options[1], "required": True}]
        expected = {
            "1": {
                "_errors": [
                    {
                        "code": "APPLICATION_COMMAND_OPTIONS_REQUIRED_INVALID",
                        "message": "Required options must be placed before non-required options",
                    }
                ]
            }
        }
    with pytest.raises(BackendError) as caught:
        dispatch(
            env.backend,
            "POST",
            scope,
            json={"name": "option-boundary", "description": "command", "options": options},
        )
    assert caught.value.status == 400 and caught.value.code == 50035
    assert caught.value.errors == {"options": expected}
    assert dispatch(env.backend, "GET", f"{scope}/{valid['id']}") == valid
    ordered = [{**options[1], "required": True}, {**options[0], "required": False}]
    stored = dispatch(env.backend, "PATCH", f"{scope}/{valid['id']}", json={"options": ordered})
    assert stored["options"][0]["required"] is True
    assert "required" not in stored["options"][1]


@pytest.mark.parametrize("payload", [{}, [{"name": "would-replace", "description": "valid"}, None]])
async def test_malformed_bulk_commands_cannot_erase_or_partially_replace_registration(env, payload):
    guild_id = env.guild.id
    scope = f"/applications/{env.backend.application_id}/guilds/{guild_id}/commands"
    previous = dispatch(
        env.backend, "POST", scope, json={"name": "preserved", "description": "existing command"}
    )
    route = discord.http.Route(
        "PUT",
        "/applications/{application_id}/guilds/{guild_id}/commands",
        application_id=env.backend.application_id,
        guild_id=guild_id,
    )
    with pytest.raises(discord.HTTPException) as caught:
        await env.bot.http.request(route, json=payload)
    assert caught.value.status == 400 and caught.value.code == 50035
    assert dispatch(env.backend, "GET", scope) == [previous]


@pytest.mark.parametrize("guild_scope", [False, True])
async def test_nsfw_registration_refused_atomically_with_false_sync_compatible(env, guild_scope):
    guild_id = env.guild.id if guild_scope else None
    scope = f"/applications/{env.backend.application_id}"
    scope += f"/guilds/{guild_id}/commands" if guild_scope else "/commands"
    existing = env.backend.register_commands(
        guild_id, [{"name": "preserved", "description": "ordinary", "nsfw": False}]
    )[0]
    before = dict(env.backend.commands[guild_id])
    reserved_ids = set(env.backend._reserved_ids)
    forbidden = {"name": "forbidden", "description": "unsupported", "nsfw": True}
    requests = [("PUT", scope, [{"name": "would-replace"}, forbidden])]
    if guild_scope:
        requests += [
            ("POST", scope, forbidden),
            ("PATCH", f"{scope}/{existing['id']}", {"nsfw": True}),
        ]
    for method, path, payload in requests:
        with pytest.raises(UnsupportedField) as caught:
            dispatch(env.backend, method, path, json=payload)
        assert caught.value.fields == ["nsfw"]
        assert env.backend.commands[guild_id] == before
        assert env.backend._reserved_ids == reserved_ids
    with pytest.raises(NotImplementedError, match="NSFW command"):
        env.backend.register_commands(guild_id, [{"name": "would-replace"}, forbidden])
    with pytest.raises(NotImplementedError, match="NSFW command"):
        env.backend.upsert_command(guild_id, {"nsfw": True}, command_id=int(existing["id"]))
    assert env.backend.commands[guild_id] == before
    assert env.backend._reserved_ids == reserved_ids


def _slash(name="order", **fields):
    return {"name": name, "description": "Order", "type": 1, **fields}


def _option(**fields):
    return {"type": 3, "name": "kind", "description": "Kind", **fields}


def _choices(count, name="kind", value="v"):
    return [{"name": name, "value": f"{value}{index}"} for index in range(count)]


@pytest.mark.parametrize(
    ("valid", "invalid", "path"),
    [
        (_slash("a" * 32), _slash("a" * 33), ["name"]),
        (_slash(description="a" * 100), _slash(description="a" * 101), ["description"]),
        (_slash(name_localizations={"fr": "a"}), _slash(name_localizations={"fr": ""}), ["name"]),
        (
            _slash(options=[_option(choices=_choices(25))]),
            _slash(options=[_option(choices=_choices(26))]),
            ["options", "0", "choices"],
        ),
        (
            _slash(options=[_option(choices=_choices(1, name="a" * 100))]),
            _slash(options=[_option(choices=_choices(1, name="a" * 101))]),
            ["options", "0", "name"],
        ),
        (
            _slash(options=[_option(choices=_choices(1, value="a" * 99))]),
            _slash(options=[_option(choices=_choices(1, value="a" * 100))]),
            ["options", "0", "value"],
        ),
        (
            _slash(options=[{"type": 1, "name": "sub", "description": "Sub", "options": [_option()]}]),
            _slash(options=[{"type": 1, "name": "sub", "description": "Sub", "options": [_option(name="")]}]),
            ["options", "0", "options", "0", "name"],
        ),
    ],
)
async def test_command_field_limits(env, valid, invalid, path):
    scope = f"/applications/{env.backend.application_id}/commands"
    stored = dispatch(env.backend, "PUT", scope, json=[valid])
    with pytest.raises(BackendError) as caught:
        dispatch(env.backend, "PUT", scope, json=[invalid])
    assert caught.value.code == 50035
    detail = caught.value.errors["0"]
    for key in path:
        detail = detail[key]
    assert detail["_errors"]
    assert dispatch(env.backend, "GET", scope) == stored


async def test_a_command_holds_at_most_8000_characters(env):
    # application-commands.mdx, Slash Commands: names, descriptions and choice values,
    # counting only the longest translation of each.
    scope = f"/applications/{env.backend.application_id}/commands"
    command = _slash(
        options=[_option(name=f"o{i:02}", choices=_choices(3, "n" * 97, "v")) for i in range(25)]
    )
    used = len("orderOrder") + 25 * (len("o00Kind") + 3 * (97 + 2))
    command["options"][0]["choices"] += [{"name": "n" * 100, "value": "v" * 90}] * 2
    padding = 8000 - used - 2 * 190
    assert 0 < padding < 100
    command["description"] += "d" * padding
    command["description_localizations"] = {"fr": "d" * 10}
    dispatch(env.backend, "PUT", scope, json=[command])
    longer = command | {"description_localizations": {"fr": command["description"] + "d"}}
    with pytest.raises(BackendError) as caught:
        dispatch(env.backend, "PUT", scope, json=[longer])
    assert caught.value.code == 50035
    command["options"][0]["choices"][-1] = {"name": "n" * 100, "value": "v" * 91}
    with pytest.raises(BackendError) as caught:
        dispatch(env.backend, "PUT", scope, json=[command])
    assert caught.value.code == 50035


@pytest.mark.parametrize(("command_type", "limit"), [(1, 100), (2, 15), (3, 15)])
async def test_each_scope_has_its_own_command_limit(env, command_type, limit):
    # application-commands.mdx, Registering a Command: 100 slash, 15 user and 15 message commands.
    app = f"/applications/{env.backend.application_id}"
    rows = [{"name": f"c{i}", "type": command_type} for i in range(limit + 1)]
    for scope in (f"{app}/commands", f"{app}/guilds/{env.guild.id}/commands"):
        stored = dispatch(env.backend, "PUT", scope, json=[*rows[:limit], _slash("spare", type=4)])
        with pytest.raises(BackendError) as caught:
            dispatch(env.backend, "PUT", scope, json=rows)
        assert caught.value.code == 30032
        assert dispatch(env.backend, "GET", scope) == stored
    with pytest.raises(BackendError) as caught:
        dispatch(env.backend, "POST", scope, json=rows[-1])
    assert caught.value.code == 30032
    # Posting an existing name replaces it, and the other types have room of their own.
    dispatch(env.backend, "POST", scope, json=rows[0])
    dispatch(env.backend, "POST", scope, json={"name": "other", "type": command_type % 3 + 1})
