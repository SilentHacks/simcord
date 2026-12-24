"""Intent simulation end-to-end: gating, content censoring, chunking, 4014."""

import discord
import pytest
from discord.ext import commands

import simcord


def make_bot(**intent_overrides):
    intents = discord.Intents.default()  # privileged intents all off, like real life
    for name, value in intent_overrides.items():
        setattr(intents, name, value)
    return commands.Bot(command_prefix="!", intents=intents)


# ---------------------------------------------------------- message_content


async def test_prefix_commands_fail_without_message_content():
    """The classic production bug: prefix bot with Intents.default() is deaf."""
    bot = make_bot()
    seen: list[discord.Message] = []

    @bot.listen("on_message")
    async def capture(message):
        seen.append(message)

    @bot.command()
    async def ping(ctx):
        await ctx.send("Pong!")

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        await alice.send(channel, "!ping")

        # The event arrived, but with censored content — so the command never ran.
        from_alice = [m for m in seen if m.author.id == alice.id]
        assert from_alice and from_alice[0].content == ""
        contents = [m.content for m in channel.history()]
        assert contents == ["!ping"]  # no "Pong!" reply
        assert "CENSORED" in env.transcript()


async def test_message_content_intent_reveals_content():
    bot = make_bot(message_content=True)

    @bot.command()
    async def ping(ctx):
        await ctx.send("Pong!")

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        await alice.send(channel, "!ping")
        assert channel.last_message.content == "Pong!"


async def test_censoring_exemptions_dm_and_mention():
    bot = make_bot()
    seen: list[discord.Message] = []

    @bot.listen("on_message")
    async def capture(message):
        seen.append(message)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))

        await alice.user.send_dm("dm secret")
        assert seen[-1].content == "dm secret"

        await alice.send(channel, f"hey <@{env.bot.user.id}> look")
        assert env.bot.user.mentioned_in(seen[-1])
        assert seen[-1].content == f"hey <@{env.bot.user.id}> look"


async def test_callback_edit_preserves_regular_bot_source_reply_exemption(env, channel, alice):
    from simcord import intents as intent_rules
    from simcord.backend import serializers

    class EditView(discord.ui.View):
        @discord.ui.button(label="Edit", custom_id="edit-source")
        async def edit_source(self, interaction, button):
            await interaction.response.edit_message(content="edited regular source")

    source = await env.bot.get_channel(channel.id).send("regular source", view=EditView())
    await alice.click(source, custom_id="edit-source")
    stored = env.backend.get_message(channel.id, source.id)
    assert stored.content == "edited regular source"
    assert stored.interaction_metadata is None
    reply = env.backend.create_message(
        channel.id,
        alice.id,
        "pinging reply",
        reference={"channel_id": str(channel.id), "message_id": str(source.id)},
    )
    payload = dict(serializers.message_payload(env.backend, reply))
    assert not intent_rules.censor_message(payload, env.bot.user.id, backend=env.backend)
    assert payload["content"] == "pinging reply"


# ------------------------------------------------------------ event gating


async def test_member_events_dropped_without_members_intent():
    bot = make_bot()
    joins: list[discord.Member] = []

    @bot.listen("on_member_join")
    async def capture(member):
        joins.append(member)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        guild.add_member(env.create_user("alice"))
        await env.settle()
        assert joins == []
        cached = env.bot.get_guild(guild.id)
        assert len(cached.members) == 1 and cached.me is not None  # only the bot
        assert "DROPPED  GUILD_MEMBER_ADD" in env.transcript()


async def test_member_events_delivered_with_members_intent():
    bot = make_bot(members=True)
    joins: list[discord.Member] = []

    @bot.listen("on_member_join")
    async def capture(member):
        joins.append(member)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        alice = guild.add_member(env.create_user("alice"))
        await env.settle()
        assert [m.id for m in joins] == [alice.id]
        assert env.bot.get_guild(guild.id).get_member(alice.id) is not None


async def test_typing_dropped_without_typing_intent():
    bot = make_bot(typing=False)
    typed = []

    @bot.listen("on_typing")
    async def capture(channel, user, when):
        typed.append(user)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        await alice.typing(channel)
        await env.settle()
        assert typed == []
        assert "DROPPED  TYPING_START" in env.transcript()


