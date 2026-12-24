import discord
import pytest
from discord.ext import commands

import simcord


def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.event
    async def on_member_join(member: discord.Member) -> None:
        channel = discord.utils.get(member.guild.text_channels, name="welcome")
        if channel is not None:
            await channel.send(f"Welcome {member.mention}!")

    @bot.command()
    async def secret(ctx: commands.Context) -> None:
        await ctx.send("Only some people can read this channel.")

    return bot


@pytest.fixture
def simcord_bot():
    return create_bot()


# --8<-- [start:builders]
async def test_builders_and_settle(simcord_env):
    guild = simcord_env.create_guild("My Server")
    welcome = guild.create_text_channel("welcome")
    mods = guild.create_role("Mods", permissions=discord.Permissions(ban_members=True))

    alice = guild.add_member(simcord_env.create_user("alice"), roles=[mods])
    await simcord_env.settle()  # let the bot finish reacting to the join

    assert welcome.last_message.content == f"Welcome {alice.mention}!"


# --8<-- [end:builders]
# --8<-- [start:actor-limits]
async def test_actors_can_only_do_what_a_user_could(simcord_env):
    guild = simcord_env.create_guild()
    hidden = guild.create_text_channel(
        "staff",
        overwrites={guild.default_role: discord.PermissionOverwrite(view_channel=False)},
    )
    general = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    with pytest.raises(simcord.BackendError) as refused:
        await alice.send(hidden, "!secret")
    assert refused.value.code == 50001  # Missing Access

    with pytest.raises(simcord.SetupError):
        await alice.slash(general, "nonexistent")


# --8<-- [end:actor-limits]
