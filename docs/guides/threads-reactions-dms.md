---
title: "Test discord.py threads, reactions and DMs"
description: "Test discord.py threads, forum posts, reactions and direct messages with SimCord: auto-archiving on the virtual clock, thread permissions and real error codes."
---

# Threads, reactions and DMs

This guide covers threads (including auto-archiving), reactions and direct messages. The
examples use this bot:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_threads.py:bot"
    ```

## Threads

Threads are made the way Discord makes them: by the bot, or by a test calling discord.py
directly. There is no thread builder. A thread is a `ChannelHandle`, listed under its
parent in `channel.threads`:

```python
--8<-- "examples/docs/test_threads.py:thread"
```

Starting a thread from a message also does what Discord does. It fires `on_message_edit`
for that message, sets `message.thread`, and puts a starter message in the thread. Adding or
removing a member posts a notice in the thread. Count messages with that in mind.

`create_thread()` with no type makes a private thread, as discord.py and Discord do. Ask
for `type=discord.ChannelType.public_thread` if the test needs a public one.

### Auto-archiving

A thread archives itself when its `auto_archive_duration` has passed since its last
activity: one day by default, three days for forum posts. This runs on SimCord's clock, so
it happens only when the test advances time:

```python
--8<-- "examples/docs/test_threads.py:archive"
```

In an archived thread, members can't edit, react, pin, vote or run commands, and those
calls fail with 50083. Sending a message reopens an unlocked thread. Clicking a component
in an archived thread raises `NotImplementedError`, because Discord doesn't document what
happens.

### Thread permissions

| Action | Who may do it |
| --- | --- |
| Send in a thread | Members with Send Messages in Threads |
| Rename, archive or lock | The thread's creator, or anyone with Manage Threads. Unarchiving or editing also needs Send Messages in Threads. |
| Delete | Only members with Manage Threads, including the creator |
| Pin or unpin a forum post | Manage Threads, including for the creator |
| Send in a locked thread, or unarchive one | Manage Threads, or it fails with 160005 |
| Change an archived thread | Only when the same edit unarchives it, otherwise 50083 |
| Leave | Anyone, even without View Channel |

Also refused, as on Discord: a second thread from the same message, a thread inside a
thread or a voice channel, unknown forum tags, and archive durations Discord doesn't offer.

A forum post and its first message share an ID. If creating a post fails, nothing is left
behind: no thread, no starter message, no events.

## Reactions

`react` and `unreact` add and remove one user's reaction. The bot gets the usual
`on_reaction_add`, `on_raw_reaction_add` and removal events:

```python
--8<-- "examples/docs/test_threads.py:counts"
```

`set_reaction(message, emoji, reacted=True)` makes sure the reaction is there (or gone,
with `reacted=False`), without failing if it already is.

A reaction-role flow, tested end to end:

```python
--8<-- "examples/docs/test_threads.py:reactions"
```

`alice.member` reads Alice from the bot's cache, so the bot needs the `members` intent for
it to be filled in. See [Gateway events and intents](intents.md#member-lists).

## Direct messages

A user's DM with the bot belongs to the `UserHandle`. For a guild member, that's
`member.user`:

```python
--8<-- "examples/docs/test_threads.py:dm"
```

In its DM, a `UserHandle` can `send_dm`, `edit`, `delete`, `set_reaction`,
`set_poll_votes`, run [DM commands](testing-slash-commands.md#commands-in-dms), and use
[components](components.md#components-in-dms). `member.send_dm(...)` also works and does
the same as `member.user.send_dm(...)`.

- DMs never appear in a guild channel's history or pins.
- The bot sending a DM to another bot fails with 403, code 50007.
- Closing a DM doesn't delete it. The next DM to that user uses the same channel and
  history.
