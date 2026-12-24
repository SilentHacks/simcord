---
title: "FAQ"
description: "Common questions about SimCord, the discord.py testing framework: whether it connects to Discord, changes to your bot, waiting for replies, sync errors, unsupported features and supported versions."
---

# Questions

## Does SimCord connect to Discord?

No. It replaces discord.py's connection to Discord with an in-memory one, so nothing leaves
your machine and you don't need a token. There is no mode that talks to the real Discord.
SimCord also sends no telemetry. [Preview](guides/preview.md) runs a local web page and
doesn't connect to Discord either. See [How SimCord is built](architecture.md).

## Is it a mock library?

No. A mock returns the answers you program. SimCord keeps a consistent simulated Discord:
when the bot sends a message, the same simulated Discord answers the request and sends the
event back, so the bot's cache and listeners behave as in production. See
[mocks or simulation](guides/mocks-vs-simulation.md).

## Do I have to change my bot?

Only if it is created at import time. SimCord needs a function that builds a fresh bot for
each test. Everything else, including `setup_hook`, extensions and `tree.sync()`, runs
unchanged. See the [quickstart](quickstart.md).

## Do I need `asyncio.sleep` to wait for a reply?

No. Every action waits until the bot has finished reacting. To wait out a cooldown or a
timeout, move the simulated clock with [`env.advance_time`](guides/time-control.md).

## A test fails saying a command "was never synced"

On Discord, a command the bot never synced can't be used, and SimCord does the same. Sync
in `setup_hook`, or pass [`strict_sync=False`](guides/fixtures.md#options).

## A test fails at the end with errors from the bot

Errors the bot raises fail the test unless the test checks them, even when the bot's own
error handler dealt with them. See [captured errors](guides/diagnostics.md#captured-errors-enverrors).

## My bot uses something SimCord doesn't support

The bot gets `RouteNotImplemented` or `UnsupportedField` naming what's missing, never a
fake success. The [coverage page](parity-matrix.md) lists what is simulated.
[Open a parity gap issue](https://github.com/SilentHacks/simcord/issues/new?template=parity-gap.md)
for what you need.

## Does it simulate sharding and rate limits?

Sharding, yes, for `AutoShardedClient` and `AutoShardedBot` in one process; see
[sharded bots](guides/fixtures.md#sharded-bots). Rate limits aren't simulated. An
[injected error](guides/diagnostics.md#make-discord-fail) with `status=429` reaches the bot
as an `HTTPException` with status 429, without discord.py's waiting and retrying.

## Can AI coding agents use it?

Yes; see [AI coding agents](guides/ai-coding-agents.md).

## Which versions are supported?

See [supported versions](stability.md#supported-discordpy-versions).
