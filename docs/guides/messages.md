---
title: "Test discord.py prefix commands, messages and embeds"
description: "Test discord.py prefix commands and messages with SimCord: send as a user, run converters and checks, handle attachments, embeds, replies, forwards and polls, and check Discord's message limits."
---

# Messages, embeds and files

This guide covers prefix commands and everything around messages: what a user can send,
what the bot sends back, and the limits Discord applies. The examples use this bot:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_messages.py:bot"
    ```

The bot needs the `message_content` intent to read prefix commands, as on Discord. See
[Gateway events and intents](intents.md).

## Prefix commands

`alice.send(channel, content)` posts a message as Alice and returns it as a
`discord.Message` once the bot has handled it. Converters, checks, cooldowns and error
handlers are discord.py's own and run against the bot's real cache:

```python
--8<-- "examples/docs/test_messages.py:converter"
```

## Attachments and embeds

Pass attachments as `(filename, bytes)`. The bot can `read()` them. Embeds come back as
`discord.Embed` objects:

```python
--8<-- "examples/docs/test_messages.py:attachments"
```

[`assert_sent`](../api.md#simcord.assert_sent) checks the newest message in a channel by
`content=`, `contains=`, `embed_title=`, `component_text=` or `component_custom_id=`. If it
doesn't match, the error shows the last five messages.

## What a user can do to a message

```python
--8<-- "examples/docs/test_messages.py:verbs"
```

| Method | What it does | Needs |
| --- | --- | --- |
| `send(channel, content, reply_to=..., attachments=...)` | Posts a message | Send Messages (Send Messages in Threads in a thread) |
| `edit(message, content)` | Edits the user's own message | Being the author, or error 50005 |
| `delete(message)` | Deletes a message | Being the author, or Manage Messages |
| `forward(message, channel)` | Forwards a copy | Read access to the source, Send Messages at the destination |
| `set_pinned(message, True)` | Pins or unpins | Pin Messages |
| `react`, `unreact`, `set_reaction` | Reactions ([more](threads-reactions-dms.md#reactions)) | Add Reactions |
| `typing(channel)` | Starts typing (`on_typing`) | Send Messages |
| `send_dm(content)` | DMs the bot ([more](threads-reactions-dms.md#direct-messages)) | |

When the user lacks a permission, the method raises `BackendError` with Discord's code,
such as 50013 (Missing Permissions). See [Permissions and roles](permissions.md).

A forward stores a snapshot of the message as it was. Later edits or deletion of the
original don't change it, and forwarding doesn't ping the original author. Forwarding a
message that is itself a forward raises `NotImplementedError`, because Discord doesn't
document how nested snapshots combine.

## Polls

A user votes with `vote(message, answer=n)`, where `n` is the answer's ID, starting from 1:

```python
--8<-- "examples/docs/test_messages.py:poll"
```

`remove_vote(message, answer=n)` takes a vote back. `set_poll_votes(message, answers=[...])`
sets all of a user's choices at once (`[]` withdraws them all). A single-choice poll
accepts one answer. Votes on a closed poll are refused, and the bot gets the usual vote
events.

## Discord's limits

Messages the bot sends are checked against Discord's limits. A message that breaks one
raises `discord.HTTPException` with code 50035 in the bot, and the test fails unless it
expects that:

```python
--8<-- "examples/docs/test_messages.py:limits"
```

| What | Limit |
| --- | --- |
| Content | 2,000 characters |
| Embeds per message | 10 |
| All embed text together | 6,000 characters |
| Embed title / description | 256 / 4,096 |
| Embed fields | 25, each name 256 and value 1,024 |
| Embed footer / author name | 2,048 / 256 |
| Stickers | 3 |

Leading and trailing spaces in embed text don't count. A new message must have content,
an attachment, an embed, components, a sticker or a poll. An edit may clear fields, and
may even leave a message empty.

## Messages the bot didn't send

Some actions add a system message to the channel, as Discord does: pinning a message,
starting a thread from a message, renaming a thread (in that thread) and a member joining
when the guild has a system channel. These can arrive after the bot's own reply, so
`channel.last_message` may not be the reply. Keep the message the bot returned, or filter
`channel.history()` by `message.type`.

`guild.create_system_message(...)` adds such a message during setup.

## Mentions

The bot's `allowed_mentions` decide who gets notified, not what the text shows. A message
with mentions disabled still contains `<@id>`, but `message.mentions` is empty for users
who weren't pinged. Assert on `message.mentions` when notifications matter.
