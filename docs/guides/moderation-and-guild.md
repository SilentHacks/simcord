---
title: "Audit logs, polls, events, voice & more"
description: "Test the extended Discord surface with SimCord — audit logs, polls, scheduled events, voice state, invites, emojis/stickers and auto-moderation — all in-process with real discord.py code paths."
---

# Audit logs, polls, events, voice & more

SimCord covers the extended guild surface most real bots reach for. Every feature is
driven through real discord.py code paths and is permission-checked exactly as on Discord.

## Audit logs

Privileged actions the bot performs over the API — bans, kicks, and changes to roles, members,
channels, overwrites, threads, invites, webhooks, emojis, stickers, stages, scheduled events and
auto-moderation rules — are recorded in the guild audit log and announced via
`on_audit_log_entry_create`. A request that changes nothing writes no entry. (Omnipotent test setup through builders is *not* logged, just as
Discord only logs real API actions.) The reason a bot passes is captured too:

```python
guild = env.bot.get_guild(env.guild.id)
await guild.get_member(target.id).ban(reason="spam")

entries = [e async for e in guild.audit_logs(action=discord.AuditLogAction.ban)]
assert entries[0].target.id == target.id
assert entries[0].reason == "spam"
```

`guild.audit_logs()` supports `user=`, `action=`, `before`/`after` and `limit` filtering.
For assertions you can also read `env.guild.audit_log()` directly.

## Polls

A bot sends a poll like any message; a user votes with `actor.vote`:

```python
poll = discord.Poll(question="Lunch?", duration=datetime.timedelta(hours=1))
poll.add_answer(text="Pizza"); poll.add_answer(text="Sushi")
message = await env.bot.get_channel(channel.id).send(poll=poll)

await alice.vote(message, answer=1)        # fires MESSAGE_POLL_VOTE_ADD
await alice.remove_vote(message, answer=1)
```

Polls finalize when their deadline passes — either explicitly (`await message.end_poll()`) or
by fast-forwarding the virtual clock with `env.advance_time(...)`.

## Scheduled events

```python
event = await guild.create_scheduled_event(
    name="Community Meetup", start_time=start, end_time=end,
    entity_type=discord.EntityType.external, location="Online",
)
await alice.subscribe_event(event.id)      # fires GUILD_SCHEDULED_EVENT_USER_ADD
```

Voice/stage events take a `channel=`; external events require `location` and `end_time`.

## Voice state (state only — never audio)

SimCord models who is connected where, plus mute/deaf — it never touches audio.

```python
voice = env.guild.create_voice_channel("General Voice")
await alice.join_voice(voice, self_mute=True)   # fires VOICE_STATE_UPDATE
await guild.get_member(alice.id).edit(mute=True) # server mute
await guild.get_member(alice.id).move_to(other)  # move (audit-logged)
await alice.leave_voice()
```

## Invites, emojis & stickers

```python
invite = await env.bot.get_channel(channel.id).create_invite(max_uses=5)
emoji  = await guild.create_custom_emoji(name="party", image=png_bytes)
sticker = env.guild.create_sticker("wave", tags="wave")  # builder setup
```

Create/list/fetch/delete all work and fire the matching gateway events
(`INVITE_CREATE`/`INVITE_DELETE`, `GUILD_EMOJIS_UPDATE`, `GUILD_STICKERS_UPDATE`).

## Auto-moderation

Rules are checked when a member sends or edits a message, never on the bot's own. A `block_message` action drops the message and
fires `AUTO_MODERATION_ACTION_EXECUTION`:

```python
await guild.create_automod_rule(
    name="No badwords",
    event_type=discord.AutoModRuleEventType.message_send,
    trigger=discord.AutoModTrigger(
        type=discord.AutoModRuleTriggerType.keyword, keyword_filter=["badword"]
    ),
    actions=[discord.AutoModRuleAction(custom_message="blocked")],
    enabled=True,
)

await alice.send(channel, "contains a badword")  # blocked — appears nowhere
assert channel.history() == []
```

Keywords follow Discord's wildcard rules: a bare `badword` matches only as a whole word,
while `*badword*` matches it as a substring anywhere (and `badword*` / `*badword` match as
a prefix / suffix). `regex_patterns` run too, and `allow_list` excuses the words it covers.
Mention-spam rules (`AutoModRuleTriggerType.mention_spam` with a
`mention_limit`) block a message whose user/role mention count exceeds the limit. Exempt
roles and channels are honored; rules in a guild without auto-mod have zero effect. A
send-alert action posts the member's text to the alert channel as a `Message` of type
`auto_moderation_action`; the bot sees its embed only with the `message_content` intent.
A timeout action times the member out. Preset and spam rules raise
`UnsupportedField`, because Discord does not publish what they match; so do member-profile rules,
because SimCord does not check profiles.

