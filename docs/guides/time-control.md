---
title: "Time control: skip ahead in discord.py tests"
description: "Fast-forward a simulated clock in discord.py tests with SimCord's env.advance_time(): fire View timeouts, cooldowns, asyncio.sleep calls and task loops without waiting."
---

# Time control

SimCord runs the bot on a simulated clock. `await env.advance_time(seconds)` moves it
forward at once, so cooldowns, View timeouts, sleeps and task loops can be tested without
waiting.

??? example "The bot used on this page"

    ```python
    --8<-- "examples/docs/test_time.py:bot"
    ```

```python
--8<-- "examples/docs/test_time.py:cooldown"
```

The cooldown error is captured even though the command's error handler answered it, so
the test checks for it with `assert_error`. See
[captured errors](diagnostics.md#captured-errors-enverrors).

## What moving the clock fires

`advance_time` stops at every deadline on the way, in order, and lets the bot finish
reacting at each one. A handler that sleeps, posts, then sleeps again posts both messages:

```python
--8<-- "examples/docs/test_time.py:sleeps"
```

It fires:

- `asyncio.sleep` and `discord.utils.sleep_until`
- View and Modal timeouts (see [the components guide](components.md#view-timeouts))
- command cooldowns
- `discord.ext.tasks` loops, both intervals and set times of day
- `wait_for` timeouts
- Discord's own deadlines: poll ends, scheduled events, and
  [entitlement ends](monetization.md#entitlements)

```python
--8<-- "examples/docs/test_time.py:loop"
```

When two things are due at the same moment, Discord's deadlines go before the bot's timers.
Fractions of a second add up exactly.

Negative durations raise `SetupError`. The clock never goes back.

## Start at a chosen date

<a id="choosing-the-initial-utc-instant"></a>

The clock starts at 2026-01-01 00:00:00 UTC. Pick another start with the `simcord`
marker, `simcord.run(bot, start_time=...)` or `simcord.Env(bot, start_time=...)`:

```python
--8<-- "examples/docs/test_time.py:start-time"
```

`start_time` must be a timezone-aware `datetime` from 2015-01-01 up to (not including)
2154-05-15 07:35:11.104 UTC. Other values raise `SetupError`. The start applies to
everything you build before the bot starts, and survives `env.restart_bot()`.

## Your own code's clock

Inside the test, `discord.utils.utcnow()` and the times on messages and other Discord
objects follow the simulated clock. `datetime.now()`, `time.time()` and your database's
`now()` don't. If your bot reads the time itself, give it `env.now` (which returns an aware
UTC `datetime`) through whatever clock setting your code already has.

When the bot needs the clock during startup, build the `Env` yourself so you can wire it in
before `start()`:

```python
--8<-- "examples/docs/test_time.py:manual"
```

`simcord.run` and the pytest fixture switch the clock on for you. With a manual `Env`,
code outside the bot's own tasks needs `with env.time_context():` to see it. Only one
`Env` can run per event loop.

Work the bot hands to a thread or process pool counts as the bot's, so `advance_time` and
`settle` wait for it. If you wrap `submit` on an executor, pass the callable through
unchanged, or SimCord can't tell when that work has finished.

## When an advance fails

The whole advance shares one `settle_timeout` budget of real time. If the bot is still
busy when it runs out, `advance_time` raises `TimeoutError`, and the time already passed
stays passed. The error's notes give the time asked for and the time reached. Fix what
was blocking, then advance only the time that's left. Don't repeat the whole advance or the
action that started it.

## IDs and timestamps

Snowflake IDs and timestamps come from the simulated clock, so the same test produces the
same IDs on every run. Creating objects doesn't move the clock.
