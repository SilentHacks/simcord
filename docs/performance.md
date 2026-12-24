---
title: "Test speed"
description: "What makes SimCord tests fast, what still takes time, and how to run the benchmarks."
---

# Test speed

SimCord tests run without a network: requests are answered in memory and events go straight
into discord.py's parsers. There is no network delay and no rate limiting.

The bot's own work is still real. An action waits for every handler, task and executor job
the bot started, and reading a whole channel history builds every message in it. So a test
takes as long as the bot code it runs, plus SimCord's bookkeeping.

To keep a suite fast:

- Move the [simulated clock](guides/time-control.md) instead of sleeping. Cooldowns, view
  timeouts and loops then take no real time.
- Read only what the test needs: `channel.last_message` builds one message;
  `channel.history()` builds all of them.
- Don't lower `settle_timeout` to save time. It's a limit, not a wait: settling ends as
  soon as the bot is done.

## Benchmarks

```bash
uv run --extra bench pytest benchmarks --benchmark-only
```

These measure sends, edits, history reads, starting and stopping an `Env`, and a few
complete scenarios, including setup and shutdown. Results depend on your machine, Python
and discord.py versions, and the bot's work; SimCord makes no fixed timing promise.
Comparing two versions of SimCord is described in
[maintainers/benchmarks.md](https://github.com/SilentHacks/simcord/blob/master/maintainers/benchmarks.md).
