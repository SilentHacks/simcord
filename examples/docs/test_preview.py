import discord
import pytest
from discord.ext import commands

PREMIUM_SKU_ID = 1_000_000_000_000_000_001


# --8<-- [start:bot]
class Panel(discord.ui.View):
    @discord.ui.button(label="Refresh", custom_id="panel:refresh")
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Status: refreshed")


def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.command()
    async def panel(ctx: commands.Context) -> None:
        await ctx.send("Status: waiting", view=Panel())

    @bot.command()
    async def shop(ctx: commands.Context) -> None:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(sku_id=PREMIUM_SKU_ID))
        await ctx.send("Unlock themes", view=view)

    return bot


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    return create_bot()


@pytest.fixture
def world(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("preview")
    alice = guild.add_member(simcord_env.create_user("alice"))
    return channel, alice


async def test_snapshot(simcord_env, world):
    channel, alice = world
    # --8<-- [start:snapshot]
    await alice.send(channel, "!panel")
    panel = channel.last_message

    async with simcord_env.preview(channel, viewers=[alice]) as preview:
        await preview.show(panel)
        await alice.click(panel, label="Refresh")
        await preview.refresh()  # show what changed since the page was published

        snapshot = await preview.snapshot()
        focused = snapshot["messages"][snapshot["targetId"]]
        assert focused["content"] == "Status: refreshed"
    # --8<-- [end:snapshot]


async def test_sku_presentation(simcord_env, world):
    channel, alice = world
    # --8<-- [start:sku]
    await alice.send(channel, "!shop")

    async with simcord_env.preview(
        channel,
        viewers=[alice],
        sku_presentations={
            str(PREMIUM_SKU_ID): {"name": "Themes", "price_text": "$2.99", "locale": "en-US"},
        },
    ) as preview:
        snapshot = await preview.snapshot()
        assert not [d for d in snapshot["diagnostics"] if d["code"] == "premium-sku-metadata-missing"]
    # --8<-- [end:sku]


async def test_screenshot(simcord_env, world, tmp_path):
    pytest.importorskip("playwright")
    channel, alice = world
    # --8<-- [start:screenshot]
    await alice.send(channel, "!panel")

    async with simcord_env.preview(channel, viewers=[alice]) as preview:
        capture = await preview.screenshot(tmp_path / "panel.png", viewport=(480, 320))
        assert capture.ready and capture.complete
    # --8<-- [end:screenshot]
