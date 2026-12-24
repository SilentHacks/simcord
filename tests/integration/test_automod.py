import datetime

import discord
import pytest
from discord.ext import commands
from discord.http import Route

import simcord


def _rule_kwargs(keywords):
    return dict(
        name="No badwords",
        event_type=discord.AutoModRuleEventType.message_send,
        trigger=discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.keyword, keyword_filter=keywords),
        actions=[discord.AutoModRuleAction(custom_message="blocked")],
        enabled=True,
    )


def _keyword_rule_kwargs():
    return _rule_kwargs(["badword"])


async def test_rule_crud(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    rule = await guild.create_automod_rule(**_keyword_rule_kwargs())
    await env.settle()

    assert "AUTO_MODERATION_RULE_CREATE" in env.transcript()
    assert rule.id in env.backend.get_guild(env.guild.id).auto_mod_rules

    fetched = await guild.fetch_automod_rules()
    assert [r.name for r in fetched] == ["No badwords"]

    await rule.delete()
    await env.settle()
    assert rule.id not in env.backend.get_guild(env.guild.id).auto_mod_rules


async def test_rule_fetch_single_and_edit(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    role = await guild.create_role(name="Exempt")
    rule = await guild.create_automod_rule(**_keyword_rule_kwargs())
    await env.settle()

    # GET a single rule by id.
    fetched = await guild.fetch_automod_rule(rule.id)
    assert fetched.id == rule.id
    assert fetched.name == "No badwords"

    # PATCH it, including the exempt role/channel lists (coerced to int ids).
    await rule.edit(
        name="Renamed",
        enabled=False,
        exempt_roles=[role],
        exempt_channels=[guild.get_channel(channel.id)],
    )
    await env.settle()

    backend_rule = env.backend.get_auto_mod_rule(env.guild.id, rule.id)
    assert backend_rule.name == "Renamed"
    assert backend_rule.enabled is False
    assert role.id in backend_rule.exempt_roles
    assert channel.id in backend_rule.exempt_channels


async def test_keyword_rule_blocks_message(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_keyword_rule_kwargs())
    await env.settle()

    await alice.send(channel, "this contains a badword!")
    await env.settle()

    # The message was blocked: it appears nowhere, and an execution event fired.
    assert channel.history() == []
    assert "AUTO_MODERATION_ACTION_EXECUTION" in env.transcript()


async def test_unhashable_keyword_rule_blocks_message(env, channel, alice):
    class UnhashableKeyword(str):
        __hash__ = None

    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_rule_kwargs([UnhashableKeyword("badword")]))
    await env.settle()

    await alice.send(channel, "a clean message")
    await alice.send(channel, "this contains a BADWORD!")
    await env.settle()

    assert len(channel.history()) == 1
    assert channel.history()[0].content == "a clean message"
    assert "AUTO_MODERATION_ACTION_EXECUTION" in env.transcript()


async def test_clean_message_passes(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_keyword_rule_kwargs())
    await env.settle()

    await alice.send(channel, "a perfectly fine message")
    await env.settle()
    assert len(channel.history()) == 1


async def test_bare_keyword_matches_whole_word_only(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_rule_kwargs(["spam"]))
    await env.settle()

    await alice.send(channel, "delicious spammer recipe")  # substring, not a whole word
    await env.settle()
    assert len(channel.history()) == 1  # not blocked

    await alice.send(channel, "this is spam")  # whole word: blocked
    await env.settle()
    assert len(channel.history()) == 1  # history unchanged — second message dropped


async def test_wildcard_keyword_matches_substring(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_rule_kwargs(["*spam*"]))
    await env.settle()

    await alice.send(channel, "delicious spammer recipe")  # substring match via wildcard
    await env.settle()
    assert channel.history() == []


def _mention_spam_rule_kwargs(limit):
    return dict(
        name="No mention spam",
        event_type=discord.AutoModRuleEventType.message_send,
        trigger=discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.mention_spam, mention_limit=limit),
        actions=[discord.AutoModRuleAction(custom_message="blocked")],
        enabled=True,
    )


async def test_mention_spam_blocks_over_limit(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_mention_spam_rule_kwargs(2))
    await env.settle()

    bob = env.guild.add_member(env.create_user("bob"))
    carol = env.guild.add_member(env.create_user("carol"))
    await alice.send(channel, f"{alice.mention} {bob.mention} {carol.mention} look here")
    await env.settle()

    assert channel.history() == []
    assert "AUTO_MODERATION_ACTION_EXECUTION" in env.transcript()


