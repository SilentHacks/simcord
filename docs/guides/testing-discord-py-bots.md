---
title: "How to test a discord.py bot with pytest"
description: "Test a real discord.py bot with pytest against an offline Discord simulator: commands, checks, converters, permissions, events and error handlers, without a token."
---

# Test a discord.py bot with pytest

To test a discord.py bot with pytest, install SimCord, add a fixture that builds your bot,
and write tests that act as Discord users. SimCord runs your real bot against an in-memory
Discord, so each test goes through the same command handling, events, cache and permission
checks as production. You don't need a token, a network connection or a test server.

```python
--8<-- "examples/docs/quickstart/test_mybot.py:ping"
```

Here a member types `!ping`. discord.py parses the message, finds the command, runs its
checks and callback, sends the reply to Discord, receives the `MESSAGE_CREATE` event and
updates its cache. The test reads the reply from the channel.

## Set it up

1. Install `simcord[pytest]` and set `asyncio_mode = "auto"`; see
   [Installation](../installation.md).
2. Build the bot in a function instead of at import time, and keep `bot.run(token)` out of
   the module your tests import:

    ```python
    --8<-- "examples/docs/quickstart/mybot.py"
    ```

3. Tell the plugin how to build it, in `conftest.py`:

    ```python
    --8<-- "examples/docs/quickstart/conftest.py"
    ```

Each test that asks for `simcord_env` gets the bot started, logged in and through
`setup_hook`, and shut down afterwards.

## What to test with SimCord

Anything that depends on Discord: prefix and slash commands, converters, checks,
permissions and roles, buttons, menus and modals, events and cache updates, cooldowns and
view timeouts, error handlers and sharding. Keep code that doesn't touch Discord in plain
unit tests; see [mocks or simulation](mocks-vs-simulation.md).

When the bot uses something SimCord doesn't simulate, the test fails with
`RouteNotImplemented` instead of passing on a fake answer. The [coverage
page](../parity-matrix.md) lists what is simulated.

## Why not mock discord.py?

A test that mocks `ctx` or `Interaction` and calls the command function skips discord.py's
own handling, so checks, converters, permissions and the reply to Discord never run. It
passes when the mock agrees with your code. [Mocks or simulation](mocks-vs-simulation.md)
shows an example and when a mock is still the right tool.

## Next

- [The quickstart](../quickstart.md) adds a slash command and a button.
- [Slash commands](testing-slash-commands.md)
- [Run tests in CI without a token](test-without-token.md)
