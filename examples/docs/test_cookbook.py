import asyncio

import discord
import pytest
from discord.ext import commands

import simcord


# --8<-- [start:prompt-bot]
class Consent(discord.ui.View):
    agreed = False

    @discord.ui.button(label="Agree")
    async def agree(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        self.agreed = True
        self.stop()


class ConsentScreen:
    """Shows a prompt and waits for the answer some other way."""

    def __init__(self) -> None:
        self.decisions: dict[int, asyncio.Future[bool]] = {}

    async def wait_for_decision(self, user_id: int) -> bool:
        decision = asyncio.get_running_loop().create_future()
        self.decisions[user_id] = decision
        return await decision


def create_bot() -> commands.Bot:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    bot.saved: list[str] = []
    bot.consent_screen = ConsentScreen()

    @bot.tree.command(description="Save your settings")
    async def consent(interaction: discord.Interaction) -> None:
        view = Consent()
        await interaction.response.send_message("Save your settings?", view=view, ephemeral=True)
        await view.wait()
        if view.agreed:
            bot.saved.append(interaction.user.name)

    @bot.tree.command(description="Save your settings after a confirmation")
    async def confirm(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Confirm in the app", ephemeral=True)
        if await bot.consent_screen.wait_for_decision(interaction.user.id):
            bot.saved.append(interaction.user.name)

    @bot.tree.command(description="Post the daily summary")
    async def summary(interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            await interaction.channel.send("Today's summary: all quiet")
        except discord.DiscordServerError:
            await interaction.followup.send("Summary unavailable; try again later.")
        else:
            await interaction.followup.send("Posted")

    async def setup_hook() -> None:
        await bot.tree.sync()

    bot.setup_hook = setup_hook
    return bot


# --8<-- [end:prompt-bot]


@pytest.fixture
def simcord_bot():
    return create_bot()


@pytest.fixture
def world(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    bob = guild.add_member(simcord_env.create_user("bob"))
    return channel, alice, bob


async def test_view_wait(simcord_env, world):
    channel, alice, _bob = world
    # --8<-- [start:view-wait]
    opened = await alice.slash(channel, "consent")  # returns while the command waits
    await alice.click(opened.response.message, label="Agree")  # the command carries on

    assert simcord_env.bot.saved == ["alice"]
    # --8<-- [end:view-wait]


# --8<-- [start:own-wait]
async def test_own_wait(simcord_env, world, monkeypatch):
    channel, alice, _bob = world
    screen = simcord_env.bot.consent_screen
    original = screen.wait_for_decision
    monkeypatch.setattr(
        screen,
        "wait_for_decision",
        lambda *args: simcord_env.external_wait(original(*args), reason="user confirmation"),
    )

    await alice.slash(channel, "confirm")
    screen.decisions[alice.user.id].set_result(True)  # the user confirms
    await simcord_env.settle()

    assert simcord_env.bot.saved == ["alice"]


# --8<-- [end:own-wait]


async def test_only_invoker_clicks(simcord_env, world):
    channel, alice, bob = world
    # --8<-- [start:ephemeral-click]
    opened = await alice.slash(channel, "consent")  # an ephemeral prompt

    with pytest.raises(simcord.SetupError):
        await bob.click(opened.response.message, label="Agree")
    # --8<-- [end:ephemeral-click]
    await alice.click(opened.response.message, label="Agree")


async def test_outage_fallback(simcord_env, world):
    channel, alice, _bob = world
    # --8<-- [start:outage]
    simcord_env.inject_error("POST", f"/channels/{channel.id}/messages", status=500, times=5)

    await alice.slash(channel, "summary")
    await simcord_env.advance_time(25)  # let discord.py use up its five attempts

    assert channel.last_message.content == "Summary unavailable; try again later."
    assert simcord_env.errors == []
    # --8<-- [end:outage]
