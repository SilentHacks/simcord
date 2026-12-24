---
title: "Test discord.py moderation and guild features"
description: "Test discord.py moderation and guild features with SimCord: bans, timeouts, audit logs, AutoMod, invites, webhooks, scheduled events, voice state, guild settings and guild outages."
---

# Moderation and guild features

This guide covers moderation (bans, timeouts, audit logs, AutoMod) and the rest of the
guild: invites, webhooks, scheduled events, voice, guild settings and outages. Each feature
runs through discord.py's own code and is permission-checked as on Discord. The examples
use this bot:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_moderation.py:bot"
    ```

## Bans, kicks and timeouts

`guild.get_ban(user)` returns the ban record or `None`:

```python
--8<-- "examples/docs/test_moderation.py:audit"
```

discord.py's `ban()` deletes the member's messages from the last day unless told
otherwise, and SimCord does delete them, in every channel and thread. Pass
`delete_message_seconds=0` if the test reads them afterwards. `bulk_ban` takes up to 200
users and reports unknown ones as failed. If it can ban nobody, it raises `HTTPException`
with code 500000.

A timed-out member can only view channels and read history until the timeout ends on
SimCord's clock:

```python
--8<-- "examples/docs/test_moderation.py:timeout"
```

Kicking, banning or removing a member disconnects them from voice first. The bot gets
`VOICE_STATE_UPDATE`, then `GUILD_MEMBER_REMOVE`.

## Audit log

Every audited change the bot makes through the API writes an entry with its reason and
the fields that changed. The bot gets `on_audit_log_entry_create`. Read entries with
discord.py's `guild.audit_logs(user=..., action=..., before=..., after=..., limit=...)`, as in
the example above, or with `guild.audit_log()` on the guild handle.

- Builders and simulated users write no entries, because they aren't the bot.
- A request that changes nothing writes no entry.
- Role changes on a member are in `entry.before.roles` and `entry.after.roles`.
- Member moves, disconnects and prunes have no target.
- Discord merges some repeated actions, such as moves, into one entry. SimCord writes one
  entry each time.

discord.py 2.7.1 doesn't know action 16 (channel positions) or 33 (role positions).
`entry.action` is `AuditLogAction.unknown_16` or `unknown_33`, and reading `entry.target`
raises `TypeError` inside discord.py. A bot that reorders channels or roles and then
reads the log must skip those entries:

```python
--8<-- "examples/docs/test_moderation.py:unknown-actions"
```

## AutoMod

Keyword and mention-spam rules run when a member sends or edits a message, never on the
bot's own messages. A blocked message appears nowhere:

```python
--8<-- "examples/docs/test_moderation.py:automod"
```

- Keywords follow Discord's wildcards: `word` matches the whole word, `*word*` anywhere,
  `word*` and `*word` as a prefix or suffix.
- `regex_patterns` and `allow_list` work. A pattern that Python's `re` can't run the way
  Discord's engine does raises `UnsupportedField`.
- Exempt roles and channels are respected. A blocked edit leaves the message as it was.
- A timeout action times the member out. A send-alert action posts an
  `auto_moderation_action` message in the alert channel, and the bot can read its embed
  only with the `message_content` intent.
- Discord's rule limits apply, such as six keyword rules per guild.
- Preset, spam and member-profile rules raise `UnsupportedField`, because Discord doesn't
  publish what they match.

## Invites

Invites with a `max_age` expire on SimCord's clock. `max_age=0` never expires:

```python
--8<-- "examples/docs/test_moderation.py:invite"
```

`guild.invites()` lists a guild's invites for assertions. `fetch_invite(...,
with_counts=True)` includes member counts. The online count is always 0, because SimCord
doesn't simulate presence. `guild.set_vanity_url(code)` gives the guild a vanity invite.

## Webhooks and who sent a message

Moderation bots often treat people, other bots and webhooks differently. A test can produce
each one:

```python
--8<-- "examples/docs/test_moderation.py:sources"
```

- A user created with `bot=True` sends messages with `author.bot` set and no `webhook_id`.
  `create_user` also takes `system=True`, `global_name`, `discriminator` and
  `public_flags` (for badges such as `verified_bot`).
- `guild.create_webhook(channel, name)` makes a webhook that belongs to another service.
  Its messages have `author.bot` and `webhook_id` set, and `send(username=...)` overrides
  the name. It ignores components unless the request sets `with_components`, and then
  accepts only non-interactive ones. Its `.url` works with `discord.Webhook.from_url`.
- A webhook the bot creates belongs to the bot's application and accepts any component,
  including buttons the bot handles.

A webhook posts to a thread when given `thread=`. A forum webhook needs `thread=` or
`thread_name=`, and `thread_name=` starts a new post.

Following an announcement channel installs a `channel_follower` webhook and posts the
"has added … to this channel" notice. Publishing a message then copies it to every
follower. Buttons on a copy raise `NotImplementedError`.

## Scheduled events and stages

```python
event = await bot_guild.create_scheduled_event(
    name="Community meetup",
    start_time=start,
    end_time=end,
    entity_type=discord.EntityType.external,
    location="Online",
)
await alice.subscribe_event(event)  # fires on_scheduled_event_user_add
```

`guild.create_scheduled_event(...)` creates one during setup. External events need
`location` and `end_time`; voice and stage events need `channel=`. An event goes from
scheduled to active or cancelled, and from active to completed. Editing a finished event
fails with 180000. Subscribing twice doesn't fire a second event.

On a stage, the bot raises its hand with `guild.me.request_to_speak()` and invites a
member to speak with `member.edit(suppress=False)`. Fetching a stage that isn't live fails
with 10067.

## Voice

SimCord tracks who is connected where and whether they are muted or deafened. It never
handles audio:

```python
voice = guild.create_voice_channel("Voice chat", user_limit=10)
await alice.join_voice(voice, self_mute=True)  # fires on_voice_state_update
await alice.set_voice(self_deaf=True)
await alice.leave_voice()
```

The bot can server-mute (`member.edit(mute=True)`) and move members
(`member.move_to(channel)`). Joining a full channel raises `SetupError`.
`guild.voice_states()` shows the current state for assertions. Deleting a voice channel
disconnects everyone in it.

## Emojis, stickers and cleanup

- `guild.create_emoji(name)` and `guild.create_sticker(name, tags=...)` add them during
  setup. The bot's own `create_custom_emoji` and `create_sticker` work too. Emoji images
  aren't stored.
- `channel.purge()` and `delete_messages()` remove 2 to 100 messages with one bulk event.
  Messages older than two weeks, duplicates and DMs are refused, as on Discord. Join,
  rename and thread starter notices are left behind because nobody can delete them.
- `message.clear_reactions()` and `clear_reaction(emoji)` send the matching events.

## Guild settings

`env.create_guild` takes the settings a bot reads, so a test doesn't need an edit to set
them up:

```python
guild = env.create_guild(
    "Book club",
    owner=env.create_user("owner"),
    created_at=env.now() - datetime.timedelta(days=60),
    description="Monthly reading",
    verification_level=discord.VerificationLevel.high,
    preferred_locale="en-GB",
)
```

`created_at=` (or a fixed `id=`) on `create_user` and `create_guild` controls account and
server age for age checks, without moving the clock. The bot can create channels and edit
the guild at runtime. `Guild.edit()` refuses a system, rules, updates or AFK channel from
another guild (50035). Bots can't create or delete guilds on Discord, so
`Client.create_guild()` and `Guild.delete()` raise `RouteNotImplemented`. Use
`env.create_guild()`.

## Guild outages

To test a bot that pauses work while a guild is unavailable, mark the guild unavailable and
check which requests the bot tried to make:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_outages.py:bot"
    ```

