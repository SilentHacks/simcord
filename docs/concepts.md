---
title: "Core concepts"
description: "Understand SimCord's model: the Env, omnipotent builders, permission-checked actors, and plain-Python queries. The mental model behind every discord.py test."
---

# Core concepts

Every SimCord test is built from four things: an **environment**, **builders**, **actors**,
and **queries**. Once these click, the rest of the docs are just detail.

## The environment (`Env`)

The `Env` is your handle on one running bot attached to one virtual Discord. You almost
never construct it directly — the [`simcord_env` fixture](guides/fixtures.md) or
[`simcord.run`](guides/fixtures.md#without-pytest) gives you one, already logged in and at
`READY`:

```python
async def test_something(simcord_env):
    env = simcord_env          # an Env
    guild = env.create_guild()
    ...
```

The `Env` owns the virtual backend, tracks the bot's background tasks, captures errors,
holds the virtual clock, and exposes the diagnostics (`env.http_requests`, `env.transcript()`).

!!! info "One environment per event loop"
    `Env` monkeypatches `loop.create_task` and `time.monotonic` while it's live so it can
    [settle deterministically](#why-actors-await) and [control time](guides/time-control.md).
    Because of that, only one `Env` may be live on a given event loop at a time.

## Builders — arrange the world

**Builders are synchronous and omnipotent.** They write directly to the backend with no
permission checks, because the *test* is the omnipotent narrator setting up a scenario —
not a user doing things. Use them to build the guild, channels, roles and members your test
needs.

```python
guild   = env.create_guild("My Server")
general = guild.create_text_channel("general")
mods    = guild.create_role("Mods", permissions=discord.Permissions(ban_members=True))
alice   = guild.add_member(env.create_user("alice"), roles=[mods])
```

Builders return **handles** (`GuildHandle`, `ChannelHandle`, `RoleHandle`, `UserHandle`)
— lightweight references you pass to actors and queries. They are not discord.py model
objects; queries are where you get those (see below).

Common builders:

| Builder | Creates |
| --- | --- |
| `env.create_user(name)` | A `UserHandle` — a human, independent of any guild. |
| `env.create_guild(name="Test Guild")` | A `GuildHandle`. |
| `guild.create_text_channel(name, *, overwrites=…, topic=…)` | A `ChannelHandle`. |
| `guild.create_role(name, *, permissions=…)` | A `RoleHandle`. |
| `guild.add_member(user, *, roles=…, nick=…)` | A `MemberActor` (the user, now in the guild). |
| `env.create_sku(name)` | A `SKUHandle`; subscription groups are generated automatically. |
| `env.seed_entitlement(sku, guild=… / user=…)` | Historical `EntitlementHandle`, without CREATE. |
| `await env.grant_entitlement(sku, guild=… / user=…)` | Live entitlement, CREATE, and settled bot reactions. |
| `await env.create_subscription(sku, user)` | Live subscription, its entitlement and events. |

!!! tip "`env.guild` is a shortcut"
    The first guild you create is available as `env.guild`, for the common single-guild
    test. `env.guild.create_text_channel(...)` reads nicely.

Live entitlement grants are deliberately async: unlike historical seeding, they deliver
a causal event and settle it. Both handles expose detached real SDK `snapshot()` models.
The grant may already be committed when settlement times out; recover by ID, do not retry.
See [SKUs & entitlements](guides/monetization.md) for lifecycle and parity boundaries.

## Actors — act as a real user

**Actors are async and permission-checked.** A `MemberActor` (returned by
`guild.add_member`) represents a human and can only do what that human physically could in
the Discord client. Every actor verb is checked against the permission engine and the
client's own constraints:

```python
await alice.send(channel, "!ping")                  # checks send_messages
await alice.slash(channel, "ban", user=target)      # checks use_application_commands + sync
await alice.click(message, label="Confirm")         # button must exist, be enabled, be visible
```

If the scenario is impossible — speaking in a channel they can't see, clicking a disabled
button, invoking an unsynced command — the actor raises a `SetupError` pointing at your
**test setup**, distinct from a bug in the bot. This is what makes permission-sensitive and
lifecycle bugs testable.

### Why actors await

Every actor verb is `async` and **waits for the bot to finish reacting** before returning.
SimCord tracks which tasks the dispatched event spawned — the handler and everything it
created, including work running on thread executors (`run_in_executor`, `asyncio.to_thread`,
aiosqlite) that schedules nothing on the event loop — and joins them all to completion. So
this is race-free with no sleeps:

```python
await alice.send(channel, "!ping")
assert channel.last_message.content == "Pong!"   # the reply is already here
```

Bot-owned work stays bot-owned across parking, timeout, cancellation, later actions, startup,
and restart. Recognized waits — `Client.wait_for` (including its `timeout=`), View/Modal
completion, View/Modal expiry timers, `discord.ext.tasks` loop intervals,
composed `gather`/`shield`/`wait`/`TaskGroup`, explicit `env.external_wait(...)`, and verified
far-future sleeps — may remain. A timer whose only job is resuming a recognized wait — a
`wait_for` deadline on a listener, a View/Modal expiry, a loop interval, a wake-up timer
scheduled inside `external_wait` — is virtual: it fires only via `env.advance_time()` or the
awaited input, never the wall clock. Verified far-future sleeps keep their real fallback, and
a View sent with no dispatchable items never registers (its expiry keeps real-time behavior).
Views whose dispatchable items are all `DynamicItem`s are covered too — expiry is identified
from the task's coroutine, not the store's dispatch table; `view.wait()` on such a view is not
recognized, so `await env.external_wait(view.wait(), reason="...")` if a bot awaits one.
Unknown waits remain active and time out. Use a reasoned, scoped declaration for external
input:

```python
await env.external_wait(stop.wait(), reason="wait for the next message")
```

Declarations are **task-scoped**, not inherited. A framework can have three distinct waits:
graph-event delivery in its caller, a lifecycle wrapper waiting for that caller to finish,
and a model/provider task waiting for external input. Declaring only the provider wait does
not make the other two safe to ignore. Declare only verified external handoffs through
the framework's public hooks; do not infer safety from coroutine names or suppress
every sibling task.

Do **not** wrap an entire `agent.run()` or lifecycle `wrap_run(handler)` in
`external_wait`. Ordinary initialization and finalization also run there, and timers
created by the declaring task become virtual. Even an ordinary initialization sleep
can then stop progressing without `env.advance_time()`. No safe generic pydantic-ai
framework adapter is established here: declaring a provider/backoff wait alone does
not solve its orchestration waits. Keep undeclared workers visible as errors rather
than weakening settlement to make the integration pass.


Successful settlement means no runnable tracked bot work remains. Public operations reject
overlap before mutating state, and teardown cancels only bot-owned work; caller tasks survive.

The actor verbs, by area:

| Area | Verbs |
| --- | --- |
| Text | `send`, `forward`, `edit`, `delete`, `typing`, `send_dm` |
| Reactions | `react`, `unreact` |
| App commands | `slash`, `context_menu`, `autocomplete` |
| Components | `click`, `select`, `submit_modal` |

Each is covered in its [guide](guides/messages.md).

## Queries — assert what happened

Queries read the resulting state, returning **real discord.py objects** wherever possible —
straight from the bot's own cache, which doubles as a check that gateway dispatch populated
it correctly. You then assert with plain Python and pytest's normal introspection; there's
no verification DSL to learn.

```python
channel.last_message                 # discord.Message | None
channel.history()                    # list[discord.Message], oldest first
channel.history(viewer=mod)          # ephemeral-aware: what `mod` would see
channel.pinned_messages()            # list[discord.Message]
guild.get_ban(target)                # ban record | None
env.errors                           # exceptions the bot swallowed
env.http_requests                    # structured REST request records
```

Interaction verbs return a richer [`InteractionResult`](api.md#simcord.InteractionResult) capturing
the full response — `acknowledged`, `deferred`, `ephemeral`, `response`, `followups`,
`modal` — see [Slash commands](guides/interactions.md).

## Browser preview state

The optional browser Preview has its own authorized structured read contract: protocol 3. A snapshot
keeps full message projections separate from the bounded `messageIndex` navigation summaries, and
records page-local publication and typed action receipts. Protocol-2 consumers must migrate explicitly;
there is no compatibility shim. See the [preview guide](guides/preview.md#structured-snapshots) for
authorization, bounded queries, capture geometry and the immutable browser status surface.


## Putting it together

```python
import discord

async def test_welcome_on_join(simcord_env):
    # Builders: arrange
    guild = simcord_env.create_guild()
    welcome = guild.create_text_channel("welcome")

    # Actor: act (joining is a builder; here the bot reacts to the join event)
    newbie = guild.add_member(simcord_env.create_user("newbie"))

    # Query: assert
    assert f"Welcome {newbie.mention}" in welcome.last_message.content
```

Builders set the stage, actors take an action, queries check the outcome. Every guide in
these docs is a variation on that loop.

## Next

- [Fixtures & configuration](guides/fixtures.md) — `simcord_env`, `simcord.run`, and options
  like `strict_sync` and `check_errors`.
- [Messages & prefix commands](guides/messages.md) — start exercising your bot.
