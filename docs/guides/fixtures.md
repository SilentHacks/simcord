---
title: "SimCord pytest fixtures and options"
description: "Set up SimCord in pytest with the simcord_bot and simcord_env fixtures, or run it without pytest. Every option, per-test overrides, custom fixtures and sharded bots."
---

# Fixtures and options

This page covers how a test gets a running bot: the pytest fixtures, running without pytest,
the options you can change, and sharded bots.

## The pytest plugin

The `pytest` extra registers the plugin; there's nothing to activate. You define one
fixture, `simcord_bot`, that returns a new, unstarted bot:

```python
--8<-- "examples/docs/quickstart/conftest.py"
```

Tests then ask for `simcord_env`. It starts your bot against a new simulated Discord, runs
the real login (including `setup_hook`), waits until the bot is ready and gives you the
[`Env`](../api.md#simcord.Env). Each test gets its own bot and its own Discord.

When the test ends, the fixture shuts the bot down and raises any
[captured errors](diagnostics.md#captured-errors-enverrors) the test didn't check. A failing
test's report includes the [transcript](diagnostics.md#the-transcript).

If `simcord_bot` is missing, the plugin fails with a `UsageError` that says so.

### Async test setup

Set `asyncio_mode = "auto"` so `async def` tests and fixtures run without a decorator (see
[installation](../installation.md)). Fixtures that build guilds can stay plain `def`
fixtures, except when the bot has the members intent: then `create_guild` needs the running
loop, so make the fixture `async def`.

## Options

<a id="configuration-options"></a>

`simcord.run(bot, **options)` and `simcord.Env(bot, **options)` accept:

| Option | Default | Effect |
| --- | --- | --- |
| `strict_sync` | `True` | An app command the bot never synced can't be used; the test fails with `SetupError`. `False` registers unsynced commands automatically. |
| `check_errors` | `True` | At the end, captured errors the test didn't check are raised together as an `ExceptionGroup`. `False` turns this off. |
| `approved_intents` | `None` (all approved) | The privileged intents switched on in the developer portal. See [intents](intents.md#privileged-intents-and-the-developer-portal). |
| `shard_count` | the bot's own | The shard count Discord recommends, for a sharded bot that asks for one. |
| `settle_timeout` | `5.0` | Seconds of real time each action waits for the bot to finish. `settle(timeout=...)` overrides it once. |
| `start_time` | 2026-01-01 00:00 UTC | When the simulated clock starts. See [time control](time-control.md#start-at-a-chosen-date). |

Startup and `restart_bot()` wait up to five seconds for the bot to become ready, not
counting login and `setup_hook`.

### Change options for one test

Mark the test with `@pytest.mark.simcord(...)`. Its keyword arguments go to `simcord.run`:

```python
--8<-- "examples/docs/test_fixtures_marker.py:marker"
```

### A fixture of your own

For options many tests share, or wiring that must happen before the bot starts, write your
own fixture around `Env`:

```python
--8<-- "examples/docs/test_fixtures.py:wrapper"
```

Use `Env` with `start()` and `shutdown()` here, not `async with simcord.run(...)`: an
async generator fixture can resume in a different context, and `run` then fails at
teardown.

## Without pytest

`simcord.run` is an async context manager that gives you the same `Env`:

```python
--8<-- "examples/docs/test_fixtures.py:without-pytest"
```

Only one `Env` can run per event loop. Shut one down before starting the next.

## A bot that syncs to one guild

If the bot syncs its commands to a fixed guild ID, create the guild with that ID so
`strict_sync` can stay on:

```python
--8<-- "examples/docs/test_fixtures.py:fixed-guild"
```

Without a sync, `strict_sync` catches the mistake:

```python
--8<-- "examples/docs/test_fixtures.py:strict"
```

## Sharded bots

<a id="testing-sharded-bots"></a>

Use the bot's production sharding settings unchanged. `create_guild(shard_id=...)` makes a
guild whose ID belongs to that shard:

```python
--8<-- "examples/docs/test_fixtures.py:shards"
```

- Passing both `id=` and a `shard_id=` that doesn't match it raises `ValueError`.
- A worker that runs some shards (`shard_ids=[4, 5, 6, 7]`) only receives events for its
  guilds. Events without a guild go to shard 0.
- If production leaves `shard_count` unset, give the recommendation in the test with
  `simcord.run(bot, shard_count=16)`.

## Arranging state before the bot starts

With a manual `Env`, `create_sku` and `seed_entitlement` work before `start()`, so
`setup_hook` can find existing purchases. See [premium features](monetization.md#entitlements).