# ------------------------------------------------------- privileged intents


async def test_unapproved_privileged_intents_raise_like_a_real_connect():
    bot = make_bot(members=True)
    with pytest.raises(discord.PrivilegedIntentsRequired):
        async with simcord.run(bot, approved_intents=discord.Intents.default()):
            pass  # pragma: no cover — start() must raise


async def test_approved_privileged_intents_connect_fine():
    bot = make_bot(members=True)
    approved = discord.Intents.default()
    approved.members = True
    async with simcord.run(bot, approved_intents=approved) as env:
        assert env.bot.user is not None


# --------------------------------------------------------- member chunking


def _readd_populated_guild(env, guild, *names):
    """Re-announce ``guild`` with extra members the client has never seen.

    Members are added without announcing (no GUILD_MEMBER_ADD), then a fresh
    GUILD_CREATE is emitted — the shape of joining an already-populated guild,
    which is what forces discord.py to chunk.
    """
    from simcord.backend import serializers

    users = [env.create_user(name) for name in names]
    for user in users:
        env.backend.add_member(guild.id, user.id)
    raw = env.backend.guilds[guild.id]
    env.backend.emit("GUILD_CREATE", serializers.guild_create_payload(env.backend, raw, joining=True))
    return users


async def test_populated_guild_create_is_chunked_with_members_intent():
    bot = make_bot(members=True)
    async with simcord.run(bot) as env:
        guild = env.create_guild()
        (alice,) = _readd_populated_guild(env, guild, "alice")
        await env.settle()
        cached = env.bot.get_guild(guild.id)
        assert cached.chunked
        assert cached.get_member(alice.id) is not None  # arrived via the chunk
        assert "GUILD_MEMBERS_CHUNK" in env.transcript()


async def test_presences_intent_inlines_members_instead_of_chunking():
    bot = make_bot(presences=True, members=True)
    async with simcord.run(bot) as env:
        guild = env.create_guild()
        (alice,) = _readd_populated_guild(env, guild, "alice")
        await env.settle()
        cached = env.bot.get_guild(guild.id)
        assert cached.chunked
        assert cached.get_member(alice.id) is not None  # inlined in GUILD_CREATE
        assert "GUILD_MEMBERS_CHUNK" not in env.transcript()


async def test_query_members_by_prefix_and_ids():
    bot = make_bot(members=True)
    async with simcord.run(bot) as env:
        guild = env.create_guild()
        alice = guild.add_member(env.create_user("alice"))
        bob = guild.add_member(env.create_user("bob"), nick="albert")
        guild.add_member(env.create_user("carol"))
        await env.settle()
        cached = env.bot.get_guild(guild.id)

        by_prefix = await cached.query_members(query="al")
        assert {m.id for m in by_prefix} == {alice.id, bob.id}  # nick matches too

        by_ids = await cached.query_members(user_ids=[alice.id])
        assert [m.id for m in by_ids] == [alice.id]


async def test_explicit_guild_chunk():
    bot = make_bot(members=True)
    async with simcord.run(bot) as env:
        guild = env.create_guild()
        alice = guild.add_member(env.create_user("alice"))
        await env.settle()
        members = await env.bot.get_guild(guild.id).chunk()
        assert alice.id in {m.id for m in members}


async def test_chunk_apis_keep_their_real_client_side_guards():
    """Without the members intent, discord.py's own guard fires — same as prod."""
    bot = make_bot()
    async with simcord.run(bot) as env:
        guild = env.create_guild()
        await env.settle()
        with pytest.raises(discord.ClientException):
            await env.bot.get_guild(guild.id).chunk()


# ----------------------------------------- self-updates, threads, permissions


def _revoke_guild_permissions(env: simcord.Env, guild_id: int, **bits: bool) -> None:
    mask = discord.Permissions(**bits).value
    for role in env.backend.get_guild(guild_id).roles.values():
        role.permissions &= ~mask


