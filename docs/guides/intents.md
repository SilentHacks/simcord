---
title: "Test discord.py gateway events and intents"
description: "SimCord applies gateway intents the way Discord does: events outside your intents are dropped, message content is hidden without the message_content intent, and members arrive through real chunking. The 'works in tests, deaf in production' bug fails your tests."
---

# Gateway events and intents

Discord sends a bot only the events its intents ask for, and hides message content unless
the bot has the `message_content` intent. SimCord does the same. A bot whose intents are
wrong behaves in tests as it would in production.

## A bot without `message_content`

The most common intent bug is a prefix-command bot built with `Intents.default()`. It
receives every message with empty content, so no command ever runs:

```python
--8<-- "examples/docs/test_intents.py:censored"
```

The transcript shows why:

```text
GATEWAY  MESSAGE_CREATE               author=alice content='!ping' ...
CENSORED MESSAGE_CREATE               'content hidden: requires the message_content intent'
```

This example uses [`simcord.run`](fixtures.md#without-pytest) so each test can build its
bot with different intents. The `simcord_env` fixture works the same way.

## Which events need which intent

| Events | Intent |
| --- | --- |
| `GUILD_*`, `CHANNEL_*`, `THREAD_*`, role events | `guilds` |
| `GUILD_MEMBER_ADD`, `_UPDATE`, `_REMOVE` | `members` (privileged) |
| `MESSAGE_CREATE`, `_UPDATE`, `_DELETE` | `guild_messages` or `dm_messages` |
| `MESSAGE_REACTION_*` | `guild_reactions` or `dm_reactions` |
| `TYPING_START` | `guild_typing` or `dm_typing` |
| `PRESENCE_UPDATE` | `presences` (privileged) |

`READY`, `INTERACTION_CREATE` and `GUILD_MEMBERS_CHUNK` always arrive. An event the bot
doesn't get appears in the transcript as `DROPPED`, with the intent it needed.

## What `message_content` hides

Without the intent, a message reaches the bot with empty `content`, no embeds,
attachments or components, and no poll. These stay readable anyway:

- DMs;
- the bot's own messages;
- messages that mention the bot directly (not through a role or `@everyone`);
- replies to the bot's ordinary messages that ping it.

Commands' options and modal values aren't message content, so slash commands work without
the intent. Your test's own view isn't hidden: what `alice.send` returns,
`channel.history()` and the transcript show the full message. To check what the bot saw,
assert on what the bot did.

## Privileged intents and the developer portal

On Discord, a privileged intent (`members`, `presences`, `message_content`) has to be
switched on in the developer portal, or the connection is refused. By default SimCord acts
as if all three are switched on. Pass `approved_intents` to say which ones are:

```python
--8<-- "examples/docs/test_intents.py:portal"
```

The portal setting also controls REST. A bot that doesn't ask for `message_content` on
the gateway, but has it approved in the portal, still reads content when it fetches
messages:

| Gateway intent | Approved in portal | Gateway messages | Fetched messages |
| --- | --- | --- | --- |
| no | no | hidden | hidden |
| no | yes | hidden | readable |
| yes | yes | readable | readable |
| yes | no | startup fails with `PrivilegedIntentsRequired` | |

Pass `approved_intents=discord.Intents.none()` for the first row.

## Member lists

As on Discord, the guild the bot receives at startup lists only the bot itself. With the
`members` intent, discord.py requests the rest, and SimCord answers the way Discord does.
`guild.chunk()`, `guild.query_members(query=...)` (a case-insensitive prefix match on
username and nickname) and `query_members(user_ids=...)` all work:

```python
--8<-- "examples/docs/test_intents.py:chunking"
```

Without the `members` intent, other members never enter the bot's cache.
`guild.get_member(...)` returns `None` for everyone but the bot, and so does
`member_actor.member` in a test. Fetch members over REST, or turn the intent on.

With the `members` intent, building a guild needs the event loop, so create guilds inside
an `async def` test or fixture.