## Bulk message deletion

`TextChannel.purge()` and `delete_messages()` remove up to 100 messages with one
`MESSAGE_DELETE_BULK` event and a bulk-delete audit entry:

```python
channel = env.bot.get_channel(general.id)
await channel.delete_messages(recent_messages)   # 2–100 at once
```

## Reaction clearing

```python
message = await channel.fetch_message(mid)
await message.clear_reactions()        # MESSAGE_REACTION_REMOVE_ALL
await message.clear_reaction("👍")     # MESSAGE_REACTION_REMOVE_EMOJI
```

## Guilds & channels at runtime

The bot can create and edit guilds and channels mid-test, not just the omnipotent
builder — both go through the same backend, so `CHANNEL_CREATE` / `GUILD_UPDATE` reach
the cache:

```python
guild = env.bot.get_guild(env.guild.id)
await guild.create_text_channel("runtime")       # POST /guilds/{id}/channels
await guild.edit(name="Renamed")                  # GUILD_UPDATE, audit-logged
members = [m async for m in guild.fetch_members(limit=None)]
```

Builders still create the channel kinds your test needs up front:

```python
env.guild.create_voice_channel("General Voice", user_limit=10)
env.guild.create_stage_channel("Town Hall")
env.guild.create_category("Community")
env.guild.create_forum_channel("help")
```

## Guild outages

Use the gateway lifecycle to test a bot that pauses notifications on
`on_guild_unavailable` and resumes on `on_guild_available`. Assert **attempted**
writes, not just delivered messages: a bot that keeps sending but catches the
error has not paused.
An unhandled exception can stop a `discord.ext.tasks` loop without appearing
in `env.errors`, so assert on `env.http_requests`.

```python
async def test_delivery_pauses_during_outage(simcord_env):
    env = simcord_env
    down = env.create_guild("First", shard_id=0)
    healthy = env.create_guild("Second", shard_id=0)
    first = down.create_text_channel("alerts")
    second = healthy.create_text_channel("alerts")
    # Register first.id and second.id as destinations in your bot's test setup.

    def posts_since(start):
        return [r.path for r in env.http_requests[start:] if r.method == "POST"]

    start = len(env.http_requests)
    await down.set_unavailable(allow_requests=True)
    await env.bot.deliver_notifications()  # Run one delivery cycle in your bot.
    assert posts_since(start) == [f"/channels/{second.id}/messages"]

    start = len(env.http_requests)
    await down.set_available()
    await env.bot.deliver_notifications()
    assert posts_since(start) == [
        f"/channels/{first.id}/messages",
        f"/channels/{second.id}/messages",
    ]
```

The transition methods settle bot work, including any member chunking on
recovery. Repeating the current state emits no new event. Calling
`set_unavailable()` again while the guild is down updates `allow_requests`;
`set_available()` clears it. Unavailability does not remove the guild from
the bot's cache. Use `await guild.remove_bot()` for a test-driven removal,
including during an outage.

For an outage at startup, create the guild with `unavailable=True` before
`await env.start()` on a manually created `simcord.Env`. The bot receives a
stub instead of the full guild until recovery. Add `allow_requests=True` to
`create_guild()` for a gateway-only outage at startup. Both the outage and
its request setting survive `env.restart_bot()` and shard reconnects.
To seed a stored webhook subscription before startup, create it with
`down.create_webhook(channel)` and store the returned handle's `.url` for
`discord.Webhook.from_url()`, even if the guild starts unavailable.

### What the simulation models

- **Gateway:** SimCord follows Discord's documented outage and recovery events.
  At startup it sends `READY` with guild stubs, then a `GUILD_DELETE` with
  `unavailable: true` for each already-down guild instead of an available
  `GUILD_CREATE`. This models a fresh session, not a resume or suspended membership.
- **Activity during an outage:** ordinary events for the guild show up as
  `DROPPED` in `env.transcript()` and are not replayed. Simulated user actions
  and fixture webhook sends raise `SetupError`; Preview uses its access-denied
  view. DMs and other guilds still work.
