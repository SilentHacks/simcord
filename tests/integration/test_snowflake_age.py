"""Tests for pinning user/guild snowflake IDs and created_at timestamps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import discord
import pytest
from discord.ext import commands

import simcord


async def test_user_and_guild_created_at_control_snowflake_age() -> None:
    bot = commands.AutoShardedBot(command_prefix="!", intents=discord.Intents.default(), shard_count=2)
    seen: list[tuple[datetime, datetime]] = []

    @bot.tree.command(name="age", description="Inspect account and server creation timestamps")
    async def age(interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        seen.append((interaction.user.created_at, interaction.guild.created_at))
        await interaction.response.send_message("ok")

    async with simcord.run(bot) as env:
        old_ts = env.now() - timedelta(days=90)
        new_ts = env.now() - timedelta(days=5)
        offset_ts = old_ts.astimezone(timezone(timedelta(hours=-6)))

        guild = env.create_guild("Established", created_at=old_ts, shard_id=1)
        channel = guild.create_text_channel("general")
        veteran = guild.add_member(env.create_user("veteran", created_at=offset_ts))
        twin = guild.add_member(env.create_user("twin", created_at=old_ts))
        newcomer = guild.add_member(env.create_user("newcomer", created_at=new_ts))

        assert veteran.id != twin.id
        cached_guild = bot.get_guild(guild.id)
        assert cached_guild is not None
        assert cached_guild.shard_id == 1
        assert abs(cached_guild.created_at - old_ts) < timedelta(milliseconds=2)

        await bot.tree.sync()
        await veteran.slash(channel, "age")
        await newcomer.slash(channel, "age")

        assert seen[0][0] == old_ts
        assert seen[1][0] == new_ts
        assert abs(seen[0][1] - old_ts) < timedelta(milliseconds=2)
        env.raise_errors()


async def test_create_user_pinned_id_and_validation() -> None:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())

    async with simcord.run(bot) as env:
        pinned = env.create_user("pinned", id=123456789012345678)
        assert pinned.id == 123456789012345678

        with pytest.raises(simcord.SetupError, match="already reserved"):
            env.create_user("dup", id=123456789012345678)

        with pytest.raises(simcord.SetupError, match="not both"):
            env.create_user("both", id=999, created_at=env.now())

        with pytest.raises(simcord.SetupError, match="not both"):
            env.create_guild("Both", id=888, created_at=env.now())

        with pytest.raises(simcord.SetupError, match="timezone-aware"):
            env.create_user("naive", created_at=datetime(2025, 1, 1))

        with pytest.raises(simcord.SetupError, match="outside the 64-bit range"):
            env.create_user("pre-epoch", created_at=datetime(2014, 1, 1, tzinfo=UTC))

        env.raise_errors()


async def test_created_at_leaves_the_clock_and_later_ids_alone() -> None:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.all())

    async with simcord.run(bot) as env:
        started = env.now()
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        recent = guild.add_member(env.create_user("recent"))
        first = await recent.send(channel, "first")
        old = guild.add_member(env.create_user("old", created_at=started - timedelta(days=900)))
        ahead = guild.add_member(env.create_user("ahead", created_at=started + timedelta(days=1)))
        second = await old.send(channel, "second")
        third = await ahead.send(channel, "third")

        assert env.now() == started
        assert old.id < recent.id < first.id < second.id < third.id < ahead.id
        cached = bot.get_channel(channel.id)
        assert isinstance(cached, discord.TextChannel)
        assert [m.id async for m in cached.history(oldest_first=True)] == [first.id, second.id, third.id]
        # Member pages follow user IDs, so age decides the order.
        page = await bot.http.get_members(guild.id, 2, None)
        assert int(page[0]["user"]["id"]) == old.id
        rest = await bot.http.get_members(guild.id, 100, recent.id)
        assert [int(row["user"]["id"]) for row in rest] == [ahead.id]