async def test_self_member_update_delivered_without_members_intent():
    """S12: current-user GUILD_MEMBER_UPDATE arrives even without the members intent."""
    bot = make_bot()
    updated_ids: list[int] = []

    @bot.listen("on_member_update")
    async def capture(before, after):
        updated_ids.append(after.id)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        alice = guild.add_member(env.create_user("alice"))
        cached_guild = bot.get_guild(guild.id)

        await cached_guild.me.edit(nick="helper")
        await env.settle()
        assert not bot.intents.members
        assert cached_guild.me.nick == "helper"
        assert updated_ids == [bot.user.id]

        # Other members' updates stay gated behind the members intent.
        env.backend.edit_member(guild.id, alice.id, {"nick": "ali"})
        await env.settle()
        assert updated_ids == [bot.user.id]
        assert "DROPPED  GUILD_MEMBER_UPDATE" in env.transcript()


async def test_thread_members_update_filters_other_users_without_members_intent():
    """S13: THREAD_MEMBERS_UPDATE omits other users without members, but keeps self."""
    bot = make_bot()
    other_joins: list[int] = []
    self_leaves: list[int] = []

    @bot.listen("on_thread_member_join")
    async def on_join(member):
        other_joins.append(member.id)

    @bot.listen("on_thread_remove")
    async def on_self_leave(thread):
        self_leaves.append(thread.id)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        thread = await bot.get_channel(channel.id).create_thread(
            name="discussion", type=discord.ChannelType.public_thread
        )

        await thread.add_user(discord.Object(alice.id))
        await env.settle()
        assert other_joins == []

        await thread.leave()
        await env.settle()
        assert self_leaves == [thread.id]

    bot_with_members = make_bot(members=True)
    member_joins: list[int] = []

    @bot_with_members.listen("on_thread_member_join")
    async def on_join_with_intent(member):
        member_joins.append(member.id)

    async with simcord.run(bot_with_members) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        thread = await bot_with_members.get_channel(channel.id).create_thread(
            name="discussion", type=discord.ChannelType.public_thread
        )
        await thread.add_user(discord.Object(alice.id))
        await env.settle()
        assert member_joins == [alice.id]


async def test_gateway_permission_gates_for_invites_audit_bans_and_automod():
    """S14: invite, audit, ban, and AutoMod events require their documented permissions."""
    bot = make_bot(invites=True, moderation=True, auto_moderation=True)
    seen: list[str] = []

    @bot.listen("on_invite_create")
    async def on_inv_create(invite):
        seen.append("invite_create")

    @bot.listen("on_invite_delete")
    async def on_inv_delete(invite):
        seen.append("invite_delete")

    @bot.listen("on_audit_log_entry_create")
    async def on_audit(entry):
        seen.append("audit")

    @bot.listen("on_member_ban")
    async def on_ban(guild, user):
        seen.append("ban")

    @bot.listen("on_automod_rule_create")
    async def on_rule(rule):
        seen.append("automod_rule")

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))
        bob = guild.add_member(env.create_user("bob"))
        cached_guild = bot.get_guild(guild.id)
        cached_channel = bot.get_channel(channel.id)

        # Revoke view_audit_log, manage_channels, ban_members, manage_guild.
        _revoke_guild_permissions(
            env,
            guild.id,
            view_audit_log=True,
            manage_channels=True,
            ban_members=True,
            manage_guild=True,
        )
        inv = await cached_channel.create_invite()
        env.backend.delete_invite(inv.code)
        await cached_guild.create_role(name="helper")
        env.backend.apply_ban(guild.id, alice.id, None)
        env.backend.create_auto_mod_rule(
            guild.id,
            bot.user.id,
            {
                "name": "Block",
                "event_type": 1,
                "trigger_type": 1,
                "trigger_metadata": {"keyword_filter": ["bad"]},
                "actions": [{"type": 1}],
                "enabled": True,
            },
        )
        await env.settle()
        assert seen == []

        # Grant view_audit_log alone: unlocks audit AND ban events (ban_members OR view_audit_log).
        auditor = guild.create_role("Auditor", permissions=discord.Permissions(view_audit_log=True))
        env.backend.edit_member(
            guild.id,
            bot.user.id,
            {"role_ids": [*env.backend.get_guild(guild.id).members[bot.user.id].role_ids, auditor.id]},
        )
        env.backend.apply_ban(guild.id, bob.id, None)
        await cached_guild.create_role(name="helper2")
        await env.settle()
        assert "ban" in seen and "audit" in seen
        assert "invite_create" not in seen and "automod_rule" not in seen


