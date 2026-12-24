---
title: "How SimCord works"
description: "Understand SimCord's model: the Env, omnipotent builders, permission-checked actors, and plain-Python queries. The mental model behind every discord.py test."
---

# How SimCord works

A SimCord test uses four kinds of object: the environment, builders, actors and queries.
This page explains each one and how SimCord knows when your bot has finished.

## The environment

An [`Env`](api.md#simcord.Env) is one running bot connected to one simulated Discord.
The [`simcord_env` fixture](guides/fixtures.md) gives each test a new one, already
logged in. Outside pytest, [`simcord.run(bot)`](guides/fixtures.md#without-pytest) does
the same.

The environment holds the simulated clock, collects errors the bot raised, and keeps the
[diagnostics](guides/diagnostics.md): `env.transcript()`, `env.http_requests` and
`env.errors`. While it runs it replaces the event loop's task factory and
`time.monotonic`, so only one `Env` can run on an event loop at a time.

## Builders arrange the world

Builders are ordinary (not `async`) methods that create things directly, with no
permission checks. The test is setting the scene, not acting as a user:

```python
--8<-- "examples/docs/test_concepts.py:builders"
```

| Builder | Creates |
| --- | --- |
| `env.create_user(name)` | A user who isn't in any guild yet |
| `env.create_guild(name="Test Guild")` | A guild. The first one is also `env.guild` |
| `guild.create_text_channel(name, overwrites=..., topic=...)` | A channel |
| `guild.create_role(name, permissions=...)` | A role |
| `guild.add_member(user, roles=..., nick=...)` | A member, returned as an actor |
| `env.create_sku(name)` | A premium SKU ([Premium features](guides/monetization.md)) |

The [API reference](api.md#builders) lists the rest: categories, forums, threads,
emoji, stickers, scheduled events, webhooks.

Builders return handles such as `GuildHandle` and `ChannelHandle`. A handle refers to
something in the simulated Discord; it is not a discord.py object. Pass handles to
actors, and use queries to get discord.py objects back.

A builder that Discord would announce, such as a member joining, sends the gateway event
straight away. Builders can't wait, so call `await env.settle()` before checking how the
bot reacted, as the example does.

## Actors act as users

`guild.add_member` returns a [`MemberActor`](api.md#simcord.MemberActor): a person in
that guild. Its methods are `async`, and each does only what that person could do in the
Discord app:

| Area | Methods |
| --- | --- |
| Messages | `send`, `edit`, `delete`, `forward`, `typing`, `send_dm`, `set_pinned` |
| Reactions and polls | `react`, `unreact`, `set_reaction`, `vote`, `remove_vote`, `set_poll_votes` |
| Commands | `slash`, `context_menu`, `autocomplete`, `available_commands` |
| Components | `click`, `select`, `submit_modal` |
| Voice and events | `join_voice`, `leave_voice`, `set_voice`, `subscribe_event`, `unsubscribe_event` |

When an actor isn't allowed to do something, it fails the way Discord does:

```python
--8<-- "examples/docs/test_concepts.py:actor-limits"
```

- If Discord would refuse the request, the actor raises
  [`BackendError`](api.md#simcord.BackendError) with Discord's HTTP status and error code.
  Here that is 50001, Missing Access, because Alice can't see the channel.
- If the action isn't possible in the Discord app at all, the actor raises
  [`SetupError`](api.md#simcord.SetupError). Examples are running a command that doesn't
  exist or wasn't synced, clicking a disabled button, and picking a select option that
  isn't there. A `SetupError` means the test is wrong, not the bot.

A user's direct messages with the bot belong to the `UserHandle`, not the member:
`member.user.slash(...)` runs a command in the bot's DM.

## Queries check the result

Queries return real discord.py objects, usually from the bot's own cache, so they also
show that the bot saw the events:

```python
channel.last_message               # discord.Message | None
channel.history()                  # list[discord.Message], oldest first
channel.history(viewer=alice)      # includes ephemeral messages Alice can see
channel.pinned_messages()
guild.get_ban(user)                # the ban record, or None
guild.audit_log()
env.errors                         # exceptions the bot raised
env.http_requests                  # every REST request the bot made
```

Interaction methods (`slash`, `click`, `select`, `submit_modal`, `context_menu`) return an
[`InteractionResult`](api.md#simcord.InteractionResult) with the bot's `response`, any
`followups`, the `modal` it opened, and whether it `deferred` or replied `ephemeral`.
Assert with plain `assert`; there is nothing else to learn.

## How SimCord knows the bot has finished

Each actor method returns only when the bot has finished reacting. SimCord tracks every
task the event started, including work handed to threads with `asyncio.to_thread` or
`run_in_executor`, and waits until none can make progress. This is called settling.
`env.settle()` does the same after a builder.

Some bot code waits on purpose. These waits don't hold up settling:

- `bot.wait_for(...)`, including its `timeout=`;
- a `View` or `Modal` waiting for input, and its timeout;
- the interval between runs of a `discord.ext.tasks` loop;
- an `asyncio.sleep` that would end after the settle timeout (`settle_timeout`, 5 seconds
  by default). This one keeps its real timer.

The first three run on the simulated clock. A `wait_for` timeout or a view's timeout fires
only when the test calls [`env.advance_time(...)`](guides/time-control.md), or when the
awaited input arrives.

Any other wait, such as a queue the bot reads from or a lock held by another task, isn't
recognised. Settling then times out with a list of the stuck tasks.
[Why a test failed](guides/diagnostics.md#the-bot-never-finishes) explains how to read
that message and how to declare a wait you expect with `env.external_wait`.