async def test_mention_spam_allows_under_limit(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_mention_spam_rule_kwargs(3))
    await env.settle()

    bob = env.guild.add_member(env.create_user("bob"))
    await alice.send(channel, f"hi {alice.mention} {bob.mention}")
    await env.settle()

    assert len(channel.history()) == 1


async def test_mention_spam_counts_unique_mentions(env, channel, alice):
    # Discord's mention_total_limit counts unique mentions, so spamming the same
    # user repeatedly stays under a limit of 2.
    guild = env.bot.get_guild(env.guild.id)
    await guild.create_automod_rule(**_mention_spam_rule_kwargs(2))
    await env.settle()

    await alice.send(channel, f"{alice.mention} {alice.mention} {alice.mention}")
    await env.settle()

    assert len(channel.history()) == 1


async def test_sdk_trigger_inputs_and_responses_are_detached(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    keywords = ["original"]
    kwargs = _rule_kwargs(keywords)
    rule = await guild.create_automod_rule(**kwargs)
    keywords[:] = ["submitted"]
    kwargs["trigger"].keyword_filter.append("trigger")
    rule.trigger.keyword_filter[:] = ["returned"]

    fetched = await guild.fetch_automod_rule(rule.id)
    listed = (await guild.fetch_automod_rules())[0]
    fetched.trigger.keyword_filter[:] = ["fetched"]
    assert listed.trigger.keyword_filter == ["original"]
    listed.trigger.keyword_filter[:] = ["listed"]
    assert (await guild.fetch_automod_rule(rule.id)).trigger.keyword_filter == ["original"]

    await alice.send(channel, "original")
    assert channel.history() == []
    await alice.send(channel, "submitted returned fetched listed trigger")
    assert len(channel.history()) == 1

    replacement = ["replacement"]
    trigger = discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.keyword, keyword_filter=replacement)
    edited = await rule.edit(trigger=trigger)
    replacement[:] = ["edited input"]
    trigger.keyword_filter.append("edited trigger")
    edited.trigger.keyword_filter[:] = ["edited response"]
    assert (await guild.fetch_automod_rule(rule.id)).trigger.keyword_filter == ["replacement"]
    await alice.send(channel, "replacement")
    assert len(channel.history()) == 1
    await alice.send(channel, "original")
    assert len(channel.history()) == 2
    await env.settle()
    assert "AUTO_MODERATION_RULE_UPDATE" in env.transcript()


async def test_all_matching_rules_emit_actions_in_filter_order(env, channel, alice):
    guild = env.bot.get_guild(env.guild.id)
    kwargs = _rule_kwargs(["later", "earlier"])
    kwargs["actions"].append(discord.AutoModRuleAction(channel_id=channel.id))
    first = await guild.create_automod_rule(**kwargs)
    second = await guild.create_automod_rule(**_rule_kwargs(["earlier"]))
    await alice.send(channel, "earlier then later")
    await env.settle()
    # The message was blocked; the alert action logged it to this channel.
    assert [item.type for item in channel.history()] == [discord.MessageType.auto_moderation_action]
    executions = [
        payload
        for kind, event, payload in env.backend.transcript
        if kind == "GATEWAY" and event == "AUTO_MODERATION_ACTION_EXECUTION"
    ]
    assert [(p["rule_id"], p["matched_keyword"], p["action"]["type"]) for p in executions] == [
        (str(first.id), "later", 1),
        (str(first.id), "later", 2),
        (str(second.id), "earlier", 1),
    ]


