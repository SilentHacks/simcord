---
title: "SimCord: the discord.py testing framework"
description: "SimCord is a discord.py testing framework that simulates Discord so you can test your bot offline: no network, no token, no test server. Test prefix commands, slash commands, buttons, modals and permissions in-process and deterministically."
---

# SimCord

SimCord runs your real discord.py bot against a simulated Discord, inside your test
process. Your tests play the users: they send messages, run slash commands and click
buttons, then check what the bot did. Nothing connects to Discord, so there is no token,
no test server and no network.

```python
--8<-- "examples/docs/quickstart/test_mybot.py:ping"
```

`alice.send` returns once the bot has finished handling the message, so the reply is
already there when the assertion runs. Your tests never need `asyncio.sleep`.

[Write your first test :material-arrow-right:](quickstart.md){ .md-button .md-button--primary }

## What it checks

The bot runs unmodified: discord.py's own parsers, cache, command tree, checks and views
all take part. The simulated Discord then answers the way Discord does, so a test fails
for the reasons production would:

- a slash command you forgot to sync can't be run;
- a disabled button can't be clicked;
- a request the bot lacks permission for raises `Forbidden` with Discord's error code;
- answering an interaction twice raises the same error Discord returns;
- an error in a command or listener fails the test, where discord.py would only log it.

When a test fails, the report includes a [transcript](guides/diagnostics.md#the-transcript)
of every gateway event and REST call in order. Anything SimCord doesn't simulate raises
`RouteNotImplemented` naming the route, never a silent success. The
[Discord coverage](parity-matrix.md) page lists what is simulated.

## Where to go next

| If you want to | Read |
| --- | --- |
| Install it and write a first test | [Installation](installation.md), then the [Quickstart](quickstart.md) |
| Understand builders, actors and queries | [How SimCord works](concepts.md) |
| Test a particular feature | The guides, starting with [slash commands](guides/testing-slash-commands.md) |
| Find out why a test failed | [Why a test failed](guides/diagnostics.md) |
| Look up a method | [API reference](api.md) |
| Upgrade from an older version | [Upgrading](upgrading.md) |
