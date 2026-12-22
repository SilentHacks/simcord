import discord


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
    assert channel.history() == []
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
    import pytest
    from discord.http import Route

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
    with pytest.raises(discord.HTTPException) as bad_trigger:
        await env.bot.http.request(
            Route("POST", url),
            json={
                "name": "Bad Trigger Timeout",
                "event_type": 1,
                "trigger_type": 4,
                "trigger_metadata": {"presets": [1]},
                "actions": [{"type": 3, "metadata": {"duration_seconds": 60}}],
            },
        )
    assert bad_trigger.value.status == 400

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
