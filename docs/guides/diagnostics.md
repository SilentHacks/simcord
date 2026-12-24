---
title: "Why a test failed: errors and diagnostics"
description: "Work out why a SimCord test failed: read the transcript, check captured bot errors, debug a bot that never finishes, make Discord requests fail, and trace permission checks."
---

# Why a test failed

Start from what pytest printed:

| You see | Go to |
| --- | --- |
| An `ExceptionGroup` at teardown, with your bot's exception inside | [Captured errors](#captured-errors-enverrors) |
| `AssertionError` from `assert_sent` or `assert_responded` | [Assertions](#assertions) |
| `TimeoutError: bot did not settle` | [The bot never finishes](#the-bot-never-finishes) |
| `discord.Forbidden` (403) inside the group | [Permission diagnostics](#permission-diagnostics) |
| `simcord.SetupError` | The test asked for something impossible, such as clicking a disabled button. The message says what. |
| `simcord.RouteNotImplemented` | [Unimplemented routes](#unimplemented-routes) |
| A plain `assert` failed and the bot did something unexpected | [The transcript](#the-transcript) |

??? example "The bot used on this page"

    ```python
    --8<-- "examples/docs/test_diagnostics.py:bot"
    ```

## The transcript

Every failing test's report has a "simcord transcript" section. It lists, in order, each
event Discord sent the bot and each request the bot made:

```text
GATEWAY  MESSAGE_CREATE               author=alice content='!ping' channel_id='...'
HTTP     POST /channels/.../messages  content='Pong!'
GATEWAY  MESSAGE_CREATE               author=TestBot content='Pong!' channel_id='...'
```

Other lines you may see:

- `DROPPED` for an event the bot didn't receive, with the reason, such as a missing intent
  or a [guild outage](moderation-and-guild.md#guild-outages).
- `DENIAL` for a request refused for lack of permission, with what was missing.

`env.transcript()` returns the same text during a test.

## Captured errors (`env.errors`)

In production, an exception in a command or listener is logged and the bot carries on.
SimCord keeps each one in `env.errors`, in order, so a broken command can't pass unnoticed:

```python
--8<-- "examples/docs/test_diagnostics.py:errors"
```

Errors are captured when they reach discord.py's error handling, even if your own handler
(`on_command_error`, a command's `.error`, `tree.on_error`) dealt with them. Errors your code
catches itself with `try` never get there. `CommandNotFound` isn't captured.

When the test ends, any captured error it didn't look at fails it, all together in one
`ExceptionGroup`. A test looks at errors by:

- calling `assert_error(env, SomeError)` or `assert_no_errors(env)`;
- reading `env.errors`, which covers the errors captured so far, not later ones;
- calling `env.raise_errors()`, which raises everything captured in the test so far, or
  nothing.

To turn the check off, pass `check_errors=False` (see [options](fixtures.md#options)). An
exception already raised in the test body is never hidden by the teardown check.

## Assertions

Plain `assert` works on everything SimCord returns. These helpers print what the bot did
when they fail:

```python
--8<-- "examples/docs/test_diagnostics.py:assertions"
```

| Helper | Checks |
| --- | --- |
| `assert_sent(channel, ...)` | The channel's last message. Prints recent messages on failure. `viewer=` looks from one user's side. |
| `assert_responded(result, ...)` | An interaction's response. Says on failure if the bot deferred or opened a modal instead. |
| `assert_message(message, ...)` | Any one message |
| `assert_error(env, type, code=..., contains=...)` | That a captured error is of `type` (or wraps one, as `CommandInvokeError` does), with that Discord error code or text if given |
| `assert_no_errors(env)` | That nothing was captured in the whole test, including errors already checked |

The message helpers check only the fields you pass: `content`, `contains`, `embed_title`,
`component_text`, `component_custom_id`, and `ephemeral` (not for `assert_sent`).
A failing `assert_sent` looks like:

```text
AssertionError: last message did not match:
  content: expected 'Pong', got 'Pong!'
recent messages:
  - 'Pong!'
```

## The bot never finishes

Each action waits until the bot has finished reacting (see
[how SimCord knows](../concepts.md#how-simcord-knows-the-bot-has-finished)). If the bot is
still waiting for something after `settle_timeout` (5 seconds of real time by default), the
action raises `TimeoutError`, listing each task still running and what it waits for:

```python
--8<-- "examples/docs/test_diagnostics.py:stuck"
```

The action has already happened when it times out, so don't repeat it. Release whatever the
bot waits for, then call `env.settle()` or the next action.

Common causes:

| The bot waits on | Do this |
| --- | --- |
| A long `asyncio.sleep`, a cooldown, a view timeout | `await env.advance_time(...)`; see [time control](time-control.md) |
| A reply to its own prompt (`wait_for`, a View) | Send the reply or click. See [the cookbook](../cookbook.md#a-command-waits-for-its-own-prompt). |
| Something outside the bot: a queue, a worker, another service | Declare the wait with `env.external_wait`, below |
| A lock or event that nothing will release | A bug in the bot |

### Declaring a wait

`await env.external_wait(awaitable, reason="...")` tells SimCord that a wait is expected, so
settling doesn't count it. It has to run inside the bot's task. To keep SimCord out of your
bot's code, give the bot a wait function that a test can replace:

```python
--8<-- "examples/docs/test_diagnostics.py:external-wait"
```

A declaration covers only the task that makes it. Timers that task starts during the wait
move only with `env.advance_time()`. If you test a bot built on an agent or workflow
framework, declare each real outside wait through the framework's own hooks. Don't wrap a
whole run of the framework: its own start-up sleeps would then stop moving.

## Make Discord fail

`env.inject_error` makes matching requests fail, to test the bot's error handling:

```python
--8<-- "examples/docs/test_diagnostics.py:inject"
```

| Parameter | Default | Meaning |
| --- | --- | --- |
| `method` | required | HTTP method, or `"*"` for any |
| `path` | required | A pattern for the API path, with `*` wildcards, such as `"/channels/*/messages"` |
| `status` | `500` | HTTP status |
| `code` | `0` | Discord's error code, such as `50013` |
| `message` | a default text | The error message |
| `times` | `1` | How many attempts fail, retries included. `None` fails every attempt until the test ends. |
| `guild` | `None` | Only fail requests for this guild (a handle or ID) |

`env.clear_injected_errors()` removes every injected fault; pass `guild=` to remove only
that guild's.

discord.py retries some server errors. Requests to the API retry 500, 502, 504 and 524;
webhooks retry every 5xx. There are five attempts in all, with waits of 1, 3, 5, 7 and 9
seconds after failures. A 503 from the API isn't retried. The waits are on the simulated
clock, so move it on:

```python
--8<-- "examples/docs/test_diagnostics.py:retries"
```

When the test itself awaits a request, the clock moves on its own.

## Every request the bot made

`env.http_requests` lists every request, as [`HttpLogEntry`](../api.md#simcord.HttpLogEntry)
records with `method`, `path`, `params`, `json`, `reason` and `denial`:

```python
--8<-- "examples/docs/test_diagnostics.py:http"
```

Failed requests and requests SimCord doesn't implement are included. Uploaded files aren't.
`params` and `json` are copies and keep discord.py's values as passed.

## Permission diagnostics

For why a permission was granted or denied, `env.explain_permissions(member, channel)`
lists each step; see [the permissions guide](permissions.md#how-permissions-are-worked-out).
A refused request also gets a `DENIAL` line in the transcript and a `denial` on its
request record.

`env.permission_checks` records every permission check: who, where, what was needed and
missing, and the result. `env.observed_permissions()` lists the permissions the bot needed
in this test, refused ones included. It only covers code the test ran.

### Silent degradations

Some requests succeed but lose part of what the bot asked for, as on Discord. These are
listed in `env.degradations`; `env.assert_no_degradations()` fails if there are any:

| `kind` | What was lost |
| --- | --- |
| `tts_permission_dropped` | Text-to-speech, without `send_tts_messages` |
| `unmentionable_role_ping_dropped` | A ping for a role that can't be mentioned |
| `normal_message_ephemeral_ignored` | The ephemeral flag on an ordinary message |
| `external_emoji_permission_stripped` | A custom emoji from another server, without `use_external_emojis` |

A ping suppressed by `allowed_mentions` isn't a degradation.

### Suite reports and failure sweeps

Two pytest options look at permissions across a whole suite:

```bash
pytest --simcord-observed-permissions   # which permissions the tests needed
pytest --simcord-sweep                  # rerun tests with each one removed
```

The sweep runs each test normally, then reruns each passing test once per permission it
used, with that permission really taken from the bot. Anything the bot then raises, or a
timeout, is reported as a finding with the permission and the line, and makes pytest
fail. A failure the bot handles (a successful error handler, a `try`) isn't a finding.

Some cases can't be swept, and the report lists them as unsupported: fixtures wider than
function scope, a bot with Administrator, a bot that owns the guild, and permissions that
can't be taken from the bot without changing other members. Unsupported isn't the same as
handled. Keep test helpers under your `testpaths`, so the sweep can tell a test's own
failure from the bot's.

## Unimplemented routes

If the bot calls part of Discord's API that SimCord doesn't simulate, the request raises
`simcord.RouteNotImplemented` with the route's name. It isn't a `discord.HTTPException`,
so an `except discord.HTTPException` in the bot doesn't hide it. The
[coverage page](../parity-matrix.md) lists what's simulated. Please
[report a missing route](https://github.com/SilentHacks/simcord/issues/new?template=parity-gap.md).
