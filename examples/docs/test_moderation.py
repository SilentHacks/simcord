import datetime

import discord
import pytest
from discord.ext import commands

import simcord


# --8<-- [start:bot]
def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    @bot.tree.command(description="Ban a member")
    async def ban(interaction: discord.Interaction, user: discord.Member, reason: str) -> None:
        await user.ban(reason=reason, delete_message_seconds=0)
        await interaction.response.send_message(f"Banned {user.display_name}")

    @bot.tree.command(description="Time a member out for ten minutes")
    async def mute(interaction: discord.Interaction, user: discord.Member) -> None:
        await user.timeout(datetime.timedelta(minutes=10), reason="Muted by a moderator")
        await interaction.response.send_message(f"Muted {user.display_name}")

    @bot.tree.command(description="Create a one-hour invite")
    async def invite(interaction: discord.Interaction) -> None:
        created = await interaction.channel.create_invite(max_age=3600)
        await interaction.response.send_message(created.url)

    @bot.event
    async def on_message(message: discord.Message) -> None:
        # Remove links posted by people, but leave bots and webhooks alone.
        if "http" in message.content and not message.author.bot:
            await message.delete()

    return bot


# --8<-- [end:bot]


@pytest.fixture
def simcord_bot():
    bot = create_bot()

    async def setup_hook() -> None:
        await bot.tree.sync()

    bot.setup_hook = setup_hook
    return bot


@pytest.fixture
def world(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    mods = guild.create_role("Mods", permissions=discord.Permissions(ban_members=True, moderate_members=True))
    mod = guild.add_member(simcord_env.create_user("mod"), roles=[mods])
    return guild, channel, mod


async def test_ban_is_audited(simcord_env, world):
    guild, channel, mod = world
    # --8<-- [start:audit]
    spammer = guild.add_member(simcord_env.create_user("spammer"))

    await mod.slash(channel, "ban", user=spammer, reason="spam")

    assert guild.get_ban(spammer) is not None
    bot_guild = simcord_env.bot.get_guild(guild.id)
    entries = [e async for e in bot_guild.audit_logs(action=discord.AuditLogAction.ban)]
    assert entries[0].target.id == spammer.id
    assert entries[0].reason == "spam"
    # --8<-- [end:audit]


async def test_timeout(simcord_env, world):
    guild, channel, mod = world
    # --8<-- [start:timeout]
    alice = guild.add_member(simcord_env.create_user("alice"))

    await mod.slash(channel, "mute", user=alice)

    with pytest.raises(simcord.BackendError) as refused:
        await alice.send(channel, "Can I still talk?")
    assert refused.value.code == 50013

    await simcord_env.advance_time(10 * 60)
    await alice.send(channel, "I'm back")
    # --8<-- [end:timeout]


async def test_invite_expires(simcord_env, world):
    _guild, channel, mod = world
    # --8<-- [start:invite]
    created = await mod.slash(channel, "invite")
    code = created.response.content.rsplit("/", 1)[-1]

    await simcord_env.advance_time(3600)

    with pytest.raises(discord.NotFound):
        await simcord_env.bot.fetch_invite(code)
    # --8<-- [end:invite]


async def test_message_sources(simcord_env, world):
    guild, channel, _mod = world
    # --8<-- [start:sources]
    alice = guild.add_member(simcord_env.create_user("alice"))
    other_bot = guild.add_member(simcord_env.create_user("Notifier", bot=True))
    webhook = guild.create_webhook(channel, "CI")

    await alice.send(channel, "see http://example.com")
    await other_bot.send(channel, "status: http://example.com/status")
    await webhook.send("Build log: http://example.com/build/1")

    remaining = channel.history()
    assert [m.author.name for m in remaining] == ["Notifier", "CI"]
    assert remaining[1].webhook_id == webhook.id
    # --8<-- [end:sources]


async def test_automod(simcord_env, world):
    guild, channel, _mod = world
    bot_guild = simcord_env.bot.get_guild(guild.id)
    # --8<-- [start:automod]
    await bot_guild.create_automod_rule(
        name="Block a word",
        event_type=discord.AutoModRuleEventType.message_send,
        trigger=discord.AutoModTrigger(
            type=discord.AutoModRuleTriggerType.keyword, keyword_filter=["forbidden"]
        ),
        actions=[discord.AutoModRuleAction(custom_message="That word isn't allowed here.")],
        enabled=True,
    )
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "this is forbidden")

    assert channel.history() == []
    # --8<-- [end:automod]


async def test_position_entries(simcord_env, world):
    guild, _channel, _mod = world
    bot_guild = simcord_env.bot.get_guild(guild.id)
    other = guild.create_text_channel("other")
    await bot_guild.get_channel(other.id).edit(position=0)
    # --8<-- [start:unknown-actions]
    async for entry in bot_guild.audit_logs():
        if entry.action.value in (16, 33):  # channel or role positions
            continue  # discord.py 2.7.1 can't read entry.target for these
        print(entry.action, entry.target)
    # --8<-- [end:unknown-actions]
    entries = [e async for e in bot_guild.audit_logs()]
    assert entries[0].action.value == 16
    with pytest.raises(TypeError):
        entries[0].target  # noqa: B018
