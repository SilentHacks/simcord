---
title: "SimCord: the discord.py testing framework"
description: "SimCord is a discord.py testing framework that simulates Discord so you can test your bot offline with pytest: no network, no token, no test server. Test prefix commands, slash commands, buttons, modals and permissions."
---

# SimCord

SimCord is a testing framework for discord.py bots. It runs your real bot against a
simulated Discord inside your test process. Your tests play the users: they send messages,
run slash commands, click buttons and fill in modals, then check what the bot did. Nothing
connects to Discord, so you need no token, no test server and no network.

<figure markdown="span">
  [![SimCord Preview in a browser: a bot's trip-planner message with images and buttons. A user picks a destination from a select menu, fills in a modal, gets a booking confirmation and votes in a poll.](assets/simcord-showcase-poll-refresh.gif){ width="600" }](guides/preview.md)
  <figcaption markdown="span">[Preview](guides/preview.md) shows the bot's messages in a local browser page and runs its real callbacks when you click.</figcaption>
</figure>

```python
--8<-- "examples/docs/quickstart/test_mybot.py:button"
```

Alice runs `/hello` and Bob clicks the button on the bot's reply. Each action returns once
the bot has finished reacting, so the reply is already there when the assertion runs. Your
tests never need `asyncio.sleep`.

[Write your first test :material-arrow-right:](quickstart.md){ .md-button .md-button--primary }
[See what's simulated](parity-matrix.md){ .md-button }

## Why SimCord?

Mocked unit tests check your own logic. The bugs that break bots are often in the Discord
layer instead: a permission the bot doesn't have, a command that was never synced, an interaction answered
twice. A mock answers however you programmed it, so it can't catch those, and checking by
hand in a test server is slow and needs a token.

SimCord replaces only the connection to Discord. discord.py's own parsers, cache, command
tree, checks and views all run, and the simulated Discord answers the way Discord does.
[Mocks or simulation](guides/mocks-vs-simulation.md) compares the approaches.

## What it checks

A test fails for the reasons production would:

- a slash command you forgot to sync can't be run;
- a disabled button can't be clicked;
- a request the bot lacks permission for raises `Forbidden` with Discord's error code;
- answering an interaction twice, or after three seconds, raises Discord's error;
- an embed over Discord's limits is refused with code 50035;
- a bot without the `message_content` intent receives empty messages;
- an error in a command or listener fails the test, where discord.py would only log it.

Time is simulated, so [`env.advance_time(...)`](guides/time-control.md) fires cooldowns,
view timeouts and task loops at once. When a test fails, the report includes a
[transcript](guides/diagnostics.md#the-transcript) of every gateway event and REST call in
order. Anything SimCord doesn't simulate raises `RouteNotImplemented` naming the route,
never a silent success. The [Discord coverage](parity-matrix.md) page lists the 145 routes
that are simulated, and the permission and validation rules are
[checked against recordings of real Discord](parity-matrix.md#checked-against-discord).

## Where to go next

| If you want to | Read |
| --- | --- |
| Install it and write a first test | [Installation](installation.md), then the [Quickstart](quickstart.md) |
| Understand builders, actors and queries | [How SimCord works](concepts.md) |
| Test a particular feature | The guides, starting with [slash commands](guides/testing-slash-commands.md) |
| Run tests in CI without a token | [Run tests in CI without a token](guides/test-without-token.md) |
| Let an AI coding agent test your bot | [Work with an AI coding agent](guides/ai-coding-agents.md) |
| Find out why a test failed | [Why a test failed](guides/diagnostics.md) |
| Look up a method | [API reference](api.md) |
| Upgrade from an older version | [Upgrading](upgrading.md) |
