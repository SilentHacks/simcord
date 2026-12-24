import discord
import pytest

import simcord
from simcord.http.router import dispatch


async def test_fetch_role(env):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Mods")
    await env.settle()

    fetched = await guild.fetch_role(role.id)
    assert fetched.id == role.id
    assert fetched.name == "Mods"


async def test_role_edit_applies_and_audits(env):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Helper", colour=discord.Colour(0x111111))
    await env.settle()

    await role.edit(
        name="Senior Helper",
        colour=discord.Colour(0x00FF00),
        hoist=True,
        mentionable=True,
        permissions=discord.Permissions(manage_messages=True),
    )
    await env.settle()

    backend_role = env.backend.get_role(env.guild.id, role.id)
    assert backend_role.name == "Senior Helper"
    assert backend_role.color == 0x00FF00
    assert backend_role.hoist is True
    assert backend_role.mentionable is True
    assert backend_role.permissions == discord.Permissions(manage_messages=True).value
    # The edit was journalled to the audit log (ROLE_UPDATE = 31).
    assert 31 in {e.action_type for e in env.guild.audit_log()}


async def test_edit_role_positions(env):
    guild = env.bot.get_guild(env.guild.id)
    low = await guild.create_role(name="Low")
    high = await guild.create_role(name="High")
    await env.settle()

    # Both roles sit below the bot's managed role; swapping them is a legal move
    # (neither crosses the bot's top role, which Discord would forbid).
    low_pos = guild.get_role(low.id).position
    high_pos = guild.get_role(high.id).position
    await guild.edit_role_positions({low: high_pos, high: low_pos})
    await env.settle()

    assert env.backend.get_role(guild.id, low.id).position == high_pos
    assert env.backend.get_role(guild.id, high.id).position == low_pos
    # The cache saw the GUILD_ROLE_UPDATE events.
    assert guild.get_role(low.id).position == high_pos


async def test_create_role_announces_position_shifts(env):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_role(name="admin")
    await guild.create_role(name="mod")
    await env.settle()

    # Each create inserts at position 1 and bumps every existing role up; the
    # backend announces each shift with GUILD_ROLE_UPDATE (after the create, as
    # real Discord does), so every cached position matches the backend's.
    backend_guild = env.backend.get_guild(env.guild.id)
    for backend_role in backend_guild.roles.values():
        cached = guild.get_role(backend_role.id)
        assert cached is not None
        assert cached.position == backend_role.position
    assert backend_guild.roles[guild.id].position == 0

    # Each create lands first, then the shift updates it caused.
    role_events = [
        (name, payload["role"]["name"])
        for _, name, payload in env.backend.transcript
        if name in ("GUILD_ROLE_CREATE", "GUILD_ROLE_UPDATE")
    ]
    assert role_events[:2] == [("GUILD_ROLE_CREATE", "admin"), ("GUILD_ROLE_UPDATE", "TestBot")]
    assert role_events[2] == ("GUILD_ROLE_CREATE", "mod")
    assert all(name == "GUILD_ROLE_UPDATE" for name, _ in role_events[3:])

    # The bot's managed role rides on top of the hierarchy, so hierarchy checks
    # like "bot must outrank target" see a true ordering.
    assert guild.me.top_role.position == max(r.position for r in backend_guild.roles.values())


async def test_delete_role_leaves_position_gap(env):
    guild = env.bot.get_guild(env.guild.id)
    low = await guild.create_role(name="low")
    mid = await guild.create_role(name="mid")
    await env.settle()

    await mid.delete()
    await env.settle()

    # Discord does not renumber positions on delete: the hole at 1 stays a hole.
    assert env.backend.get_role(guild.id, low.id).position == 2
    assert guild.get_role(low.id).position == 2


async def test_role_colour_reaches_the_cache(env):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Tinted", colour=discord.Colour(0x112233))
    await env.settle()

    # discord.py reads the role "colors" object (primary/secondary/tertiary);
    # the deprecated flat "color" field alone leaves every cached colour at 0.
    assert role.colour == discord.Colour(0x112233)
    cached = guild.get_role(role.id)
    assert cached.colour == discord.Colour(0x112233)
    assert cached.secondary_colour is None


async def test_guild_roles_list_sorted_by_id(env):
    odd = env.create_guild("Odd", id=8_000_000_000_000_000_000)
    await env.settle()
    guild = env.bot.get_guild(odd.id)
    await guild.create_role(name="one")
    await guild.create_role(name="two")
    await env.settle()

    # Real Discord returns a guild's roles sorted by id ascending — with an
    # explicit guild id the @everyone role's snowflake is the largest, so
    # insertion order alone would wrongly put it first.
    fetched = await guild.fetch_roles()
    ids = [r.id for r in fetched]
    assert ids == sorted(ids)
    assert ids[-1] == odd.id


async def test_reorder_cannot_lift_role_above_bot(env):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Climber")
    await env.settle()

    # The bot's managed role stays on top; lifting another role to/above it is
    # rejected, exactly as real Discord rejects elevating a role past your own.
    try:
        await guild.edit_role_positions({role: 99})
    except discord.Forbidden as exc:
        assert exc.code == 50013
    else:
        raise AssertionError("expected Forbidden when lifting a role above the bot")


