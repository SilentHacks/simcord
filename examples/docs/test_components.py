import discord
import pytest
from discord.ext import commands

import simcord


# --8<-- [start:confirm-bot]
class ConfirmView(discord.ui.View):
    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.finish(interaction, "Purged.")

    @discord.ui.button(label="Cancel")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.finish(interaction, "Cancelled.")

    async def finish(self, interaction: discord.Interaction, text: str) -> None:
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(content=text, view=self)
        self.stop()


# --8<-- [end:confirm-bot]


class ColorView(discord.ui.View):
    @discord.ui.select(
        custom_id="color",
        options=[discord.SelectOption(label=c, value=c) for c in ("red", "green", "blue")],
    )
    async def color(self, interaction: discord.Interaction, select: discord.ui.Select) -> None:
        await interaction.response.send_message(f"You picked {select.values[0]}")

    @discord.ui.select(cls=discord.ui.UserSelect, custom_id="who", max_values=5)
    async def who(self, interaction: discord.Interaction, select: discord.ui.UserSelect) -> None:
        names = ", ".join(user.display_name for user in select.values)
        await interaction.response.send_message(f"Picked {names}")


class FeedbackModal(discord.ui.Modal, title="Feedback"):
    name = discord.ui.TextInput(label="Name", custom_id="name")
    comment = discord.ui.TextInput(label="Comment", custom_id="comment", style=discord.TextStyle.paragraph)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(f"Thanks {self.name.value}!", ephemeral=True)


class OfferView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=60)
        self.message: discord.Message | None = None

    @discord.ui.button(label="Accept")
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message("Accepted")

    async def on_timeout(self) -> None:
        await self.message.edit(content="This offer has expired.", view=None)


# --8<-- [start:persistent-bot]
class RefreshPanel(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Refresh", custom_id="panel:refresh")
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message("Refreshed", ephemeral=True)


# --8<-- [end:persistent-bot]


class Welcome(discord.ui.LayoutView):
    container = discord.ui.Container(
        discord.ui.TextDisplay("Welcome to the server!"),
        discord.ui.ActionRow(discord.ui.Button(label="Rules", url="https://example.com/rules")),
    )


def create_bot() -> commands.Bot:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())

    @bot.tree.command(description="Delete recent messages")
    async def purge(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Are you sure?", view=ConfirmView())

    @bot.tree.command(description="Pick things")
    async def pick(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Choose:", view=ColorView())

    @bot.tree.command(description="Send feedback")
    async def feedback(interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(FeedbackModal())

    @bot.tree.command(description="Make an offer")
    async def offer(interaction: discord.Interaction) -> None:
        view = OfferView()
        await interaction.response.send_message("Want it?", view=view)
        view.message = await interaction.original_response()

    @bot.tree.command(description="Post the panel")
    async def panel(interaction: discord.Interaction) -> None:
        await interaction.response.send_message("Panel", view=RefreshPanel())

    @bot.tree.command(description="Show the welcome card")
    async def welcome(interaction: discord.Interaction) -> None:
        await interaction.response.send_message(view=Welcome())

    async def setup_hook() -> None:
        bot.add_view(RefreshPanel())
        await bot.tree.sync()

    bot.setup_hook = setup_hook
    return bot


@pytest.fixture
def simcord_bot():
    return create_bot()


@pytest.fixture
def world(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    return guild, channel, alice


# --8<-- [start:confirm]
async def test_cancel_disables_the_buttons(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    started = await alice.slash(channel, "purge")
    prompt = started.response.message

    cancelled = await alice.click(prompt, label="Cancel")
    assert cancelled.response.content == "Cancelled."

    with pytest.raises(simcord.SetupError, match="disabled"):
        await alice.click(prompt, label="Confirm")


# --8<-- [end:confirm]


async def test_selects(simcord_env, world):
    guild, channel, alice = world
    # --8<-- [start:select]
    shown = await alice.slash(channel, "pick")
    menu = shown.response.message

    picked = await alice.select(menu, ["green"], custom_id="color")
    assert picked.response.content == "You picked green"

    bob = guild.add_member(simcord_env.create_user("bob"))
    people = await alice.select(menu, [alice, bob], custom_id="who")
    assert people.response.content == "Picked alice, bob"
    # --8<-- [end:select]

    with pytest.raises(simcord.SetupError, match="does not exist"):
        await alice.select(menu, ["purple"], custom_id="color")


async def test_modal(world):
    _guild, channel, alice = world
    # --8<-- [start:modal]
    shown = await alice.slash(channel, "feedback")
    assert shown.modal is not None

    submitted = await alice.submit_modal(shown, {"name": "Alice", "comment": "Great bot"})
    assert submitted.response.content == "Thanks Alice!"
    # --8<-- [end:modal]


async def test_view_timeout(simcord_env, world):
    _guild, channel, alice = world
    # --8<-- [start:timeout]
    await alice.slash(channel, "offer")  # a View with timeout=60
    await simcord_env.advance_time(60)

    assert channel.last_message.content == "This offer has expired."
    assert channel.last_message.components == []
    # --8<-- [end:timeout]


async def test_persistent_view(simcord_env, world):
    _guild, channel, alice = world
    # --8<-- [start:restart]
    shown = await alice.slash(channel, "panel")
    panel = shown.response.message

    await simcord_env.restart_bot(create_bot())

    clicked = await alice.click(panel, custom_id="panel:refresh")
    assert clicked.response.content == "Refreshed"
    # --8<-- [end:restart]


async def test_layout_view(world):
    _guild, channel, alice = world
    # --8<-- [start:layout]
    shown = await alice.slash(channel, "welcome")

    simcord.assert_responded(shown, component_text="Welcome to the server!")
    # --8<-- [end:layout]
