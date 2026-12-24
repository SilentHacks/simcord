---
title: "Cookbook: common discord.py test recipes"
description: "Find the SimCord recipe for a common discord.py test: commands, buttons, modals, permissions, cooldowns, timeouts, restarts, API failures and prompts a command waits on."
---

# Cookbook

Find the test you want to write. Most recipes live in the guide that explains them; the
few that don't fit one guide are below.

| To test | See |
| --- | --- |
| A prefix command replies | [Quickstart](quickstart.md#test-the-prefix-command) |
| A slash command with options | [Slash commands](guides/testing-slash-commands.md#run-a-slash-command) |
| Autocomplete choices | [Slash commands](guides/testing-slash-commands.md#autocomplete) |
| A context menu command | [Slash commands](guides/testing-slash-commands.md#context-menus) |
| Who can run a command | [Permissions](guides/permissions.md#give-users-permissions) |
| A deferred reply and followups | [Interactions](guides/interactions.md#deferred-replies) |
| A button, select menu or modal | [Components](guides/components.md) |
| A view timing out | [Components](guides/components.md#view-timeouts) |
| A persistent view after a restart | [Components](guides/components.md#persistent-views-and-restarts) |
| A cooldown | [Time control](guides/time-control.md) |
| A welcome message on join | [How SimCord works](concepts.md#builders-arrange-the-world) |
| Reaction roles | [Threads, reactions and DMs](guides/threads-reactions-dms.md#reactions) |
| An embed or attachment | [Messages](guides/messages.md#attachments-and-embeds) |
| The bot sent exactly one message | [Why a test failed](guides/diagnostics.md#every-request-the-bot-made) |
| A premium command | [Premium features](guides/monetization.md) |
| How a message looks | [Preview](guides/preview.md) |

??? example "The bot used below"

    ```python
    --8<-- "examples/docs/test_cookbook.py:prompt-bot"
    ```

## A command waits for its own prompt

A command can send a prompt and wait for the answer. The actor call returns once the
command is waiting, and the answer lets it carry on. Waiting on a View needs nothing
special:

```python
--8<-- "examples/docs/test_cookbook.py:view-wait"
```

If the command waits on its own future, event or queue instead, SimCord can't tell that
from a bot that's stuck, so the call times out with `unknown wait`. Keep the wait behind a
function and wrap it in [`external_wait`](guides/diagnostics.md#declaring-a-wait) from the
test, so the bot's code doesn't depend on SimCord:

```python
--8<-- "examples/docs/test_cookbook.py:own-wait"
```

The patched function runs inside the command's task, which is where `external_wait` has
to be called. Wrap only that one wait, so other stuck waits still fail the test.

## Only the user who ran a command can click its ephemeral prompt

```python
--8<-- "examples/docs/test_cookbook.py:ephemeral-click"
```

## The bot copes when Discord is down

Five failures use up discord.py's retries, so the bot's own fallback runs. With fewer,
a retry succeeds:

```python
--8<-- "examples/docs/test_cookbook.py:outage"
```

See [make Discord fail](guides/diagnostics.md#make-discord-fail) for the options.
