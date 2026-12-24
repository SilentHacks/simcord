---
title: "How SimCord is built"
description: "How SimCord works: it replaces discord.py's REST client and gateway with an in-memory Discord, while models, converters, checks, views and the cache run as real discord.py code."
---

# How SimCord is built

discord.py talks to Discord in two places. Every REST request goes through its HTTP client,
and every gateway event goes through its event parsers. SimCord replaces the HTTP client
with one that answers from an in-memory Discord, and feeds that Discord's events into the
real parsers. Everything in between is unchanged discord.py code: models, converters, the
command tree, checks, views and the cache.

```text
test ──► builders and actors ──► simulated Discord
                                   │            │
                     gateway events▼            ▼ REST answers
                   discord.py's parsers    SimCord's HTTP client
                                   │            ▲
                                   ▼            │
                                    your bot
```

## What follows from this

- **One source of truth.** REST answers and gateway events come from the same state, so
  when the bot sends a message it also receives its own `MESSAGE_CREATE`, and its cache
  stays consistent.
- **Real errors.** A refused request raises discord.py's own `Forbidden`, `NotFound` or
  `HTTPException`, with Discord's error code, so the bot's error handling runs as it would
  in production.
- **No silent gaps.** A route SimCord doesn't simulate raises `RouteNotImplemented`, and a
  field it doesn't simulate raises `UnsupportedField`, instead of a fake success.
- **Shards.** An `AutoShardedClient` gets one simulated connection per shard, and each event
  goes to the shard Discord would send it to.
- **Finished means finished.** Each action waits until all the work the bot started has
  finished or is waiting on something only the test can provide; see
  [how SimCord knows the bot has finished](concepts.md#how-simcord-knows-the-bot-has-finished).
- **Predictable IDs.** IDs are real snowflakes whose timestamps come from the simulated clock.
- **Checked against discord.py.** The few private discord.py details SimCord relies on are
  checked when it's imported. If a discord.py release changes them, the import fails with
  an `ImportError` naming what moved.

## Preview

[Preview](guides/preview.md) is a local web page on top of the same simulated Discord, not
another connection to Discord. It runs a server on `127.0.0.1` only, and a secret in its
URL decides who may use it. Clicks in the page run the bot's real callbacks.

## What SimCord never does

Connect to Discord. There is no mode that does, and automating a real Discord client would
break Discord's Terms of Service.

Contributors: the internal design is in
[maintainers/internals.md](https://github.com/SilentHacks/simcord/blob/master/maintainers/internals.md).
