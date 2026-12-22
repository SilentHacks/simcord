import discord


async def test_emoji_crud(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    emoji = await guild.create_custom_emoji(name="party", image=b"\x89PNG\r\n\x1a\n")
    await env.settle()

    assert "GUILD_EMOJIS_UPDATE" in env.transcript()
    assert emoji.id in env.backend.get_guild(env.guild.id).emojis

    fetched = await guild.fetch_emojis()
    assert [e.name for e in fetched] == ["party"]

    await emoji.delete()
    await env.settle()
    assert emoji.id not in env.backend.get_guild(env.guild.id).emojis


async def test_sticker_listing_and_delete(env, channel):
    # Stickers upload via multipart; create through the omnipotent builder, then
    # exercise the read/delete routes the bot uses.
    sticker = env.guild.create_sticker("wave", tags="wave")
    guild = env.bot.get_guild(env.guild.id)

    fetched = await guild.fetch_stickers()
    assert [s.name for s in fetched] == ["wave"]

    full = await guild.fetch_sticker(sticker.id)
    await full.delete()
    await env.settle()
    assert sticker.id not in env.backend.get_guild(env.guild.id).stickers


async def test_emoji_fetch_single_and_edit(env):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Nitro")
    emoji = await guild.create_custom_emoji(name="party", image=b"\x89PNG\r\n\x1a\n")
    await env.settle()

    fetched = await guild.fetch_emoji(emoji.id)
    assert fetched.id == emoji.id

    await emoji.edit(name="celebrate", roles=[role])
    await env.settle()

    backend_emoji = env.backend.get_emoji(env.guild.id, emoji.id)
    assert backend_emoji.name == "celebrate"
    assert role.id in backend_emoji.role_ids


async def test_sticker_edit(env):
    sticker = env.guild.create_sticker("wave", tags="wave")
    guild = env.bot.get_guild(env.guild.id)

    full = await guild.fetch_sticker(sticker.id)
    # GuildSticker.edit converts a unicode emoji to its unicode *name* and sends
    # that as the sticker's tags (unlike create, which sends the raw char).
    await full.edit(name="hello", description="a greeting", emoji="👋")
    await env.settle()

    backend_sticker = env.backend.get_guild(env.guild.id).stickers[sticker.id]
    assert backend_sticker.name == "hello"
    assert backend_sticker.description == "a greeting"
    assert backend_sticker.tags == "WAVING_HAND_SIGN"


async def test_emoji_requires_permission(env, channel):
    """Creating a guild emoji requires CREATE_GUILD_EXPRESSIONS (emoji.mdx 123)."""
    guild = env.bot.get_guild(env.guild.id)
    mask = ~discord.Permissions(create_expressions=True).value
    for role in env.backend.get_guild(env.guild.id).roles.values():
        role.permissions &= mask
    try:
        await guild.create_custom_emoji(name="x", image=b"\x89PNG\r\n\x1a\n")
    except discord.Forbidden:
        return
    raise AssertionError("expected Forbidden")


def _set_bot_guild_permissions(env, **bits: bool) -> None:
    guild = env.backend.get_guild(env.guild.id)
    for role in guild.roles.values():
        role.permissions = 0
    role_ids = guild.members[env.bot.user.id].role_ids
    guild.roles[role_ids[0]].permissions = discord.Permissions(**bits).value


async def test_expression_create_edit_and_delete_permission_split(env):
    """S48: CREATE_GUILD_EXPRESSIONS vs MANAGE_GUILD_EXPRESSIONS for own and others' expressions."""
    import pytest

    guild = env.bot.get_guild(env.guild.id)
    png = b"\x89PNG\r\n\x1a\n"
    alice = env.guild.add_member(env.create_user("alice"))
    other_emoji = env.backend.create_emoji(env.guild.id, "theirs", alice.id)

    # Create Expressions alone can create, edit, and delete the bot's own emoji,
    # but cannot edit or delete another user's emoji.
    _set_bot_guild_permissions(env, create_expressions=True)
    own = await guild.create_custom_emoji(name="mine", image=png)
    await own.edit(name="mine2")
    with pytest.raises(discord.Forbidden):
        await (await guild.fetch_emoji(other_emoji.id)).edit(name="nope")
    with pytest.raises(discord.Forbidden):
        await (await guild.fetch_emoji(other_emoji.id)).delete()
    await own.delete()

    # Manage Expressions alone cannot create, but can edit and delete others' emojis.
    _set_bot_guild_permissions(env, manage_expressions=True)
    with pytest.raises(discord.Forbidden):
        await guild.create_custom_emoji(name="blocked", image=png)
    await (await guild.fetch_emoji(other_emoji.id)).edit(name="renamed")
    await (await guild.fetch_emoji(other_emoji.id)).delete()

    # Neither permission blocks create, edit, and delete.
    third = env.backend.create_emoji(env.guild.id, "third", env.bot.user.id)
    _set_bot_guild_permissions(env)
    with pytest.raises(discord.Forbidden):
        await guild.create_custom_emoji(name="none", image=png)
    with pytest.raises(discord.Forbidden):
        await (await guild.fetch_emoji(third.id)).edit(name="none")
    with pytest.raises(discord.Forbidden):
        await (await guild.fetch_emoji(third.id)).delete()
