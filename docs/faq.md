---
title: "FAQ"
description: "Common questions about SimCord, the discord.py testing framework: what it is, whether it connects to Discord, how it compares with mocks and dpytest, sync errors, unsupported features and supported versions."
---

# Frequently asked questions

## What is SimCord?

SimCord is a testing framework for [discord.py](https://github.com/Rapptz/discord.py) bots.
It runs your real bot against a simulated Discord in memory, so you can test prefix
commands, slash commands, buttons, modals, permissions and events with pytest, without a
token, a test server or a network connection. Start with the [quickstart](quickstart.md).

## Does SimCord connect to Discord?

<a id="does-it-connect-to-discord-is-it-against-the-terms-of-service"></a><a id="does-simcord-collect-telemetry"></a><a id="does-the-component-preview-connect-to-discord"></a>

No. It replaces discord.py's connection to Discord with an in-memory one, so nothing leaves
your machine and you don't need a token. There is no mode that talks to the real Discord,
because automating a real Discord client would break Discord's Terms of Service. SimCord
also sends no telemetry. [Preview](guides/preview.md) runs a local web page and doesn't
connect to Discord either. See [How SimCord is built](architecture.md).

## Is it a mock library?

<a id="is-this-a-mock-library"></a>

No. A mock returns the answers you program. SimCord keeps a consistent simulated Discord:
when the bot sends a message, the same simulated Discord answers the request and sends the
event back, so the bot's cache and listeners behave as in production. Permissions, the
interaction rules and Discord's limits are worked out, not scripted. See
[mocks or simulation](guides/mocks-vs-simulation.md).

## How does SimCord compare with dpytest?

[dpytest](https://github.com/CraftSpider/dpytest) is an older library for testing
discord.py bots. A dpytest test sends a message with `dpytest.message("!ping")` and checks
the reply with `dpytest.verify()`, so it suits prefix commands, reactions and roles. Its
latest release, 0.7.0 from June 2023, describes itself as alpha and has no API for slash
commands, buttons, selects or modals. Its repository is still being worked on, so check
there for anything newer.

SimCord tests those too, along with permissions, intents, time and Discord's error codes,
and it needs Python 3.11 and discord.py 2.7.1 or later. Moving a dpytest suite means
rewriting each test as a builder, an actor and a check; [How SimCord works](concepts.md)
explains those.

## Do I have to change my bot?

<a id="do-i-have-to-change-my-bot-to-test-it"></a>

Only if it is created at import time. SimCord needs a function that builds a fresh bot for
each test. Everything else, including `setup_hook`, extensions and `tree.sync()`, runs
unchanged. See the [quickstart](quickstart.md).

## Do I need pytest?

No. The pytest plugin is the easiest way in, but
[`simcord.run(bot)`](guides/fixtures.md#without-pytest) gives you the same environment in
any async test runner.

## Do I need `asyncio.sleep` to wait for a reply?

<a id="do-i-need-asynciosleep-to-wait-for-the-bot-to-reply"></a>

No. Every action waits until the bot has finished reacting. To wait out a cooldown or a
timeout, move the simulated clock with [`env.advance_time`](guides/time-control.md).

## A test fails saying a command "was never synced"

<a id="my-test-fails-saying-a-command-was-never-synced-why"></a>

On Discord, a command the bot never synced can't be used, and SimCord does the same. Sync
in `setup_hook`, or pass [`strict_sync=False`](guides/fixtures.md#options).

## A test fails at the end with errors from the bot

Errors the bot raises fail the test unless the test checks them, even when the bot's own
error handler dealt with them. See [captured errors](guides/diagnostics.md#captured-errors-enverrors).

## My bot uses something SimCord doesn't support

<a id="what-happens-if-my-bot-hits-something-simcord-doesnt-support-yet"></a>

The bot gets `RouteNotImplemented` or `UnsupportedField` naming what's missing, never a
fake success. The [coverage page](parity-matrix.md) lists what is simulated.
[Open a parity gap issue](https://github.com/SilentHacks/simcord/issues/new?template=parity-gap.md)
for what you need.

## Does it simulate sharding and rate limits?

<a id="does-simcord-simulate-sharding-or-rate-limits"></a>

Sharding, yes, for `AutoShardedClient` and `AutoShardedBot` in one process; see
[sharded bots](guides/fixtures.md#sharded-bots). Rate limits aren't simulated. An
[injected error](guides/diagnostics.md#make-discord-fail) with `status=429` reaches the bot
as an `HTTPException` with status 429, without discord.py's waiting and retrying.

## Can AI coding agents use it?

<a id="can-ai-coding-agents-use-simcord"></a>

Yes. An agent can run the real bot against SimCord to check a change, instead of writing
mocks or asking for a token. [AI coding agents](guides/ai-coding-agents.md) has
instructions to paste into your project.

## Which versions are supported?

<a id="which-python-and-discordpy-versions-are-supported"></a>

Python 3.11 or later, and discord.py 2.7.1 or a later 2.x release. See
[supported versions](stability.md#supported-discordpy-versions) for what CI tests.