async def test_automod_execution_content_gated_by_message_content_intent():
    """S20: AUTO_MODERATION_ACTION_EXECUTION strips content and matched_content without message_content."""
    from discord.http import Route

    async def run_case(*, message_content: bool) -> list[tuple[str, str | None, str | None]]:
        bot = make_bot(message_content=message_content)
        seen: list[tuple[str, str | None, str | None]] = []

        @bot.listen("on_automod_action")
        async def capture(execution):
            seen.append((execution.content, execution.matched_content, execution.matched_keyword))

        async with simcord.run(bot) as env:
            guild = env.create_guild()
            channel = guild.create_text_channel("general")
            alice = guild.add_member(env.create_user("alice"))
            await bot.http.request(
                Route("POST", f"/guilds/{guild.id}/auto-moderation/rules"),
                json={
                    "name": "No spam",
                    "event_type": 1,
                    "trigger_type": 1,
                    "trigger_metadata": {"keyword_filter": ["spam"]},
                    "actions": [{"type": 1}],
                    "enabled": True,
                },
            )
            await alice.send(channel, "secret spam")
            await env.settle()
        return seen

    assert await run_case(message_content=False) == [("", None, "spam")]
    with_intent = await run_case(message_content=True)
    assert len(with_intent) == 1
    assert with_intent[0][0].strip() == "secret spam"
    assert with_intent[0][1:] == ("spam", "spam")


async def test_ephemeral_gateway_events_follow_dm_intent_and_strip_guild_context():
    """S01 (event half): ephemeral messages require dm_messages and omit guild/member context."""
    from types import SimpleNamespace

    from simcord.gateway import FakeGateway

    bot = make_bot(dm_messages=False)
    async with simcord.run(bot) as env:
        guild = env.create_guild()
        channel = guild.create_text_channel("general")
        alice = guild.add_member(env.create_user("alice"))

        delivered_no_dm: list[dict] = []
        gw_no_dm = FakeGateway(
            env.backend,
            SimpleNamespace(
                intents=discord.Intents(guild_messages=True, dm_messages=False),
                parsers={"MESSAGE_CREATE": delivered_no_dm.append},
            ),
        )
        ephemeral_payload = {
            "id": "1",
            "channel_id": str(channel.id),
            "guild_id": str(guild.id),
            "member": {"roles": []},
            "author": {"id": str(bot.user.id)},
            "content": "private",
            "flags": 64,
        }
        gw_no_dm.feed("MESSAGE_CREATE", ephemeral_payload)
        assert delivered_no_dm == []

        delivered_dm: list[dict] = []
        gw_dm = FakeGateway(
            env.backend,
            SimpleNamespace(
                intents=discord.Intents(dm_messages=True), parsers={"MESSAGE_CREATE": delivered_dm.append}
            ),
        )
        gw_dm.feed("MESSAGE_CREATE", ephemeral_payload)
        assert len(delivered_dm) == 1
        assert "guild_id" not in delivered_dm[0] and "member" not in delivered_dm[0]

        # Another user's ephemeral message never reaches this bot.
        other_ephemeral = {**ephemeral_payload, "author": {"id": str(alice.id)}}
        gw_dm.feed("MESSAGE_CREATE", other_ephemeral)
        assert len(delivered_dm) == 1


async def test_list_members_rest_requires_approved_members_intent():
    """S49: GET /guilds/{id}/members requires portal-approved GUILD_MEMBERS intent."""
    bot_denied = make_bot()
    async with simcord.run(bot_denied, approved_intents=discord.Intents.none()) as env:
        guild = env.create_guild()
        with pytest.raises(discord.Forbidden) as exc:
            await bot_denied.http.get_members(guild.id, limit=1, after=0)
        assert exc.value.code == 50001

    # Approved portal intent authorizes REST even when gateway identify omits members.
    approved = discord.Intents.none()
    approved.members = True
    bot_allowed = make_bot(members=False)
    async with simcord.run(bot_allowed, approved_intents=approved) as env:
        guild = env.create_guild()
        rows = await bot_allowed.http.get_members(guild.id, limit=10, after=0)
        assert str(bot_allowed.user.id) in {row["user"]["id"] for row in rows}
