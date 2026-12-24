---
title: "Mocking discord.py vs simulating Discord"
description: "When to use AsyncMock unit tests, SimCord tests, or a real Discord test server, and which bugs each one can catch."
---

# Mocks or simulation

You can mock discord.py objects such as `ctx` and `Interaction` with `AsyncMock`, but the
test then skips discord.py's own command handling, so checks, converters and permissions
never run. Mock your own services, such as a database or a web API, and use SimCord when the
behaviour depends on discord.py or on Discord.

A mock test calls the command function directly and checks what it called:

```python
--8<-- "examples/docs/test_mocks.py:mock"
```

The command has a `has_permissions(manage_messages=True)` check, and the mock test never
runs it. It passes even though a member without the permission couldn't use the command.
In SimCord, a member types the command and discord.py handles it as it would in
production:

```python
--8<-- "examples/docs/test_mocks.py:simulated"
```

This also runs prefix parsing, converters, checks, cooldowns, the request to Discord, the
gateway event back and the cache update.

| | Mocks | SimCord | A real test server |
| --- | --- | --- | --- |
| Runs offline, without a token | Yes | Yes | No |
| Runs discord.py's real command handling | No | Yes | Yes |
| Works out permissions and role hierarchy | Only what you program | Yes | Yes |
| Interactions and component state | Only what you program | Yes | Yes |
| Fast and repeatable | Yes | Yes | No |
| Proves your token and deployment work | No | No | Yes |

## Which to use

- Plain unit tests for business rules that don't touch Discord.
- Mocks for services your bot calls, such as a database or a web API.
- SimCord for anything Discord-facing: commands, checks, permissions, interactions, views,
  events, cache state and error handlers. A mock of these copies discord.py's behaviour
  into the test, so it passes when the mock agrees with your code, not when the bot works.
- A small check against a real test server only when you need to prove deployment, or for
  something SimCord [doesn't cover](../parity-matrix.md).

Next: [test a discord.py bot with pytest](testing-discord-py-bots.md).