```python
--8<-- "examples/docs/test_outages.py:outage"
```

Check `env.http_requests` rather than delivered messages. A bot that keeps sending and
catches the error hasn't paused, and an exception can stop a `tasks.loop` without
appearing in `env.errors`.

- `set_unavailable()` sends `on_guild_unavailable`, and `set_available()` sends
  `on_guild_available`. Both wait for the bot to finish. The guild stays in the bot's
  cache. Repeating the current state does nothing.
- During an outage, events for the guild are dropped (shown as `DROPPED` in the
  transcript) and not replayed. Simulated users and fixture webhooks raise `SetupError`.
  DMs and other guilds carry on.
- The bot's requests to that guild raise `simcord.UnavailableGuildRequest` by default,
  because Discord doesn't document what it returns. `allow_requests=True` lets them through,
  for a gateway-only outage. That choice belongs to the test (SimCord policy).
  Member-list requests over the gateway always fail.
- [`env.inject_error`](diagnostics.md#make-discord-fail) rules still apply and survive
  recovery. Clear them with `env.clear_injected_errors(guild=...)` before
  `set_available()`.
- On recovery the bot gets the current guild. discord.py merges it into its cache, so
  members or channels removed during the outage can stay cached. Re-fetch if that matters.
- To start with a guild already down, create it with `unavailable=True` (and optionally
  `allow_requests=True`) on an `Env` you build yourself, before `await env.start()`. The
  outage survives `env.restart_bot()`.
- `await guild.remove_bot()` removes the bot from a guild, even during an outage.
