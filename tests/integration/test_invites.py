import discord
import pytest


async def test_create_and_fetch_invite(env, channel):
    ch = env.bot.get_channel(channel.id)
    invite = await ch.create_invite(max_uses=5)
    await env.settle()

    assert invite.code
    assert "INVITE_CREATE" in env.transcript()
    fetched = await env.bot.fetch_invite(invite.code)
    assert fetched.code == invite.code

    listed = await ch.invites()
    assert [i.code for i in listed] == [invite.code]


async def test_delete_invite(env, channel):
    ch = env.bot.get_channel(channel.id)
    invite = await ch.create_invite()
    await invite.delete()
    await env.settle()

    assert "INVITE_DELETE" in env.transcript()
    with pytest.raises(discord.NotFound):
        await env.bot.fetch_invite(invite.code)


async def test_guild_invites_listing(env, channel):
    ch = env.bot.get_channel(channel.id)
    await ch.create_invite()
    await env.settle()

    guild = env.bot.get_guild(env.guild.id)
    listed = await guild.invites()
    assert len(listed) == 1


async def test_create_invite_requires_permission(env, channel):
    ch = env.bot.get_channel(channel.id)
    mask = ~discord.Permissions(create_instant_invite=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask
    with pytest.raises(discord.Forbidden):
        await ch.create_invite()


def _set_bot_perms(env, **bits: bool) -> None:
    guild = env.backend.get_guild(env.guild.id)
    for role in guild.roles.values():
        role.permissions = 0
    role_ids = guild.members[env.bot.user.id].role_ids
    guild.roles[role_ids[0]].permissions = discord.Permissions(**bits).value


async def test_invite_list_and_delete_alternative_permissions(env, channel):
    """S47: guild invites accept manage_guild OR view_audit_log; delete accepts manage_channels OR manage_guild."""
    ch = env.bot.get_channel(channel.id)
    guild = env.bot.get_guild(env.guild.id)
    inv1 = await ch.create_invite(max_uses=5)
    inv2 = await ch.create_invite(max_uses=5)

    # List guild invites: manage_guild alone includes metadata.
    _set_bot_perms(env, manage_guild=True)
    listed_mgr = await guild.invites()
    assert len(listed_mgr) == 2 and listed_mgr[0].max_uses == 5

    # List guild invites: view_audit_log alone succeeds and omits metadata.
    _set_bot_perms(env, view_audit_log=True)
    listed_auditor = await guild.invites()
    assert len(listed_auditor) == 2 and listed_auditor[0].max_uses is None

    # List guild invites: neither fails with 403.
    _set_bot_perms(env)
    with pytest.raises(discord.Forbidden):
        await guild.invites()

    # Delete invite: manage_guild alone succeeds without manage_channels.
    _set_bot_perms(env, manage_guild=True)
    await inv1.delete()

    # Delete invite: manage_channels alone (with view_channel) succeeds without manage_guild.
    _set_bot_perms(env, view_channel=True, manage_channels=True)
    await inv2.delete()

    # Delete invite: neither fails with 403.
    inv3 = env.backend.create_invite(channel.id, env.bot.user.id)
    _set_bot_perms(env, view_channel=True)
    with pytest.raises(discord.Forbidden):
        await env.bot.http.delete_invite(inv3.code)


async def test_invite_expires_on_virtual_clock_and_max_age_zero_persists(env, channel):
    """S21: timed invites vanish on expiry while max_age=0 invites stay."""
    ch = env.bot.get_channel(channel.id)
    guild = env.bot.get_guild(env.guild.id)
    short = await ch.create_invite(max_age=60)
    permanent = await ch.create_invite(max_age=0)
    await env.settle()

    # Boundary: 59s is still valid.
    await env.advance_time(59)
    assert (await env.bot.fetch_invite(short.code)).code == short.code
    assert {i.code for i in await guild.invites()} == {short.code, permanent.code}

    # Boundary: reaching 60s expires the short invite, leaving permanent intact.
    await env.advance_time(1)
    assert [i.code for i in await guild.invites()] == [permanent.code]
    assert [i.code for i in await ch.invites()] == [permanent.code]
    with pytest.raises(discord.HTTPException):
        await env.bot.fetch_invite(short.code)
    assert (await env.bot.fetch_invite(permanent.code)).code == permanent.code


async def test_channel_deletion_drops_only_its_own_invites(env, channel):
    """Invites are dropped when their channel is deleted."""
    sibling = env.guild.create_text_channel("sibling")
    await env.settle()
    ch = env.bot.get_channel(channel.id)
    guild = env.bot.get_guild(env.guild.id)
    invite = await ch.create_invite(max_age=0)
    kept = await env.bot.get_channel(sibling.id).create_invite(max_age=0)

    await ch.delete()
    await env.settle()
    assert [i.code for i in await guild.invites()] == [kept.code]
    with pytest.raises(discord.HTTPException):
        await env.bot.fetch_invite(invite.code)


async def test_invites_name_their_guild(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    created = await guild.get_channel(channel.id).create_invite()
    assert created.guild == (await env.bot.fetch_invite(created.code)).guild == guild
    assert (await guild.invites())[0].guild == guild
    assert (await env.bot.delete_invite(created.code)).guild == guild
