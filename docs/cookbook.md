---
title: "Recipes"
description: "Copy-paste SimCord recipes for testing discord.py bots: prefix commands, slash commands with permissions, button confirm flows, modals, autocomplete, cooldowns, view timeouts, error paths and event listeners."
---

# Recipes

Ready-made patterns for the tests you'll actually write. Each assumes the
[`simcord_env` fixture](guides/fixtures.md) and a guild/channel/member set up at the top —
adapt the command and assertion names to your bot.

## A prefix command replies

```python
async def test_ping(simcord_env):
    channel = simcord_env.create_guild().create_text_channel("general")
    alice = simcord_env.guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!ping")

    assert channel.last_message.content == "Pong!"
```

## A slash command, allowed and denied

```python
import discord

async def test_ban_permission_gate(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("mod")
    mods = guild.create_role("Mods", permissions=discord.Permissions(ban_members=True))
    mod = guild.add_member(simcord_env.create_user("mod"), roles=[mods])
    rando = guild.add_member(simcord_env.create_user("rando"))
    target = guild.add_member(simcord_env.create_user("spammer"))

    denied = await rando.slash(channel, "ban", user=target)
    assert denied.response.content == "You can't do that."
    assert guild.get_ban(target) is None

    allowed = await mod.slash(channel, "ban", user=target, reason="spam")
    assert allowed.ephemeral
    assert guild.get_ban(target) is not None
```

## A confirm/cancel button flow

```python
async def test_confirm_flow(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    started = await alice.slash(channel, "delete-data")
    prompt = started.response.message

    confirmed = await alice.click(prompt, label="Confirm")
    assert confirmed.response.content == "Deleted."
```

## Only the invoker can click an ephemeral component

```python
import pytest
import simcord

async def test_other_user_cannot_click(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    bob = guild.add_member(simcord_env.create_user("bob"))

    started = await alice.slash(channel, "private-menu")   # responds ephemerally
    prompt = started.response.message

    with pytest.raises(simcord.SetupError):
        await bob.click(prompt, label="Confirm")           # not bob's message
```

## A command waits for its own prompt

A command that sends a button prompt and then awaits the answer keeps running after
its response. `alice.slash()` returns once that wait is recognized. A View's own
completion is recognized, so the simplest bot shape needs nothing from the test:

```python
class Consent(discord.ui.View):
    agreed = False

    @discord.ui.button(label="Agree")
    async def agree(self, interaction, button):
        await interaction.response.defer()
        self.agreed = True
        self.stop()

@bot.tree.command()
async def consent(interaction):
    view = Consent()
    await interaction.response.send_message("Store your account?", view=view, ephemeral=True)
    await view.wait()
    if view.agreed:
        await store_account(interaction.user)
```

If the bot instead awaits its own future, event or queue, SimCord cannot tell that wait
from in-flight I/O, so the actor call times out with `unknown wait`. Keep the wait
behind a function and declare it from the test. The bot code stays free of SimCord:

```python
# bot code
class ConsentScreen:
    async def wait_for_decision(self, decision):
        return await asyncio.shield(decision)

# test
async def test_consent(simcord_env, monkeypatch):
    original = bot.consent_screen.wait_for_decision
    monkeypatch.setattr(
        bot.consent_screen,
        "wait_for_decision",
        lambda *args, **kwargs: simcord_env.external_wait(
            original(*args, **kwargs), reason="member consent"
        ),
    )
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    opened = await alice.slash(channel, "consent")
    await alice.click(opened.response.message, label="Agree")   # the command resumes
```

The patched function runs inside the command's task, which is where `external_wait`
must be declared. Patch only the specific wait: other unknown waits keep timing out
with diagnostics.

## A modal collects input

```python
async def test_feedback_modal(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    shown = await alice.slash(channel, "feedback")
    submitted = await alice.submit_modal(shown, {"name": "Alice", "comment": "Nice!"})

    assert submitted.response.content == "Thanks Alice"
```

## Autocomplete offers the right choices

```python
async def test_tag_autocomplete(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    choices = await alice.autocomplete(channel, "tag", "name", "py")

    assert [c["value"] for c in choices] == ["python", "pytest"]
```

## A context-menu command acts on its target

```python
async def test_report_message(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    bob = guild.add_member(simcord_env.create_user("bob"))

    spam = await bob.send(channel, "buy followers here")

    result = await alice.context_menu(channel, "Report message", spam)   # right-click → Apps
    assert result.ephemeral
    assert "reported" in result.response.content.lower()
```

