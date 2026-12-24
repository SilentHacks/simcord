import discord
import pytest
from discord.ext import commands

import simcord


# --8<-- [start:bot]
class NotifyBot(commands.Bot):
    def __init__(self) -> None:
        super().__init__(command_prefix="!", intents=discord.Intents.default())
        self.destinations: list[int] = []
        self.paused: set[int] = set()

    async def on_guild_unavailable(self, guild: discord.Guild) -> None:
        self.paused.add(guild.id)

    async def on_guild_available(self, guild: discord.Guild) -> None:
        self.paused.discard(guild.id)

    async def deliver(self, text: str) -> None:
        for channel_id in self.destinations:
            channel = self.get_channel(channel_id)
            if channel.guild.id not in self.paused:
                await channel.send(text)


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    return NotifyBot()


# --8<-- [start:outage]
async def test_delivery_pauses_during_an_outage(simcord_env):
    down = simcord_env.create_guild("First")
    healthy = simcord_env.create_guild("Second")
    first = down.create_text_channel("alerts")
    second = healthy.create_text_channel("alerts")
    simcord_env.bot.destinations = [first.id, second.id]

    def posts_since(start: int) -> list[str]:
        return [r.path for r in simcord_env.http_requests[start:] if r.method == "POST"]

    start = len(simcord_env.http_requests)
    await down.set_unavailable(allow_requests=True)
    await simcord_env.bot.deliver("Update")
    assert posts_since(start) == [f"/channels/{second.id}/messages"]

    start = len(simcord_env.http_requests)
    await down.set_available()
    await simcord_env.bot.deliver("Update")
    assert posts_since(start) == [
        f"/channels/{first.id}/messages",
        f"/channels/{second.id}/messages",
    ]


# --8<-- [end:outage]


async def test_requests_fail_by_default(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("alerts")
    await guild.set_unavailable()
    with pytest.raises(simcord.UnavailableGuildRequest):
        await simcord_env.bot.get_channel(channel.id).send("hello")