async def test_move_channel_position(env):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_text_channel("first")  # a sibling so the move actually reorders
    second = await guild.create_text_channel("second")
    await env.settle()

    # Channel.move routes through the bulk-update endpoint.
    await guild.get_channel(second.id).move(beginning=True)
    await env.settle()

    assert env.backend.get_channel(second.id).position == 0


async def test_create_channel_honours_explicit_position(env):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_text_channel("first")
    pinned = await guild.create_text_channel("pinned", position=0)
    await env.settle()

    # An explicit position is wired through rather than overwritten with the
    # append-to-end default (it is a modelled field, so it must not be dropped).
    assert env.backend.get_channel(pinned.id).position == 0


async def test_move_channel_into_category(env):
    guild = env.bot.get_guild(env.guild.id)
    category = await guild.create_category("Cat")
    channel = await guild.create_text_channel("topic")
    await env.settle()

    await guild.get_channel(channel.id).move(beginning=True, category=category)
    await env.settle()

    assert env.backend.get_channel(channel.id).parent_id == category.id


async def test_reorder_requires_manage_roles(env):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Plain")
    await env.settle()

    mask = ~discord.Permissions(manage_roles=True).value
    for backend_role in env.backend.get_guild(env.guild.id).roles.values():
        backend_role.permissions &= mask

    try:
        await guild.edit_role_positions({role: 3})
    except discord.Forbidden as exc:
        assert exc.code == 50013
    else:
        raise AssertionError("expected Forbidden when lacking manage_roles")


async def test_delete_role_cleans_overwrites_emojis_automod_and_command_permissions(env, alice):
    """Deleting a role strips its ID from members, overwrites, emojis, AutoMod, and command perms."""
    from discord.http import Route

    doomed = env.guild.create_role("Doomed")
    kept = env.guild.create_role("Kept")
    env.backend.add_member_role(env.guild.id, alice.id, doomed.id)
    env.backend.add_member_role(env.guild.id, alice.id, kept.id)
    ch = env.guild.create_text_channel(
        "room",
        overwrites={
            doomed: discord.PermissionOverwrite(send_messages=False),
            kept: discord.PermissionOverwrite(send_messages=True),
        },
    )
    emoji = env.backend.create_emoji(env.guild.id, "seal", env.bot.user.id, role_ids=[doomed.id, kept.id])
    rule = await env.bot.http.request(
        Route("POST", "/guilds/{guild_id}/auto-moderation/rules", guild_id=env.guild.id),
        json={
            "name": "Filter",
            "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"keyword_filter": ["bad"]},
            "actions": [{"type": 1}],
            "exempt_roles": [str(doomed.id), str(kept.id)],
        },
    )
    cmd = env.backend.register_commands(env.guild.id, [{"name": "check", "description": "Check"}])[0]
    cmd_only = env.backend.register_commands(env.guild.id, [{"name": "solo", "description": "Solo"}])[0]
    env.guild.set_command_permissions(int(cmd["id"]), {doomed: False, kept: True})
    env.guild.set_command_permissions(int(cmd_only["id"]), {doomed: True})
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    await guild.get_role(doomed.id).delete()
    await env.settle()

    assert env.backend.get_member(env.guild.id, alice.id).role_ids == [kept.id]
    fetched_ch = await env.bot.fetch_channel(ch.id)
    assert [t.id for t in fetched_ch.overwrites] == [kept.id]
    assert [r.id for r in (await guild.fetch_emoji(emoji.id)).roles] == [kept.id]
    fetched_rule = await env.bot.http.request(
        Route(
            "GET",
            "/guilds/{guild_id}/auto-moderation/rules/{rule_id}",
            guild_id=env.guild.id,
            rule_id=int(rule["id"]),
        )
    )
    assert fetched_rule["exempt_roles"] == [str(kept.id)]
    perms = await env.bot.http.get_guild_application_command_permissions(env.bot.application_id, env.guild.id)
    assert perms == [
        {
            "id": cmd["id"],
            "application_id": str(env.bot.application_id),
            "guild_id": str(env.guild.id),
            "permissions": [{"id": str(kept.id), "type": 1, "permission": True}],
        }
    ]


