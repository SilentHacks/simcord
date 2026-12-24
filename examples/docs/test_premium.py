import datetime

import discord
import pytest
from discord.ext import commands

import simcord

PREMIUM_SKU_ID = 1_000_000_000_000_000_001


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())

    @bot.tree.command(description="A premium-only command")
    async def theme(interaction: discord.Interaction) -> None:
        if any(e.sku_id == PREMIUM_SKU_ID for e in interaction.entitlements):
            await interaction.response.send_message("Theme changed.")
            return
        upgrade = discord.ui.View()
        upgrade.add_item(discord.ui.Button(sku_id=PREMIUM_SKU_ID))
        await interaction.response.send_message("This needs Premium.", view=upgrade)

    async def setup_hook() -> None:
        await bot.tree.sync()

    bot.setup_hook = setup_hook
    return bot


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    return create_bot()


# --8<-- [start:entitlement]
async def test_premium_command(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    premium = simcord_env.create_sku("Premium", id=PREMIUM_SKU_ID)

    refused = await alice.slash(channel, "theme")
    assert refused.response.content == "This needs Premium."

    await simcord_env.grant_entitlement(premium, guild=guild)

    allowed = await alice.slash(channel, "theme")
    assert allowed.response.content == "Theme changed."


# --8<-- [end:entitlement]


async def test_premium_button_is_not_clickable(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    simcord_env.create_sku("Premium", id=PREMIUM_SKU_ID)
    # --8<-- [start:button]
    refused = await alice.slash(channel, "theme")
    button = refused.response.message.components[0].children[0]
    assert button.sku_id == PREMIUM_SKU_ID

    with pytest.raises(simcord.SetupError, match="premium"):
        await alice.click(refused.response.message, label=button.label)
    # --8<-- [end:button]


async def test_expiry(simcord_env):
    guild = simcord_env.create_guild()
    premium = simcord_env.create_sku("Premium", id=PREMIUM_SKU_ID)
    # --8<-- [start:expiry]
    grant = await simcord_env.grant_entitlement(premium, guild=guild)
    await grant.schedule_end(simcord_env.now() + datetime.timedelta(days=7))
    assert grant.snapshot().ends_at is None  # Discord shows no end until it happens

    await simcord_env.advance_time(7 * 24 * 60 * 60)
    assert grant.snapshot().ends_at == simcord_env.now()
    # --8<-- [end:expiry]


async def test_subscription(simcord_env):
    guild = simcord_env.create_guild()
    alice = guild.add_member(simcord_env.create_user("alice"))
    # --8<-- [start:subscription]
    personal = discord.SKUFlags(user_subscription=True)
    basic = simcord_env.create_sku("Basic", flags=personal)
    plus = simcord_env.create_sku("Plus", flags=personal)

    sub = await simcord_env.create_subscription(basic, alice)
    first = simcord_env.get_entitlement(sub.entitlement_ids[0])

    await sub.upgrade(plus)
    assert first.snapshot().ends_at == simcord_env.now()  # the Basic entitlement ended

    await sub.cancel()
    assert sub.status == 2  # ending; access stays open until the period ends
    await simcord_env.advance_time(30 * 24 * 60 * 60)
    await sub.end()
    assert sub.status == 1  # inactive
    # --8<-- [end:subscription]

    # --8<-- [start:list]
    history = [s async for s in plus.snapshot().subscriptions(user=alice.user)]
    assert [s.id for s in history] == [sub.id]
    # --8<-- [end:list]


async def test_consumable(simcord_env):
    guild = simcord_env.create_guild()
    alice = guild.add_member(simcord_env.create_user("alice"))
    # --8<-- [start:consumable]
    coins = simcord_env.create_sku("Coins", type=discord.SKUType.consumable)
    bought = await simcord_env.grant_entitlement(coins, user=alice)

    await bought.snapshot().consume()
    await bought.replay_create()  # deliver the purchase event a second time

    assert (await simcord_env.bot.fetch_entitlement(bought.id)).consumed
    # --8<-- [end:consumable]
