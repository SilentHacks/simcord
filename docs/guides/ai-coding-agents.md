---
title: "Build and test discord.py bots with AI coding agents"
description: "Give Claude Code, Codex, Copilot, Cursor or another AI coding agent offline discord.py tests with SimCord, plus instructions to paste into AGENTS.md or CLAUDE.md."
---

# Build and test discord.py bots with AI coding agents

A coding agent that changes a Discord bot needs a way to check its work. With SimCord it
can run the real bot against a simulated Discord, offline and without a token, instead of
writing mocks that agree with whatever it assumed.

## Add this to your agent instructions

Paste this into `AGENTS.md`, `CLAUDE.md` or your agent's equivalent:

```markdown
## Testing discord.py behaviour

- Use SimCord (`simcord_env`) to test every change to commands, interactions, checks,
  permissions, views, event listeners or anything that reads the bot's cache.
- Drive the bot as a user would, with actors such as `alice.send(...)`,
  `alice.slash(...)` and `alice.click(...)`. Don't call command callbacks directly.
- Assert what users see and what changed on Discord, using SimCord's handles or the
  bot's own cache.
- Never ask for, invent, log or use a Discord token. Tests stay offline.
- Don't add sleeps: each SimCord action waits for the bot to finish. Use
  `env.advance_time(...)` for timeouts and cooldowns.
- A `RouteNotImplemented` error means SimCord doesn't simulate that request. Don't
  work around it with a fake success; check https://simcord.readthedocs.io/en/latest/parity-matrix/.
- Mock only your own code's outside services, such as a database or a web API.
- Run the focused test, then the project's full test suite and checks.
```

## Give the agent a test to work towards

Set up the [`simcord_bot` fixture](fixtures.md#the-pytest-plugin), then write the behaviour
you want as a test. The agent can then build or fix the command until it passes:

```python
--8<-- "examples/docs/test_permissions.py:roles"
```

A good loop for the agent:

1. Read the bot factory, the command and the existing tests.
2. Write or tighten one SimCord test for the behaviour.
3. Run it and see it fail for the expected reason.
4. Fix the bot's code.
5. Run the test until it passes, then the full suite.
6. Report what it verified and the commands it ran.

## Things agents get wrong

- Replacing Discord permissions or cache with `MagicMock`.
- Calling `bot.run()` in a test.
- Asserting on source text, call counts or private helpers when the result is visible.
- Catching or suppressing `RouteNotImplemented`.
- A test that fails at the end with an error the bot's handler already answered: SimCord
  [captures handled errors too](diagnostics.md#captured-errors-enverrors), so the test
  needs `assert_error`.
- Reading the clock with `datetime.now()` in bot code under test: pass
  [`env.now`](time-control.md#your-own-codes-clock) to the bot instead.

## Checking how a message looks

For a change to how a panel, embed or modal looks, [Preview](preview.md) renders it in a
browser. `await preview.snapshot()` returns the same view as structured data, which suits
agents without a browser.

## A page index for agents

The site publishes [`llms.txt`](../llms.txt), a short index of these pages for agents.