async def test_delete_role_events_leave_the_cache_consistent_at_each_step(env, alice):
    """Recorded order: member updates, channel updates, then the role itself."""
    doomed = env.guild.create_role("Doomed")
    env.backend.add_member_role(env.guild.id, alice.id, doomed.id)
    channel = env.guild.create_text_channel(
        "room", overwrites={doomed: discord.PermissionOverwrite(send_messages=False)}
    )
    command = env.backend.register_commands(env.guild.id, [{"name": "solo", "description": "Solo"}])[0]
    env.guild.set_command_permissions(int(command["id"]), {doomed: True})
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    seen = []

    def snapshot(event, _payload):
        cached = guild.get_channel(channel.id)
        seen.append(
            (
                event,
                doomed.id in guild.get_member(alice.id)._roles,
                any(target.id == doomed.id for target in cached.overwrites),
                guild.get_role(doomed.id) is not None,
            )
        )

    listeners = []

    @env.bot.listen()
    async def on_member_update(before, after):
        listeners.append(("member", after.id, [r.id for r in after.roles]))

    @env.bot.listen()
    async def on_guild_channel_update(before, after):
        listeners.append(("channel", after.id, before.overwrites == after.overwrites))

    @env.bot.listen()
    async def on_guild_role_delete(role):
        listeners.append(("role", role.id, role.name))

    # Subscribed after the gateway, so each snapshot follows discord.py's own parser.
    env.backend.subscribers.append(snapshot)
    await guild.get_role(doomed.id).delete()
    env.backend.subscribers.remove(snapshot)
    await env.settle()

    # Pruning the command's overrides sends nothing: no recording shows an event (policy).
    assert [row for row in seen if row[0] != "GUILD_AUDIT_LOG_ENTRY_CREATE"] == [
        ("GUILD_MEMBER_UPDATE", False, True, True),
        ("CHANNEL_UPDATE", False, False, True),
        ("GUILD_ROLE_DELETE", False, False, False),
    ]
    assert listeners == [
        ("member", alice.id, [env.guild.id]),
        ("channel", channel.id, False),
        ("role", doomed.id, "Doomed"),
    ]


def channel_updates(bot):
    """The (before, after) names of every channel update the bot hears from now on."""
    seen = []

    async def on_guild_channel_update(before, after):
        seen.append((before.name, after.name))

    bot.add_listener(on_guild_channel_update)
    return seen


async def test_delete_role_that_revealed_a_channel_hides_it_again(env):
    keys = env.guild.create_role("Keys")
    env.backend.add_member_role(env.guild.id, env.bot.user.id, keys.id)
    channel = env.guild.create_text_channel(
        "vault",
        overwrites={
            env.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            keys: discord.PermissionOverwrite(view_channel=True),
        },
    )
    env.backend.get_channel(channel.id).topic = "plans"
    await env.settle()
    assert env.bot.get_channel(channel.id).name == "vault"
    updates = channel_updates(env.bot)

    await env.bot.get_guild(env.guild.id).get_role(keys.id).delete()
    await env.settle()

    assert updates == [("vault", "___hidden___")]

    cached = env.bot.get_channel(channel.id)
    assert (cached.name, cached.topic) == ("___hidden___", None)
    with pytest.raises(discord.Forbidden) as exc:
        await env.bot.fetch_channel(channel.id)
    assert exc.value.code == 50001


async def test_delete_role_that_blocked_a_channel_reveals_it(env):
    blocked = env.guild.create_role("Blocked")
    env.backend.add_member_role(env.guild.id, env.bot.user.id, blocked.id)
    channel = env.guild.create_text_channel(
        "lounge", overwrites={blocked: discord.PermissionOverwrite(view_channel=False)}
    )
    await env.settle()
    assert env.bot.get_channel(channel.id).name == "___hidden___"
    updates = channel_updates(env.bot)

    await env.bot.get_guild(env.guild.id).get_role(blocked.id).delete()
    await env.settle()

    assert updates == [("___hidden___", "lounge")]

    cached = env.bot.get_channel(channel.id)
    assert cached.name == "lounge"
    assert cached.overwrites == {}


async def test_bots_own_role_names_the_bot(env):
    guild = env.bot.get_guild(env.guild.id)
    assert guild.self_role in guild.me.roles
    assert [r for r in guild.roles if r.is_bot_managed()] == [guild.self_role]
    assert guild.self_role.tags.bot_id == env.bot.user.id
    assert (await guild.create_role(name="plain")).tags is None


async def test_role_without_permissions_starts_with_those_of_everyone(env):
    guild = env.bot.get_guild(env.guild.id)
    path = f"/guilds/{guild.id}/roles"
    default = dispatch(env.backend, "POST", path, json={"name": "default"})
    assert int(default["permissions"]) == guild.default_role.permissions.value != 0
    explicit = dispatch(env.backend, "POST", path, json={"name": "none", "permissions": "0"})
    assert explicit["permissions"] == "0"


async def test_malformed_move_changes_nothing(env, channel):
    entries = len(env.guild.audit_log())
    role = env.guild.create_role("role")
    for path, item in (
        (f"/guilds/{env.guild.id}/channels", channel),
        (f"/guilds/{env.guild.id}/roles", role),
    ):
        target = env.backend.channels.get(item.id) or env.backend.get_role(env.guild.id, item.id)
        old, seen = target.position, len(env.backend.transcript)
        body = [{"id": str(item.id), "position": old + 1}, {"position": 2}]
        with pytest.raises(simcord.BackendError) as caught:
            dispatch(env.backend, "PATCH", path, json=body)
        assert caught.value.code == 50035
        assert target.position == old
        assert not [entry for entry in env.backend.transcript[seen:] if entry[0] == "GATEWAY"]
    assert len(env.guild.audit_log()) == entries
