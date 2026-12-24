---
title: "Test discord.py interaction responses: deferred replies, followups and ephemeral messages"
description: "Test how a discord.py bot answers interactions with SimCord: deferred replies, followups, edits, ephemeral messages, the three-second deadline and token expiry."
---

# Responding to interactions

Slash commands, context menus, buttons, selects and modals all reach your bot as
interactions. This guide shows how to check the bot's answer: the reply, a deferred
reply, followups and ephemeral messages. It also covers the errors Discord returns when
a bot answers too late or twice. For running the commands themselves, see
[Slash and context-menu commands](testing-slash-commands.md).

The examples use this bot:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_interactions.py:bot"
    ```

## What the bot sent

Every interaction method returns an [`InteractionResult`](../api.md#simcord.InteractionResult):

| Attribute | Meaning |
| --- | --- |
| `acknowledged` | The bot answered at all. |
| `deferred` | The bot deferred and hasn't finished: the reply still shows "thinking", or a component update was deferred. |
| `ephemeral` | The reply is visible only to the user. |
| `response` | The reply, a [`ResponseMessage`](../api.md#simcord.ResponseMessage) with `content`, `embeds`, `components`, `attachments`, `ephemeral`, and `message` (the full `discord.Message`). `None` if there is no reply or it was deleted. |
| `followups` | Messages sent later with `interaction.followup.send`. |
| `modal` | The modal the bot opened, if any. See [modals](components.md#modals). |
| `autocomplete_choices` | The choices, for autocomplete. |

The result stays current. If the bot edits its reply or sends a followup later, reading
the attribute again shows the change. Each read returns a fresh copy, so changing that
copy doesn't change anything in the simulated Discord.

## Deferred replies

When the bot calls `defer(thinking=True)`, Discord shows "thinking" and the bot finishes
the reply later:

```python
--8<-- "examples/docs/test_interactions.py:defer"
```

Finishing with `edit_original_response` doesn't create a second message: the completed
reply is `result.response`, not a followup. Discord also lets the first
`followup.send` after a thinking defer complete the reply, and SimCord does the same. The
reply keeps the visibility chosen when deferring, so a later `ephemeral=` can't make a
public reply private or the reverse. If the reply might contain something private, defer
with `ephemeral=True`.

For a button or select, `defer()` without `thinking=True` means "I'll update the
message". The clicked message stays the reply, and a later followup is a separate message.

## Followups

After the reply, `interaction.followup.send` adds independent messages, each with its own
visibility:

```python
--8<-- "examples/docs/test_interactions.py:followups"
```

## Ephemeral messages

An ephemeral message is visible only to the user who triggered it. `channel.history()`
leaves ephemeral messages out. Pass `viewer=` to see the channel as one user sees it:

```python
--8<-- "examples/docs/test_interactions.py:ephemeral"
```

Nobody else can click buttons on an ephemeral message. Trying raises `SetupError`.

## Errors from answering wrongly

Discord limits how and when a bot can answer. SimCord returns the same errors, which
reach your bot as discord.py exceptions:

| What the bot did | Error |
| --- | --- |
| Answered a second time through the same `Interaction` | discord.py raises `InteractionResponded` before sending anything. |
| Answered a second time by another route | `HTTPException` 400, code 40060 (already acknowledged) |
| Didn't answer or defer within 3 seconds | `NotFound`, code 10062 (Unknown Interaction) |
| Edited or followed up more than 15 minutes later | `NotFound`, code 10015 (Unknown Webhook) |
| Edited or fetched a reply that was deleted | `NotFound`, code 10008 (Unknown Message) |

The time limits use SimCord's clock, so test them with
[`env.advance_time`](time-control.md) rather than by waiting:

```python
--8<-- "examples/docs/test_interactions.py:expiry"
```

Because errors in the bot fail the test, a test that expects one must say so with
[`assert_error`](diagnostics.md#assertions):

```python
--8<-- "examples/docs/test_interactions.py:twice"
```

If the bot's answer itself fails, for example with a 400 for an embed that is too large,
the interaction isn't used up. A corrected answer can still succeed.

## Things to know

- discord.py keeps the message `interaction.original_response()` returns. To see a later
  edit, fetch it again with `interaction.followup.fetch_message(original.id)`.
- Deleting the reply sets `result.response` to `None`. Later edits of it fail with 10008,
  but new followups still work.
- `interaction.response.require_premium()` raises `UnsupportedField`. Use a
  [premium button](monetization.md#premium-buttons) instead, which is what Discord
  recommends.
- If a callback waits for input that SimCord doesn't recognise, the interaction method
  times out. See [A command waits for its own prompt](../cookbook.md#a-command-waits-for-its-own-prompt).