## A slash command defers, then follows up

```python
async def test_slow_command(simcord_env):
    channel = simcord_env.create_guild().create_text_channel("general")
    alice = simcord_env.guild.add_member(simcord_env.create_user("alice"))

    result = await alice.slash(channel, "report")   # defers ("thinking…"), then follows up

    assert result.deferred
    assert result.followups[-1].content == "Done!"
```

## Assert on an embed with the helper

```python
import simcord

async def test_profile_embed(simcord_env):
    channel = simcord_env.create_guild().create_text_channel("general")
    alice = simcord_env.guild.add_member(simcord_env.create_user("alice"))

    result = await alice.slash(channel, "profile")

    # assert_responded prints what the bot actually did on failure.
    simcord.assert_responded(result, embed_title="alice's profile")
```

## A cooldown blocks, then resets

```python
async def test_daily_cooldown(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!daily")
    await alice.send(channel, "!daily")
    assert "wait" in channel.last_message.content.lower()

    await simcord_env.advance_time(60 * 60 * 24)   # a day, instantly
    await alice.send(channel, "!daily")
    assert "claimed" in channel.last_message.content.lower()
```

## A view times out

```python
async def test_offer_expires(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.slash(channel, "offer")            # posts a View(timeout=60)
    await simcord_env.advance_time(60)
    assert "expired" in channel.last_message.content
```

## An entity select picks members

```python
async def test_assign_select(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    bob = guild.add_member(simcord_env.create_user("bob"))

    result = await alice.slash(channel, "assign")   # posts a UserSelect
    picked = await alice.select(result.response.message, [alice, bob], custom_id="who")
    assert picked.response.content == "Picked alice, bob"
```

## A persistent view survives a restart

```python
async def test_panel_survives_restart(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    result = await alice.slash(channel, "panel")    # posts a persistent View
    panel = result.response.message

    await simcord_env.restart_bot(create_bot())     # a fresh bot instance

    clicked = await alice.click(panel, custom_id="persistent:ping")
    assert clicked.response.content == "pong"
```

## The bot survives an API outage

```python
async def test_handles_send_failure(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    simcord_env.inject_error("POST", f"/channels/{channel.id}/messages", status=500, times=5)
    await alice.send(channel, "!report")

    await simcord_env.advance_time(25)  # exhaust discord.py's five attempts
    assert simcord_env.errors == []
    assert channel.last_message.content == "Report unavailable; try again later."
```

Use five failures so discord.py reaches your bot's error handler. With one failure, the retry succeeds.

## A welcome listener fires on join

```python
async def test_welcome_message(simcord_env):
    guild = simcord_env.create_guild()
    welcome = guild.create_text_channel("welcome")

    newbie = guild.add_member(simcord_env.create_user("newbie"))   # fires on_member_join

    assert newbie.mention in welcome.last_message.content
```

## Assert the bot sent exactly one message

```python
async def test_no_double_post(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!announce")

    posts = [
        entry
        for entry in simcord_env.http_requests
        if entry.method == "POST" and "/messages" in entry.path
    ]
    assert len(posts) == 1
```

## Reaction roles

```python
async def test_reaction_role(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("roles")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!rolepanel")        # bot posts the panel
    panel = channel.last_message

    await alice.react(panel, "🎮")
    assert any(r.name == "Gamer" for r in alice.member.roles)
```

## Preview a component message and capture a screenshot

```python
async def test_panel_preview(simcord_env):
    channel = simcord_env.create_guild().create_text_channel("roles")
    alice = simcord_env.guild.add_member(simcord_env.create_user("alice"))
    await alice.slash(channel, "panel")

    async with simcord_env.preview(channel, viewers=[alice]) as preview:
        capture = await preview.screenshot("panel.png")
        assert capture.complete and capture.ready
        snapshot = await preview.snapshot()
        target = snapshot["messages"].get(snapshot["targetId"])
        assert target is not None
```

Reach for a preview when assertions alone aren't enough: the screenshot verifies what a user would
actually see, and `snapshot()` returns the structured projection for agent or text-only checks. It
requires the `simcord[preview]` extra (plus `simcord[screenshot]` and Chromium for `screenshot()`);
see the [preview guide](guides/preview.md) for lifecycle, viewer access, and resource limits.

## See also

- [Messages](guides/messages.md) · [Slash commands](guides/interactions.md) ·
  [Components & modals](guides/components.md)
- [Permissions](guides/permissions.md) · [Time control](guides/time-control.md) ·
  [Errors & diagnostics](guides/diagnostics.md)