- **REST:** Discord does not document a per-guild outage response. By default,
  guild-owned REST calls, including webhook and in-flight interaction requests,
  raise `simcord.UnavailableGuildRequest` rather than a Discord HTTP exception.
  Use `allow_requests=True` to let them route normally during a gateway-only
  outage, as in the example above. This is a choice made by the test, not
  documented Discord behavior. For requests that span multiple guilds, every
  unavailable guild involved must allow requests.
- **Faults:** Matching `env.inject_error` rules take precedence with or without
  `allow_requests=True`. Combine the flag with a fault on a write route to
  model read-only access, or use
  `env.inject_error("POST", "/webhooks/*", guild=down, status=503, times=None)`
  to fail webhook delivery throughout the outage without blocking other requests.
  Faults do not clear on recovery. Call `env.clear_injected_errors(guild=down)`
  before `await down.set_available()` so recovery handlers can send again.
  Gateway member requests still raise `UnavailableGuildRequest`, even when
  HTTP requests are allowed.
- **Reconciliation:** Fixture builders and allowed bot requests can still
  change state. Recovery sends the current guild payload. discord.py merges it
  into the warm cache, so removed members, channels, or threads can remain
  cached. Re-fetch authoritative state if your bot needs to detect removals.

## Forum posts

A forum post is a thread with a mandatory starter message:

```python
forum = env.bot.get_channel(help_forum.id)
await forum.edit(available_tags=[discord.ForumTag(name="bug")])
thread, message = await forum.create_thread(name="It crashes", content="stack trace…")
```

## Webhooks

Beyond create + execute, webhooks can be fetched, edited and deleted (by id or token),
and listed per guild:

```python
hook = await channel.create_webhook(name="Announcer")
await hook.edit(name="News")
await hook.delete()
hooks = await guild.webhooks()
```

## Bot, system & webhook message sources

A moderation bot usually branches on *who* sent a message — delete a human's
message, but leave a bot's, an integration's webhook post, or a system notice
alone. SimCord lets a test produce each source faithfully.

A **bot/application account** is just a user created with `bot=True`; messages it
posts arrive with `message.author.bot` set (and no `webhook_id`):

```python
app = env.guild.add_member(env.create_user("ReactionRoles", bot=True))
msg = await app.send(channel, "pick a role")
assert msg.author.bot and msg.webhook_id is None
```

`create_user` seeds the rest of the account surface too — `system=True` for an
official Discord account, `global_name` for a display name distinct from the
username, `discriminator` for legacy tags, and `public_flags` for badges:

```python
verified = env.create_user(
    "GoodBot", bot=True, public_flags=discord.PublicUserFlags(verified_bot=True)
)
```

A **webhook** is a different source: its messages have `author.bot` True *and*
`message.webhook_id` set. Create one on a channel and post through it as another
service would. It belongs to the guild owner, not to your bot's application:

```python
hook = env.guild.create_webhook(channel, "CI")
msg = await hook.send(embed=discord.Embed(title="Build passed"), username="CI Bot")
assert msg.webhook_id == hook.id and msg.author.bot
assert msg.author.name == "CI Bot"   # per-message username override
```

So a "delete everything except bots and webhooks" rule can be tested against all
three rows at once:

```python
human = await env.guild.add_member(env.create_user("spammer")).send(channel, "spam")
botmsg = await app.send(channel, "ok")
hookmsg = await hook.send("ok")
# human.author.bot is False; botmsg/hookmsg.author.bot is True; only hookmsg has a webhook_id
```

## Guild settings up front

`create_guild` seeds the settings a bot reads off `discord.Guild`, so you don't
have to drive an edit just to arrange state:

```python
guild = env.create_guild(
    "My Server",
    owner=env.create_user("Boss", created_at=env.now() - timedelta(days=90)),
    created_at=env.now() - timedelta(days=60),
    description="a community",
    verification_level=discord.VerificationLevel.high,
    notifications=discord.NotificationLevel.only_mentions,
    content_filter=discord.ContentFilter.all_members,
    preferred_locale="en-GB",
    afk_timeout=900,
)
```

Pass `created_at=` (a timezone-aware `datetime`) or `id=` (mutually exclusive) to
`create_user()` or `create_guild()` to control `user.created_at` / `guild.created_at`
for account-age and server-age checks without shifting `env.now()`.

## Stage request-to-speak

```python
await guild.get_member(alice.id).edit(suppress=False)  # invite alice to speak
await guild.me.request_to_speak()                       # the bot raises its hand
```
