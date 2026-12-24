---
title: "Test a Discord bot without a token or test server"
description: "Run discord.py bot tests offline with SimCord: no bot token, no gateway connection, no test guild and no rate limits, locally or in CI such as GitHub Actions."
---

# Test a Discord bot without a token or test server

You can test a Discord bot without a token by running it against SimCord's simulated
Discord. The tests never connect to Discord, so they need no bot token, test application or
test server:

```python
--8<-- "examples/docs/test_offline.py:offline"
```

The bot still runs through real discord.py: its commands, checks, views, parsers and cache.
SimCord replaces only the connection, answering discord.py's requests and sending it
gateway events from a simulated Discord in memory. Nothing is sent over the network.
[Architecture](../architecture.md) explains how.

## What this avoids

- tokens in local files or CI secrets
- tests that fail because of the network, rate limits or Discord outages
- waiting for commands to register
- test servers that collect messages, roles and channels between runs
- tests that interfere with each other through a shared server

## Run the tests in CI

<a id="ci"></a>

An ordinary job is enough. In GitHub Actions:

```yaml
- uses: actions/checkout@v7
- uses: astral-sh/setup-uv@v7
- run: uv sync
- run: uv run pytest
```

Don't give the job a `DISCORD_TOKEN`. If a test needs one, it isn't using SimCord.

## What an offline test can't show

It can't show that your real token works or that Discord accepted your deployed commands.
Keep a small separate check for deployment, and use SimCord for the main test suite.
[Discord coverage](../parity-matrix.md) lists what SimCord simulates; anything else fails
with `RouteNotImplemented` instead of pretending to work.
