---
title: "Quickstart"
description: "Write your first discord.py bot test with SimCord and pytest: a prefix command, a slash command and a button, then what a failing test shows you."
---

# Quickstart

In this tutorial you test a small bot with a prefix command, a slash command and a
button, then see what a failing test tells you. It takes about ten minutes. You need
SimCord [installed](installation.md) with the `pytest` extra and `asyncio_mode = "auto"`
set.

## The bot

SimCord builds your bot itself, so the bot has to be created by a function rather than
at import time. Save this as `mybot.py`:

```python
--8<-- "examples/docs/quickstart/mybot.py"
```

`setup_hook` runs in tests exactly as it does in production. Here it syncs the command
tree. If you forget to sync, the test can't run the slash command, just as a real user
couldn't.

## Tell SimCord how to build it

Create `conftest.py` next to it:

```python
--8<-- "examples/docs/quickstart/conftest.py"
```

The `simcord_env` fixture uses `simcord_bot` to start your bot, logged in, against a new
empty Discord for every test. It shuts everything down when the test ends.

## Test the prefix command

Create `test_mybot.py`:

```python
--8<-- "examples/docs/quickstart/test_mybot.py:ping"
```

Run `pytest`. The test passes.

Every test has the same three steps:

1. **Arrange** with builders: `create_guild`, `create_text_channel`, `add_member`. They
   make things exist immediately and never check permissions.
2. **Act** with an actor: `alice.send`. An actor is a user. It can do only what that user
   could do in the Discord app, and it returns after the bot has finished reacting.
3. **Assert** on what happened: `channel.last_message` is a real `discord.Message`.

[How SimCord works](concepts.md) explains these three kinds of object in more detail.

## Test the slash command

```python
--8<-- "examples/docs/quickstart/test_mybot.py:slash"
```

`slash` takes the command name and its options as keyword arguments. It returns an
[`InteractionResult`](api.md#simcord.InteractionResult). `result.response` is the bot's
reply, with its `content`, `embeds`, `components` and `ephemeral` flag.

## Test the button

```python
--8<-- "examples/docs/quickstart/test_mybot.py:button"
```

`result.response.message` is the message the bot sent, and `click` finds the button on
it by label. Here Bob clicks a button on Alice's message, as any member of the channel
could.

## When a test fails

Change the expected text in `test_ping` to `"Pong"` and run `pytest` again. Alongside
the usual assertion error, the report has a `simcord transcript` section listing every
request the bot made and every event it received:

```text
GATEWAY  MESSAGE_CREATE               author=alice content='!ping' channel_id='...'
HTTP     POST /channels/.../messages content='Pong!'
GATEWAY  MESSAGE_CREATE               author=TestBot content='Pong!' channel_id='...'
```

Two other failures are worth knowing about from the start:

- **The bot raised an exception.** discord.py normally logs errors from commands and
  carries on. SimCord collects every error that reaches discord.py's error handling,
  including ones your error handler dealt with. The test then fails at teardown with the
  original traceback, even if every assertion passed, unless the test checks for the
  error with [`assert_error`](guides/diagnostics.md#assertions).
- **The test asked for something impossible.** Misspell the command as
  `alice.slash(channel, "helo", name="Bob")` and the test fails with
  `SetupError: No application command named 'helo' exists`. A `SetupError` means the test
  setup is wrong, not the bot.

[Why a test failed](guides/diagnostics.md) covers these and the other tools for
finding a problem.

## Next steps

- [How SimCord works](concepts.md): builders, actors, queries and waiting for the bot.
- [Slash and context-menu commands](guides/testing-slash-commands.md): options,
  autocomplete and who can see a command.
- [Buttons, selects and modals](guides/components.md).
- [Premium features](guides/monetization.md): SKUs, entitlements and subscriptions.
- [Preview](guides/preview.md): see the bot's messages in a browser and click through them.
