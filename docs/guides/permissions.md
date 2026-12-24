---
title: "Test discord.py permissions and roles"
description: "Test discord.py permission checks with SimCord: roles, channel overwrites, role hierarchy and timeouts are enforced for both your bot and simulated users, with Discord's real error codes such as 50013."
---

# Permissions and roles

SimCord works out permissions the way Discord does and applies them to the bot's requests
and to every user in the test. A missing overwrite or a role-order mistake makes the test
fail, as it would fail in a real server. The examples use this bot:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_permissions.py:bot"
    ```

## Give users permissions

Use the same `discord.Permissions` and `discord.PermissionOverwrite` objects as in
production. Roles grant permissions, and channel overwrites change them per channel:

```python
--8<-- "examples/docs/test_permissions.py:roles"
```

Here the denied call fails discord.py's own `has_permissions` check, which reads the
permissions Discord sent with the interaction. The bot's error handler answers, and the
test confirms the error with `assert_error`. Without that, the test would fail at
teardown, because SimCord counts every error that reaches discord.py's error handling.

Overwrite keys can be role, member or user handles, or discord.py `Role`, `Member` and
`User` objects from the same test. Roles and members must belong to the channel's guild.

## When the bot lacks a permission

Each guild gives the bot a managed role, as inviting a bot does. The role has broad
permissions but not Administrator, so channel overwrites apply to the bot too. The guild's
owner is a separate user, never the bot, because the owner skips every check. Use
`guild.me` to target the bot in an overwrite:

```python
--8<-- "examples/docs/test_permissions.py:bot-overwrite"
```

When the bot makes a request it isn't allowed to, discord.py raises `discord.Forbidden`
with Discord's error code:

```python
--8<-- "examples/docs/test_permissions.py:bot-forbidden"
```

When a user in the test does something they aren't allowed to, the actor raises
[`BackendError`](../api.md#simcord.BackendError) with the same status and code.

## How permissions are worked out

1. Start from the union of `@everyone` and the member's roles. The guild owner and anyone
   with Administrator get every permission.
2. Apply the channel's overwrites: `@everyone`, then all the member's roles together, then
   the member's own overwrite.
3. A member who is timed out keeps only View Channel and Read Message History.

A thread uses its parent channel's overwrites. `env.explain_permissions(actor, channel)`
shows each step, which helps when a result surprises you. See
[Why a test failed](diagnostics.md#permission-diagnostics).

## Role hierarchy

New roles go just above `@everyone`, so the bot's own role stays on top unless you say
otherwise. To test a member the bot can't touch, give their role a higher `position`:

```python
--8<-- "examples/docs/test_permissions.py:hierarchy"
```

The bot can't kick, ban or time out a member whose highest role is at or above its own.
It also can't assign or edit roles above its own, grant permissions it doesn't have, or
delete `@everyone`. Each of these fails with 50013.

## Permissions each request needs

Most rules are what you'd expect from Discord's documentation. These are the ones that
catch people out:

| The bot | Needs |
| --- | --- |
| sends an embed, file or poll | Embed Links, Attach Files or Send Polls, on top of Send Messages |
| replies to a message | Read Message History, or it fails with 160002 |
| fetches a message, pins it or publishes it | Read Message History |
| lists pins without history | nothing; the list is empty |
| pins or unpins | Pin Messages (Manage Messages isn't enough) |
| adds a reaction no one has used yet | Add Reactions (joining an existing reaction doesn't need it) |
| edits someone else's message | can't; fails with 50005. Suppressing its embeds needs Manage Messages. |
| uses a voice or stage channel's text chat | Connect, or it fails with 50001 |
| pins in a voice or stage channel | can't; fails with 50019 |

Thread rules (archived and locked threads, who may rename or delete one) are in
[Threads, reactions and DMs](threads-reactions-dms.md#thread-permissions).

Some requests succeed with less effect instead of failing, as on Discord: a TTS message
without the permission, a ping of a role that can't be mentioned, an external emoji the
bot can't use. SimCord records each one in
[`env.degradations`](diagnostics.md#silent-degradations).

## Channels the bot can't see

Discord hides the details of channels a bot can't view, and SimCord does the same in
the bot's cache:

- the channel's name is `___hidden___`, and topic and similar fields are blank;
- guild channel lists leave it out, and fetching it fails;
- a category stays visible if any channel in it is visible, and a voice channel the bot
  is connected to stays visible;
- voice members in a hidden channel aren't shown.

This updates as roles and overwrites change. Your test's handles still show the real
channel, so inspect setup through the `ChannelHandle`, not the bot's cache. Interactions
in a hidden channel still carry the real channel. discord.py 2.7.1, though, may give
`interaction.channel` from its cache, with the hidden name.

## Command visibility

Whether a user can see and run an application command is a separate set of rules. See
[Who can see a command](testing-slash-commands.md#who-can-see-a-command).