async def test_automod_rule_default_disabled_and_timeout_requires_moderate_members(env):
    """S55: rules default to enabled=False and TIMEOUT actions require MODERATE_MEMBERS."""
    guild_id = env.guild.id
    url = f"/guilds/{guild_id}/auto-moderation/rules"
    created = await env.bot.http.request(
        Route("POST", url),
        json={
            "name": "Default Disabled",
            "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"keyword_filter": ["spam"]},
            "actions": [{"type": 1}],
        },
    )
    assert created["enabled"] is False

    # TIMEOUT action requires moderate_members on both create and edit.
    mask = ~discord.Permissions(moderate_members=True).value
    for role in env.backend.get_guild(guild_id).roles.values():
        role.permissions &= mask

    with pytest.raises(discord.Forbidden) as exc:
        await env.bot.http.request(
            Route("POST", url),
            json={
                "name": "No Mod Perms",
                "event_type": 1,
                "trigger_type": 1,
                "trigger_metadata": {"keyword_filter": ["spam"]},
                "actions": [{"type": 3, "metadata": {"duration_seconds": 60}}],
                "enabled": True,
            },
        )
    assert exc.value.code == 50013
    assert len(env.backend.get_guild(guild_id).auto_mod_rules) == 1

    with pytest.raises(discord.Forbidden) as exc:
        await env.bot.http.request(
            Route("PATCH", f"{url}/{created['id']}"),
            json={"actions": [{"type": 3, "metadata": {"duration_seconds": 60}}]},
        )
    assert exc.value.code == 50013
    assert env.backend.get_auto_mod_rule(guild_id, int(created["id"])).actions == [{"type": 1}]

    # Granting moderate_members allows creating and editing a TIMEOUT rule (for KEYWORD/MENTION_SPAM).
    mod = env.guild.create_role("Mod", permissions=discord.Permissions(moderate_members=True))
    env.backend.edit_member(
        guild_id,
        env.bot.user.id,
        {"role_ids": [*env.backend.get_guild(guild_id).members[env.bot.user.id].role_ids, mod.id]},
    )
    timed = await env.bot.http.request(
        Route("POST", url),
        json={
            "name": "Timeout Rule",
            "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"keyword_filter": ["spam"]},
            "actions": [{"type": 3, "metadata": {"duration_seconds": 60}}],
        },
    )
    assert timed["enabled"] is False and timed["actions"][0]["type"] == 3


async def _alert_run(*, content_intent, block):
    """Trip a rule that alerts, and return what the bot's listeners saw."""
    intents = discord.Intents.default()
    intents.message_content = content_intent
    bot = commands.Bot(command_prefix="!", intents=intents)
    seen = []

    @bot.listen()
    async def on_message(message):
        seen.append(message)

    @bot.listen()
    async def on_automod_action(execution):
        seen.append(execution)

    async with simcord.run(bot) as env:
        guild = env.create_guild()
        room, alerts = guild.create_text_channel("room"), guild.create_text_channel("alerts")
        alice = guild.add_member(env.create_user("alice"))
        kwargs = _rule_kwargs(["spam"])
        alert = discord.AutoModRuleAction(channel_id=alerts.id)
        kwargs["actions"] = [discord.AutoModRuleAction(), alert] if block else [alert]
        await bot.get_guild(guild.id).create_automod_rule(**kwargs)
        await alice.send(room, "please buy spam")
        await env.settle()
        assert len(room.history()) == (0 if block else 1)
        (stored,) = alerts.history()
        assert (stored.type, stored.author.id) == (discord.MessageType.auto_moderation_action, alice.id)
        return seen, stored, room.last_message


async def test_alert_action_posts_to_the_alert_channel():
    seen, stored, original = await _alert_run(content_intent=True, block=False)
    alert, execution, message = seen
    (embed,) = alert.embeds
    assert (alert.id, alert.content, embed.description) == (stored.id, "", "please buy spam")
    assert {field.name: field.value for field in embed.fields} == {
        "rule_name": "No badwords",
        "channel_id": str(message.channel.id),
        "keyword": "spam",
        "keyword_matched_content": "spam",
    }
    assert (execution.content, execution.matched_content) == ("please buy spam", "spam")
    assert (execution.alert_system_message_id, execution.message_id) == (alert.id, original.id)


async def test_a_blocked_message_has_no_message_id_and_only_alerts_name_an_alert():
    seen, stored, _ = await _alert_run(content_intent=True, block=True)
    blocked, alert, execution = seen
    assert (blocked.action.type, blocked.alert_system_message_id, blocked.message_id) == (
        discord.AutoModRuleActionType.block_message,
        None,
        None,
    )
    assert (alert.id, execution.alert_system_message_id, execution.message_id) == (stored.id, stored.id, None)


async def test_alerts_hide_user_text_without_message_content():
    seen, stored, _ = await _alert_run(content_intent=False, block=True)
    _, alert, execution = seen
    assert (alert.id, alert.embeds) == (stored.id, [])
    assert not execution.content and execution.matched_content is None
    assert execution.matched_keyword == "spam"


