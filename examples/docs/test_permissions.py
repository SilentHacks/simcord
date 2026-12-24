import discord
import pytest
from discord import app_commands
from discord.ext import commands

import simcord


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    async def announce(ctx: commands.Context, *, text: str) -> None:
        channel = discord.utils.get(ctx.guild.text_channels, name="announcements")
        await channel.send(text)

    @bot.tree.command(description="Ban a member")
    @app_commands.checks.has_permissions(ban_members=True)
    async def ban(interaction: discord.Interaction, user: discord.Member) -> None:
        try:
            await user.ban()
        except discord.Forbidden:
            await interaction.response.send_message("I can't ban that member.", ephemeral=True)
            return
        await interaction.response.send_message(f"Banned {user.mention}", ephemeral=True)

    @bot.tree.error
    async def on_app_command_error(
        interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message("You can't do that.", ephemeral=True)
        else:
            raise error

    async def setup_hook() -> None:
        await bot.tree.sync()

    bot.setup_hook = setup_hook
    return bot


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    return create_bot()


# --8<-- [start:bot-forbidden]
async def test_bot_cannot_post_in_a_locked_channel(simcord_env):
    guild = simcord_env.create_guild()
    general = guild.create_text_channel("general")
    guild.create_text_channel(
        "announcements",
        overwrites={guild.default_role: discord.PermissionOverwrite(send_messages=False)},
    )
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(general, "!announce Hello")

    simcord.assert_error(simcord_env, discord.Forbidden, code=50013)


# --8<-- [end:bot-forbidden]


# --8<-- [start:roles]
async def test_only_moderators_can_ban(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    mods = guild.create_role("Mods", permissions=discord.Permissions(ban_members=True))
    mod = guild.add_member(simcord_env.create_user("mod"), roles=[mods])
    alice = guild.add_member(simcord_env.create_user("alice"))
    spammer = guild.add_member(simcord_env.create_user("spammer"))

    denied = await alice.slash(channel, "ban", user=spammer)
    assert denied.response.content == "You can't do that."
    simcord.assert_error(simcord_env, app_commands.MissingPermissions)

    allowed = await mod.slash(channel, "ban", user=spammer)
    assert allowed.response.content == f"Banned {spammer.mention}"
    assert guild.get_ban(spammer) is not None


# --8<-- [end:roles]


async def test_hierarchy(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    # --8<-- [start:hierarchy]
    mods = guild.create_role("Mods", permissions=discord.Permissions(ban_members=True))
    mod = guild.add_member(simcord_env.create_user("mod"), roles=[mods])
    boss = guild.add_member(
        simcord_env.create_user("boss"), roles=[guild.create_role("Admins", position=10)]
    )  # above the bot's role

    result = await mod.slash(channel, "ban", user=boss)

    assert result.response.content == "I can't ban that member."
    assert guild.get_ban(boss) is None
    # --8<-- [end:hierarchy]


async def test_explain(simcord_env):
    guild = simcord_env.create_guild()
    # --8<-- [start:explain]
    channel = guild.create_text_channel(
        "read-only",
        overwrites={guild.default_role: discord.PermissionOverwrite(send_messages=False)},
    )
    alice = guild.add_member(simcord_env.create_user("alice"))

    explained = simcord_env.explain_permissions(alice, channel)
    assert [step["source"] for step in explained["steps"]] == [
        "everyone",
        "everyone_overwrite",
        "role_overwrites",
    ]
    assert not discord.Permissions(explained["effective"]).send_messages
    # --8<-- [end:explain]


async def test_overwrite_for_the_bot(simcord_env):
    guild = simcord_env.create_guild()
    general = guild.create_text_channel("general")
    # --8<-- [start:bot-overwrite]
    guild.create_text_channel(
        "announcements",
        overwrites={guild.me: discord.PermissionOverwrite(send_messages=False)},
    )
    # --8<-- [end:bot-overwrite]
    alice = guild.add_member(simcord_env.create_user("alice"))
    await alice.send(general, "!announce Hello")
    simcord.assert_error(simcord_env, discord.Forbidden, code=50013)
