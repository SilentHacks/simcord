import discord
import pytest
from discord import app_commands
from discord.ext import commands

import simcord

TAGS = ["python", "pytest", "rust"]


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())

    @bot.tree.command(description="Greet someone")
    @app_commands.describe(name="Who to greet")
    async def greet(interaction: discord.Interaction, name: str) -> None:
        await interaction.response.send_message(f"Hello, {name}!", ephemeral=True)

    config = app_commands.Group(name="config", description="Server settings")

    @config.command(name="set", description="Change a setting")
    async def config_set(interaction: discord.Interaction, key: str, value: str) -> None:
        await interaction.response.send_message(f"{key} is now {value}")

    bot.tree.add_command(config)

    @bot.tree.command(description="Look up a tag")
    async def tag(interaction: discord.Interaction, name: str) -> None:
        await interaction.response.send_message(f"Tag: {name}")

    @tag.autocomplete("name")
    async def tag_name(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [app_commands.Choice(name=t, value=t) for t in TAGS if t.startswith(current)]

    @bot.tree.command(description="Roll some dice")
    async def roll(interaction: discord.Interaction, sides: app_commands.Range[int, 2, 100]) -> None:
        await interaction.response.send_message(f"Rolling a d{sides}")

    @bot.tree.context_menu(name="User info")
    async def user_info(interaction: discord.Interaction, member: discord.Member) -> None:
        await interaction.response.send_message(f"{member.display_name} joined", ephemeral=True)

    @bot.tree.context_menu(name="Quote")
    async def quote(interaction: discord.Interaction, message: discord.Message) -> None:
        await interaction.response.send_message(f"> {message.content}")

    @bot.tree.command(description="Change server settings")
    @app_commands.default_permissions(manage_guild=True)
    async def settings(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Settings")

    @bot.tree.command(description="Show help")
    @app_commands.allowed_contexts(guilds=True, dms=True)
    async def help(interaction: discord.Interaction) -> None:
        where = "a server" if interaction.guild else "a DM"
        await interaction.response.send_message(f"Help, sent in {where}")

    @bot.tree.command(description="Show your language")
    async def language(interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            f"{interaction.locale.value} in {interaction.guild_locale.value}"
        )

    @bot.tree.command(description="Upload an image")
    async def upload(interaction: discord.Interaction, file: discord.Attachment) -> None:
        data = await file.read()
        await interaction.response.send_message(f"{file.filename}: {len(data)} bytes")

    async def setup_hook() -> None:
        await bot.tree.sync()

    bot.setup_hook = setup_hook
    return bot


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    return create_bot()


@pytest.fixture
def world(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    return guild, channel, alice


# --8<-- [start:slash]
async def test_greet(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    result = await alice.slash(channel, "greet", name="Ada")

    assert result.ephemeral
    assert result.response.content == "Hello, Ada!"


# --8<-- [end:slash]


async def test_subcommand_and_context_menus(simcord_env, world):
    guild, channel, alice = world
    # --8<-- [start:subcommand]
    result = await alice.slash(channel, "config set", key="lang", value="en")
    assert result.response.content == "lang is now en"
    # --8<-- [end:subcommand]
    with pytest.raises(simcord.OptionError) as error:
        await alice.slash(channel, "config")
    assert error.value.code == "command-not-leaf"

    # --8<-- [start:context-menu]
    bob = guild.add_member(simcord_env.create_user("bob"))
    info = await alice.context_menu(channel, "User info", bob)
    assert info.response.content == "bob joined"

    message = await bob.send(channel, "Tests are documentation")
    quoted = await alice.context_menu(channel, "Quote", message)
    assert quoted.response.content == "> Tests are documentation"
    # --8<-- [end:context-menu]


async def test_autocomplete(world):
    _guild, channel, alice = world
    # --8<-- [start:autocomplete]
    choices = await alice.autocomplete(channel, "tag", "name", "py")
    assert [choice["value"] for choice in choices] == ["python", "pytest"]
    # --8<-- [end:autocomplete]


async def test_option_validation(world):
    _guild, channel, alice = world
    # --8<-- [start:option-error]
    with pytest.raises(simcord.OptionError) as error:
        await alice.slash(channel, "roll", sides=500)
    assert error.value.code == "option-range"
    # --8<-- [end:option-error]


async def test_attachment_option(world):
    _guild, channel, alice = world
    # --8<-- [start:attachment]
    result = await alice.slash(channel, "upload", file=("photo.png", b"image bytes"))
    assert result.response.content == "photo.png: 11 bytes"
    # --8<-- [end:attachment]


async def test_visibility(simcord_env, world):
    guild, channel, alice = world
    # --8<-- [start:visibility]
    with pytest.raises(simcord.SetupError, match="reason: default-member-permissions"):
        await alice.slash(channel, "settings")
    assert "settings" not in alice.available_commands(channel)

    admins = guild.create_role("Admins", permissions=discord.Permissions(manage_guild=True))
    admin = guild.add_member(simcord_env.create_user("admin"), roles=[admins])
    assert "settings" in admin.available_commands(channel)
    # --8<-- [end:visibility]


async def test_command_permission_overrides(simcord_env, world):
    guild, channel, alice = world
    other = guild.create_text_channel("other")
    # --8<-- [start:overrides]
    bot = simcord_env.bot
    command = next(c for c in await bot.tree.fetch_commands() if c.name == "greet")
    guild.set_command_permissions(command, {guild.all_channels: False, channel: True})
    await simcord_env.settle()

    assert "greet" in alice.available_commands(channel)
    assert "greet" not in alice.available_commands(other)
    # --8<-- [end:overrides]


async def test_dm_command(simcord_env):
    # --8<-- [start:dm]
    user = simcord_env.create_user("alice")
    result = await user.slash("help")
    assert result.response.content == "Help, sent in a DM"
    # --8<-- [end:dm]


async def test_locales(simcord_env):
    # --8<-- [start:locales]
    guild = simcord_env.create_guild("Tokyo", preferred_locale="ja")
    channel = guild.create_text_channel("general")
    yumi = guild.add_member(simcord_env.create_user("yumi", locale="ja"))

    result = await yumi.slash(channel, "language")
    assert result.response.content == "ja in ja"

    yumi.set_locale(discord.Locale.german)
    result = await yumi.slash(channel, "language")
    assert result.response.content == "de in ja"
    # --8<-- [end:locales]