async def test_alert_action_needs_an_existing_channel(env, channel):
    guild = env.bot.get_guild(env.guild.id)
    elsewhere = env.create_guild("Other").create_text_channel("alerts")
    category = env.guild.create_category("Staff")
    forum = env.guild.create_forum_channel("reports")
    for channel_id in (999, elsewhere.id, category.id, forum.id):
        kwargs = _rule_kwargs(["spam"])
        kwargs["actions"] = [discord.AutoModRuleAction(channel_id=channel_id)]
        with pytest.raises(discord.HTTPException) as caught:
            await guild.create_automod_rule(**kwargs)
        assert caught.value.code == 50035
    assert await guild.fetch_automod_rules() == []


async def _rule(env, *, actions=None, enabled=True, **trigger):
    trigger.setdefault("type", discord.AutoModRuleTriggerType.keyword)
    return await env.bot.get_guild(env.guild.id).create_automod_rule(
        name="Rule",
        event_type=discord.AutoModRuleEventType.message_send,
        trigger=discord.AutoModTrigger(**trigger),
        actions=actions or [discord.AutoModRuleAction()],
        enabled=enabled,
    )


def _executions(env):
    return [
        payload
        for kind, event, payload in env.backend.transcript
        if kind == "GATEWAY" and event == "AUTO_MODERATION_ACTION_EXECUTION"
    ]


async def test_regex_patterns_block_matching_messages(env, channel, alice):
    pattern = r"^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$"
    await _rule(env, regex_patterns=[pattern, "(b|c)at"])
    for text in ("10.0.0.1", "wildcat"):
        await alice.send(channel, text)
    assert channel.history() == []
    assert [(p["matched_keyword"], p["matched_content"]) for p in _executions(env)] == [
        (pattern, "10.0.0.1"),
        ("(b|c)at", "cat"),
    ]
    for text in ("server 10.0.0.1", "10.0.0.1\n", "CAT"):
        await alice.send(channel, text)
    assert len(channel.history()) == 3


async def test_allow_list_only_excuses_the_text_it_covers(env, channel, alice):
    await _rule(env, keyword_filter=["*cat*"], regex_patterns=["dog+"], allow_list=["concatenate", "hot*"])
    for text in ("Concatenate these", "a hotdog stand"):
        await alice.send(channel, text)
    assert [m.content for m in channel.history()] == ["Concatenate these", "a hotdog stand"]
    for text in ("concatenate the cat", "a dog", "concatenated"):
        await alice.send(channel, text)
    assert len(channel.history()) == 2


async def test_timeout_action_times_the_member_out(env, channel, alice):
    updates = []

    @env.bot.listen()
    async def on_member_update(before, after):
        updates.append((before.is_timed_out(), after.timed_out_until))

    minute = datetime.timedelta(seconds=60)
    await _rule(env, keyword_filter=["spam"], actions=[discord.AutoModRuleAction(duration=minute)])
    sent = await alice.send(channel, "spam")
    await env.settle()
    # The rule has no block action, so the message stays.
    assert channel.last_message.id == sent.id
    assert updates == [(False, env.now() + minute)]
    assert _executions(env)[0]["action"] == {"type": 3, "metadata": {"duration_seconds": 60}}
    with pytest.raises(simcord.BackendError):
        await alice.send(channel, "hello")
    await env.advance_time(61)
    await alice.send(channel, "hello")


async def test_timeout_action_leaves_administrators_alone(env, channel):
    role = env.guild.create_role("Admin", permissions=discord.Permissions(administrator=True))
    admin = env.guild.add_member(env.create_user("admin"), roles=[role])
    action = discord.AutoModRuleAction(duration=datetime.timedelta(seconds=60))
    await _rule(env, keyword_filter=["spam"], actions=[action])
    await admin.send(channel, "spam")
    await admin.send(channel, "still here")
    assert env.backend.get_member(env.guild.id, admin.id).timed_out_until is None


async def test_edits_are_checked_like_sends(env, channel, alice):
    # auto-moderation.mdx: MESSAGE_SEND is "when a member sends or edits a message".
    await _rule(env, keyword_filter=["spam"])
    message = await alice.send(channel, "hello")
    env.backend.transcript.clear()
    await alice.edit(message, "spam")
    (stored,) = channel.history()
    assert (stored.content, stored.edited_at) == ("hello", None)
    assert "MESSAGE_UPDATE" not in env.transcript()
    (execution,) = _executions(env)
    assert execution["content"] == "spam" and "message_id" not in execution
    await alice.edit(message, "goodbye")
    assert channel.last_message.content == "goodbye"
    # The bot's own messages are never checked.
    own = await env.bot.get_channel(channel.id).send("hello")
    await own.edit(content="spam")
    assert channel.last_message.content == "spam"


