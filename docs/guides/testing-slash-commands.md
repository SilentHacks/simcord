---
title: "How to test discord.py slash commands"
description: "Test discord.py slash commands with pytest: run app commands, subcommands, autocomplete and context menus as a simulated user, check options and command permissions, with no Discord connection or token."
---

# Slash and context-menu commands

To test a discord.py slash command, have a simulated member run it with
`await member.slash(channel, "name", option=value)` and check the result it returns. The
command reaches your bot as a real interaction, so discord.py's command tree, option
conversion, checks and response handling all run, with no token or test server.

This guide covers slash commands, subcommands, context menus, autocomplete and who is
allowed to see a command. For what happens after the command runs (deferring, followups,
editing the reply), see [Responding to interactions](interactions.md).

## Run a slash command

```python
--8<-- "examples/docs/test_commands.py:slash"
```

The command must be synced, as in production. Call `await bot.tree.sync()` in
`setup_hook` and SimCord runs it when the bot starts. Running a command that was never
synced raises `SetupError`, which catches the common "forgot to sync" bug. To skip this
check in one test, see [`strict_sync`](fixtures.md#configuration-options).

The examples on this page use this bot:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_commands.py:bot"
    ```

## Subcommands

Give the full path, separated by spaces:

```python
--8<-- "examples/docs/test_commands.py:subcommand"
```

Only a leaf command can run. Naming a group (`"config"`) raises `OptionError` with code
`command-not-leaf`.

## Context menus

`context_menu(channel, name, target)` takes a member for a user command and a message for
a message command:

```python
--8<-- "examples/docs/test_commands.py:context-menu"
```

## Autocomplete

`autocomplete(channel, command, option, typed)` returns the choices your bot offers while
the user types `typed` into `option`. Pass any options the user has already filled as
keyword arguments.

```python
--8<-- "examples/docs/test_commands.py:autocomplete"
```

Autocomplete accepts any text, even for an option with fixed choices. Already-filled
options that wouldn't pass validation are left out, because the Discord app wouldn't send
them.

## Options are checked first

Before the bot sees the command, SimCord checks the options against the synced definition,
the way the Discord app does. A value the app wouldn't let a user enter raises
[`OptionError`](../api.md#simcord.OptionError), a kind of `SetupError`:

```python
--8<-- "examples/docs/test_commands.py:option-error"
```

| `code` | The value |
| --- | --- |
| `option-unknown` | names an option the command doesn't have |
| `option-required` | leaves out a required option |
| `option-type` | has the wrong Python type |
| `option-choice` | isn't one of the declared choices |
| `option-range` | is outside `min_value`/`max_value` |
| `option-length` | is outside `min_length`/`max_length`, counted in Unicode code points |
| `option-integer-range` | is an integer beyond ±(2⁵³−1) |
| `option-channel-type` | is a channel of a type the option doesn't allow |
| `option-file-type` | is a file whose extension the option doesn't allow |
| `option-entity` | is the wrong kind of handle, such as a role for a user option |
| `command-not-leaf` | names a command group rather than a command |

Pass members, channels and roles as their handles. The bot receives them with full
resolved data, as from Discord. For an attachment option, pass `(filename, bytes)`. The
bot gets a real `discord.Attachment` it can read:

```python
--8<-- "examples/docs/test_commands.py:attachment"
```

Allowed file types are checked by file extension only.

## Who can see a command

A real user can't run a command they can't see, so actors can't either. `slash`,
`context_menu` and `autocomplete` raise `SetupError` for a hidden command. The message
ends with `(reason: <code>)` and suggests a fix:

```python
--8<-- "examples/docs/test_commands.py:visibility"
```

`available_commands(channel)` lists every command the member can run there, as the
strings `slash` accepts (for example `"config set"`).

| Reason | Why the command is hidden |
| --- | --- |
| `scope` | It's a guild command for a different guild. |
| `context` | Its `contexts` (or, without them, `dm_permission`) don't allow this place. |
| `archived-thread` | The channel is an archived thread. |
| `use-application-commands` | The member lacks Use Application Commands. |
| `channel-denied` | A command permission override hides it in this channel. |
| `override-denied` | A command permission override denies this member or one of their roles. |
| `default-member-permissions` | The member lacks the command's `default_member_permissions`. |

Discord applies these rules, and SimCord follows them:

- Administrator passes every permission check, but not `scope` or `context`.
- Overrides set on the command win over application-wide overrides.
- An explicit command-level allow for a user or role skips `default_member_permissions`.
  An application-level allow doesn't.
- When one role is allowed and another denied, allow wins.
- `default_member_permissions="0"` limits the command to administrators and explicit
  command-level allows.

Where Discord doesn't say what happens, SimCord hides the command. That covers conflicting
duplicate overrides for the same channel, user or `@everyone` (SimCord policy).

### Set command permissions

`guild.set_command_permissions(command, overrides)` replaces a command's overrides in that
guild, as a server admin would in Server Settings → Integrations:

```python
--8<-- "examples/docs/test_commands.py:overrides"
```

- Keys can be roles, members, users or channels, up to 100. Use `guild.default_role` for
  `@everyone` and `guild.all_channels` for All Channels.
- Pass `bot.application_id` instead of a command to set the application-wide overrides.
- Pass `{}` to clear them. The bot then gets `discord.NotFound` (code 10066) from
  `command.fetch_permissions(...)`.
- The call is synchronous. `await env.settle()` lets the bot's
  `on_raw_app_command_permissions_update` listener run.

Overrides belong to the command ID. Syncing keeps a command's ID as long as its name and
type don't change, so overrides survive a re-sync. Deleting the command removes them.

## Commands in DMs

A `UserHandle` runs commands in its DM with the bot. The command must allow bot DMs:

```python
--8<-- "examples/docs/test_commands.py:dm"
```

The bot's callback gets `interaction.guild is None` and `interaction.context == 1`. For
someone who is also a guild member, use `member.user.slash("help")`. `member.slash` only
works in that member's guild.

## Locales

Give a user a client locale and a guild a preferred locale. Every interaction carries
them as `interaction.locale` and `interaction.guild_locale` (which is `None` in DMs):

```python
--8<-- "examples/docs/test_commands.py:locales"
```

Locales accept a Discord locale string or a `discord.Locale`. An unknown locale raises
`SetupError`. `guild.set_preferred_locale(...)` changes a guild's locale later. Translated
command names work through discord.py's `tree.set_translator` as usual.