async def test_hiding_embeds_on_a_flagged_message_does_not_check_it_again(env, channel, alice):
    message = await alice.send(channel, "spam")
    await _rule(env, keyword_filter=["spam"])
    env.backend.transcript.clear()
    await (await env.bot.get_channel(channel.id).fetch_message(message.id)).edit(suppress=True)
    await env.settle()
    assert _executions(env) == []
    assert channel.last_message.flags.suppress_embeds


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"trigger_type": 3}, "trigger_type"),
        ({"trigger_type": 4, "trigger_metadata": {"presets": [1]}}, "trigger_type"),
        ({"trigger_type": 6, "event_type": 1}, "trigger_type"),
        ({"event_type": 2}, "event_type"),
        ({"actions": [{"type": 4}]}, "type"),
        ({"trigger_metadata": {"presets": [1]}}, "presets"),
        ({"trigger_metadata": {"regex_patterns": ["ok", r"\p{Greek}"]}}, "regex_patterns"),
    ],
)
async def test_rules_that_cannot_be_simulated_are_refused(env, changes, field):
    url = f"/guilds/{env.guild.id}/auto-moderation/rules"
    body = {"name": "R", "event_type": 1, "trigger_type": 1, "actions": [{"type": 1}]}
    created = await env.bot.http.request(Route("POST", url), json=body)
    env.backend.transcript.clear()
    with pytest.raises(simcord.UnsupportedField) as caught:
        await env.bot.http.request(Route("POST", url), json={**body, **changes})
    assert caught.value.fields == [field]
    with pytest.raises(simcord.UnsupportedField) as caught:
        await env.bot.http.request(Route("PATCH", f"{url}/{created['id']}"), json=changes)
    assert caught.value.fields == [field]
    assert await env.bot.http.request(Route("GET", url)) == [created]
    assert not [row for row in env.backend.transcript if row[0] == "GATEWAY"]


@pytest.mark.parametrize(
    ("field", "at_limit", "past_limit"),
    [
        ("keyword_filter", ["a" * 60] * 1000, ["a"] * 1001),
        ("keyword_filter", ["a" * 60], ["a" * 61]),
        ("regex_patterns", ["a" * 260] * 10, ["a"] * 11),
        ("regex_patterns", ["a"], ["a" * 261]),
        ("allow_list", ["a" * 60] * 100, ["a"] * 101),
        ("allow_list", ["a"], ["a" * 61]),
        ("regex_patterns", ["a(b)c"], ["a(?=b)"]),
    ],
)
async def test_trigger_metadata_limits(env, field, at_limit, past_limit):
    guild = env.bot.get_guild(env.guild.id)
    rule = await _rule(env, **{field: at_limit})
    for attempt in (_rule(env, **{field: past_limit}), rule.edit(trigger=_trigger(**{field: past_limit}))):
        with pytest.raises(discord.HTTPException) as caught:
            await attempt
        assert caught.value.code == 50035
    (stored,) = await guild.fetch_automod_rules()
    assert getattr(stored.trigger, field) == at_limit


def _trigger(**metadata):
    return discord.AutoModTrigger(type=discord.AutoModRuleTriggerType.keyword, **metadata)


async def test_rule_limits(env):
    guild = env.bot.get_guild(env.guild.id)
    spam = discord.AutoModRuleTriggerType.mention_spam
    for _ in range(6):
        await _rule(env, keyword_filter=["spam"])
    await _rule(env, type=spam, mention_limit=5)
    snowflakes = [discord.Object(n) for n in range(1, 52)]
    rule = (await guild.fetch_automod_rules())[0]
    await rule.edit(exempt_roles=snowflakes[:20], exempt_channels=snowflakes[:50])
    for attempt in (
        _rule(env, keyword_filter=["spam"]),
        _rule(env, type=spam, mention_limit=5),
        rule.edit(exempt_roles=snowflakes[:21]),
        rule.edit(exempt_channels=snowflakes),
        rule.edit(actions=[discord.AutoModRuleAction(custom_message="a" * 151)]),
    ):
        with pytest.raises(discord.HTTPException) as caught:
            await attempt
        assert caught.value.code == 50035
    assert len(await guild.fetch_automod_rules()) == 7
