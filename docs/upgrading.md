---
title: "Upgrading SimCord"
description: "Upgrade to SimCord 5.0 by symptom: what to change when a test now fails with Forbidden, HTTPException or NotFound, sees more events, or gets a list in a different order. Older migrations follow."
---

# Upgrading

## To 5.0

SimCord 5.0 behaves more like Discord in many places. Most tests keep passing. The ones
that fail were usually relying on something Discord wouldn't allow or wouldn't do. Find
what you see below. The [changelog](changelog.md) has the full list.

### A test now fails with `Forbidden`

Requests now need the permissions Discord asks for. Grant the bot what's listed for the
area:

| Area | Needs |
| --- | --- |
| Reading bans | `ban_members` or `view_audit_log` |
| Estimating or running a prune | `manage_guild` and `kick_members` |
| Listing a server's invites | `manage_guild` or `view_audit_log` (usage details need `manage_guild`) |
| Deleting an invite | `manage_channels` or `manage_guild` |
| Creating an emoji or sticker | `create_expressions`, which also covers editing or deleting the bot's own; others need `manage_expressions` |
| Fetching another member's voice state | `connect` |
| Starting, editing or ending a stage | `manage_channels`, `mute_members` and `move_members` |
| Creating a scheduled event | `create_events`, plus `connect` in a voice channel or the stage permissions in a stage; changing others' events needs `manage_events` |
| An AutoMod rule with a timeout action | `moderate_members` |
| Editing or deleting channel overwrites | `manage_roles`; see below |
| In a locked thread: editing messages or the thread | `manage_threads` |
| A thread's slowmode, or a forum's moderated tags | `manage_threads` |
| AutoMod alert messages | `manage_messages` |
| A hidden channel's webhooks | `manage_webhooks` (otherwise `50013`); the bot can always fetch its own application's webhooks |
| Suppressing someone in voice | A stage channel |

For overwrites: someone without Administrator can't put `manage_roles` in an overwrite, and
can only allow or deny permissions they have in the guild (or, for an existing channel, in
its category). A `manage_roles` overwrite for the bot on an existing channel lifts both
limits.

Some messages can't be deleted at all, and fail with `50021`: "added a member", rename and
thread starter notices. Skip messages whose `type.is_deletable()` is false. Publishing a
system message also fails with `50021`.

Listing members also needs the members intent to be
[approved](guides/intents.md#privileged-intents-and-the-developer-portal). Scheduled events in
channels the bot can't see are left out.

### A test now fails with `HTTPException` (`400`)

The bot is held to Discord's limits and refusals. Change the test to stay within them, or
expect the error:

- Missing required fields, malformed IDs and cursors, conflicting history cursors and
  out-of-range limits: `50035`, without changing anything.
- Commands: more than 100 slash, 15 user or 15 message commands in one scope (`30032`);
  more than 25 choices, names, descriptions or choice values that are too long, or more
  than 8,000 characters in one command (`50035`).
- Interaction responses: a response type that doesn't suit the interaction, such as a
  component defer for a slash command, and more than 25 autocomplete choices are refused.
  The bot can still answer afterwards.
- Counts: the 16th webhook in a channel (`30007`), and similar limits for reactions, roles,
  channels, attachments, pins, invites, events, tags and overwrites; see
  [limits](parity-matrix.md#limits). Names: a webhook name containing "discord" (`50035`),
  and rules for invite uses, stage topics, AFK times, server and role names. Set up larger
  worlds with builders such as `guild.create_webhook()`, which have no limits.
- Messages: replying to a deleted message (unless `fail_if_not_exists=False`, which sends
  an ordinary message), replying to an ephemeral message, editing a poll message, bulk
  deleting duplicates, messages older than two weeks or messages in a DM, and reacting with
  text that isn't an emoji.
- Threads: a second thread on one message, threads inside threads or voice channels,
  unknown tags, undocumented archive durations, and a parent that isn't a category.
- `Guild.edit()` with a system, rules, updates or AFK channel from another server, or an
  AFK channel that isn't a voice channel (`50035`).
- AutoMod: an alert channel that doesn't exist, or is a category or forum (`50035`); more
  rules than Discord allows, such as a seventh keyword rule.
- Scheduled events go only from scheduled to active or cancelled, and from active to
  completed. A finished event can't be edited (`180000`). Start an event before ending it.
- Stages: fetching one that isn't live fails with `10067` instead of `10003`; a second stage
  in a channel fails with `150006` instead of `50035`.
- Bulk bans: at most 200 users. Unknown users are reported as failed; banning nobody
  raises `HTTPException` (`500000`).
- Moving channels: more than one channel changing category fails with `40009`.
  `lock_permissions` is honoured and needs `manage_roles`.

### A test now fails with `NotFound`

- Deleting a channel now removes its webhooks (`10015`), invites, threads (with their
  messages), scheduled events, voice states, and references to it in guild settings,
  AutoMod and command permissions. Deleting a category keeps its children and their
  overwrites, and sends `CHANNEL_UPDATE` for each.
- Invites with a `max_age` expire when the test advances the clock past it. Create the
  invite with `max_age=0` to keep it.
- `guild.set_command_permissions(command, {})` clears the overrides, so fetching them
  afterwards raises `NotFound` (`10066`).
- Requests naming another application's ID on monetization and server command permission
  routes raise `NotFound` (`10002`).
- Leaving a guild removes its webhooks, invites, stages, voice states, guild commands and
  command permissions. Deleting a role removes it from overwrites, emoji role lists,
  AutoMod `exempt_roles` and command permissions. Deleting a command, or dropping it in a
  sync, removes its permission overrides. Renaming it with `AppCommand.edit()` keeps
  them, but syncing it under a new name creates a new command without them.

A closed DM is no longer gone: sending to that user again uses the same channel and its
history. Tests that expected a new channel ID or `NotFound` need updating.

### A test now fails with `RouteNotImplemented`, `UnsupportedField` or `NotImplementedError`

| You call | Now |
| --- | --- |
| `Client.create_guild()`, `Guild.delete()` | `RouteNotImplemented`: bots can't do this on Discord. Use `env.create_guild()`. |
| `GET /guilds/{id}/roles/member-counts`, `GET /guilds/{id}/members/search` | `RouteNotImplemented` |
| Any other route with another application's ID | `RouteNotImplemented` |
| Any REST query option SimCord doesn't know | `UnsupportedField` |
| An AutoMod rule with a preset, spam or member-profile trigger, or a regex Python can't run like Discord | `UnsupportedField`. Use a keyword or mention-spam rule. |
| Creating a media channel | `UnsupportedField` |
| A raw deferred response that also has `content` or other message fields | `UnsupportedField` |
| Publishing a poll to following channels | `UnsupportedField` |
| A button or menu in an archived thread, or on a copy published to a following channel | `NotImplementedError` |

### A test now fails with `SetupError` or `BackendError`

- Simulated members wait out slowmode: a quick second message raises `BackendError`
  (`20016`) unless they have `bypass_slowmode`. Use `env.advance_time(...)` between
  messages, or grant the permission. The bot isn't held back.
- A simulated member can't join a full voice channel (`SetupError`) without
  `move_members`.
- `guild.set_command_permissions` takes at most 100 targets and raises `SetupError` beyond.

### An AutoMod rule does nothing

New rules are off unless created with `enabled=True`.

### A thread is suddenly archived

Threads now archive themselves on the simulated clock, `auto_archive_duration` after their
last activity: one day by default, three days for forum posts. A test that advances time
past that sees `THREAD_UPDATE` and an archived thread.

In an archived thread, simulated members can no longer edit, react, pin or use commands,
voting is refused, and the bot can't change the thread without unarchiving it in the same
edit. Send a message first, pin the post, unarchive it, or create the thread with a longer
duration.
Archiving also unpins a forum post. Deleting an archived thread reaches the bot as
`on_raw_thread_delete`. See [auto-archiving](guides/threads-reactions-dms.md#auto-archiving).

### A thread or webhook message is somewhere else

- `create_thread()` without a type makes a private thread, as on Discord. Ask for a public
  one if the test needs it. `invitable=False` is kept and enforced, and a private thread's creator can remove
  members.
- Webhooks post where they're told to: `thread=` sends to, fetches from, edits and deletes
  in that thread, and wakes it if archived. A thread of another channel is refused. A
  forum's webhook needs `thread=` or `thread_name=`; `thread_name=` starts a real post.
  Look for these messages in the thread, not the parent.

### A list comes back in a different order

Every paged list now follows its cursors, limit and documented order: archived threads,
pins, thread members, reactions, poll voters, bans, event subscribers and message history.

- Archived threads and pins come newest first.
- `history(after=...)` no longer skips messages after the first page.
- `Guild.active_threads()` leaves out threads the bot can't see.
- `Thread.fetch_members()` needs the members intent.

Tests that expected creation order may need a different expected order.

### The audit log has more or different entries

Every audited change the bot makes is now logged, including channel overwrites, its own
nickname, invites, webhooks, emojis, stickers, stages, threads, AutoMod rules and channel
and role positions. Entries list only changed fields, a request that changes nothing writes
no entry, and thread changes are logged as thread actions.

- Role changes are in `entry.before.roles` and `entry.after.roles`, not
  `options["$add"]` and `options["$remove"]`.
- Member moves, disconnects and prunes have no target.
- Position changes are actions 16 and 33, which discord.py 2.7.1 doesn't know; see
  [the audit log](guides/moderation-and-guild.md#audit-log).

### A test sees more messages or events

| Extra | From |
| --- | --- |
| A "has added … to this channel" notice, a `channel_follower` webhook without a token | `TextChannel.follow()` |
| A starter message, `on_message_edit` for the source message, `message.thread` | Starting a thread from a message |
| A notice in the thread | Adding or removing someone from a thread |
| `THREAD_CREATE` | Joining a thread |
| `on_message_edit` and an audit entry | Pinning or unpinning |
| A message in the alert channel; `alert_system_message_id` and `message_id` in `on_automod_action` | AutoMod alert actions |
| `GUILD_MEMBER_UPDATE` per member and `CHANNEL_UPDATE` per channel, before `GUILD_ROLE_DELETE` | Deleting a role |
| `VOICE_STATE_UPDATE` with `channel_id=None` before the removal | Kicking, banning, pruning or removing a member; deleting a voice or stage channel |
| `WEBHOOKS_UPDATE` | Creating a webhook (also for channels the bot can't see) |
| `on_raw_app_command_permissions_update` | Replacing command permissions |
| `on_guild_update` | `guild.set_vanity_url()` |

Fewer:

- Renaming a channel no longer posts a message; only renaming a thread does.
- Creating a private or announcement thread no longer posts a notice in the parent.
- Subscribing to an event twice, or unsubscribing without a subscription, fires nothing.
- `purge()` leaves join, rename and starter notices behind.

### A listener no longer fires

Events now follow Discord's intent and permission rules. Grant what the listener needs:

| Event | Needs |
| --- | --- |
| Invite events | `manage_channels` |
| Audit log entry events | `view_audit_log` |
| Ban events | `ban_members` or `view_audit_log` |
| AutoMod events | `manage_guild` |
| Other members joining or leaving a thread (`THREAD_MEMBERS_UPDATE`) | The members intent |

The bot's own `GUILD_MEMBER_UPDATE` now arrives without the members intent. Without
`message_content`, AutoMod action events have empty `content` and `matched_content`.
Ephemeral message events follow `dm_messages` and have no `guild_id` or `member`.

### A banned member's messages are gone

Banning now deletes what the member wrote in the last `delete_message_seconds`, in every
channel and thread. discord.py asks for one day unless told otherwise, so pass
`delete_message_seconds=0` if the test reads those messages afterwards.

### A field has a different value or name

- Context menu replies: use `message.interaction_metadata.target_user` (user commands) and
  `target_message_id` (message commands), not the raw `target_id`, `target_type` or
  `target_channel_id` keys.
- A reply, thread starter or message-command response whose original was deleted has a
  `DeletedReferencedMessage` in `reference.resolved`. "Pinned a message" notices carry only
  the original's ID.
- Edited and published messages keep the bot's reactions (`Reaction.me`).
- A forum post and its first message share one ID; the first message isn't counted, and
  deleting a message lowers `message_count` but not `total_message_sent`.
- Interactions report the user's locale and the guild's `preferred_locale`, not always
  `en-US`. `interaction.guild_locale` is `None` in DMs.
- `interaction.is_guild_integration()` is true in servers. Responses and followups have
  `Message.application_id`.
- Webhooks made with `guild.create_webhook` belong to the guild owner and have no
  `application_id`; they ignore components sent without `with_components`, and take only
  non-interactive components with it. Webhooks the bot creates carry its
  `application_id` and accept every component.
- A webhook fetched or edited with its token has no `user`. Renaming a webhook renames the
  messages it sends afterwards.
- Servers and invites carry member counts (`with_counts=True`), `invite.guild`,
  `guild.vanity_url_code` and a bot role `guild.self_role` finds. The online count is 0.
  A role created over raw HTTP without `permissions` starts with those of `@everyone`.
- `on_typing` reports the simulated time, not 1 January 1970.
- A pin reports when it was pinned, and `Thread.me` survives a restart. Webhook sends
  with files always return the message.
- Ephemeral sends no longer change `channel.last_message_id`, and bulk deletes skip them.
- `execution.content` no longer ends in a newline. A whole-word keyword no longer matches
  inside a word with accented letters.
- Sending with a repeated `nonce=` within five minutes returns the first message.
- Calling `router.dispatch` directly for an incoming webhook or interaction callback
  returns `204 No Content` unless you pass `params={"wait": True}` or
  `params={"with_response": 1}`.

### New in 5.0

- [Subscriptions](guides/monetization.md#subscriptions) with `env.create_subscription()`.
  Use `SKU.subscriptions()`, not `SKU.fetch_subscription()`.
- [Command permissions](guides/testing-slash-commands.md#set-command-permissions): fetch
  every override in a guild and target `guild.all_channels`.
- AutoMod regexes, allow lists, timeouts and checks on edits (a blocked edit leaves the
  message as it was).
- Moderators can suppress embeds on other people's messages.
- [Channel following](parity-matrix.md#following-announcement-channels).
- `channel.clone()` and channel defaults for new threads and posts.
- `created_at=` for `env.create_user()` and `env.create_guild()`, and `id=` for
  `env.create_user()`.
- User locales: `env.create_user(..., locale="de")` or `set_locale()`.
- Thread auto-archiving and webhook components, described above.

## To 4.0

4.0 brought permissions and validation closer to Discord, with no way to keep the old
behaviour.

- Pinning needs `pin_messages`; `manage_messages` alone no longer allows it.
- The bot's cache sees channels it can't view as `___hidden___` with neutral details, and
  `Guild.fetch_channels()` leaves them out. Read their real names from your
  `ChannelHandle`. Role and overwrite changes show or hide channels without a restart. For
  other members' access, use `env.explain_permissions(member, channel)`.
- Announcement threads have type `news_thread` and inherit their parent's permissions.
- Sending checks embed, upload, poll and reply permissions. Reactions no longer need read
  history; pin lists without it are empty. Text in voice and stage channels needs
  `connect`.
- Remove test overrides of `RequestContext.require_channel_permissions` that copied the
  thread rules.
- Archived and locked threads follow [Discord's rules](guides/permissions.md#permissions-each-request-needs). A thread's
  creator can archive or lock it, but needs `manage_threads` to delete it. Archived threads
  can leave the cache; use `fetch_channel()`.
- Nicknames, thread names, topics, slowmode, polls and timeouts enforce Discord's limits.
  Timing out an administrator, invalid message targets, empty messages and unknown stickers
  fail with Discord's codes. Forums enforce required tags.
- Stored commands use Discord's normalized shape, and a bulk sync is checked in full
  before anything changes; 26 options, or a required option after an optional one, are
  refused. Command features SimCord [doesn't support](parity-matrix.md#not-supported) are
  refused too.
- `AllowedMentions` controls `message.mentions`: a literal `<@id>` doesn't add a mention
  on its own. Check `env.degradations`, or call `env.assert_no_degradations()`, where a
  lost effect should fail the test.
- `--simcord-sweep` and `--simcord-observed-permissions` are supported options. Sweeps
  need fresh function-scoped user fixtures; see
  [failure sweeps](guides/diagnostics.md#suite-reports-and-failure-sweeps).

Two discord.py 2.7.1 quirks show up here: `Interaction.channel` can return an already
cached hidden channel, and discord.py can raise `AttributeError` while formatting Discord's
nested `50035` error for a command with too many options.

## To 3.0

- Remove `future_behavior=True` from `simcord.run(...)` and `@pytest.mark.simcord(...)`.
  Its behaviour is now the only one.
- Reading `env.errors` returns a copy and marks only the errors so far as checked; later
  errors, including during shutdown, still fail the test. `raise_errors()` checks every
  captured error.
- Result handles stay live, but each read returns a new copy of the payload: saved
  payloads don't follow later edits. Read the handle again after a change.
- Invalid messages that used to be accepted are refused, and refused forum requests leave
  nothing behind.
- System events such as pins, thread starts and joins add real messages, so
  `channel.last_message` may be a notice. Find messages by ID or type.

### Preview snapshots have a different shape

Preview moved to protocol 3, with no compatibility layer. Code that reads snapshots must:

- check `snapshot["protocolVersion"] == 3`;
- read the focused message as `snapshot["messages"][snapshot["targetId"]]` (`selected` is
  gone);
- read summaries from `messageIndex` (at most 50) and the order from `timeline`;
- read entity menu choices from `candidates`, by control key.

Browser actions carry `protocol_version: 3`, the generation, bot generation, published
revision, a sequence number, a request ID and a target. Opening a Preview requires the full
`simcord[preview]` extra, and a modal screenshot in `"surface"` mode no longer expands its
scrolling content. See the [protocol reference](reference/preview-protocol.md).

## To 2.0

Each action now waits for all of the bot's work to finish, including work in threads, before
it returns. A wait SimCord doesn't recognise times out instead of being ignored.

- Wrap intentional waits for outside input in
  [`env.external_wait(...)`](guides/diagnostics.md#declaring-a-wait).
- After a timeout, release what the bot waits for, then call `env.settle()` or the next
  action. Don't repeat the action.
- Actions, builders, restarts and `advance_time` can't overlap; an overlapping call is
  refused before it changes anything.

To keep the bot's own code free of SimCord, patch the wait only in tests, as in
[this recipe](cookbook.md#a-command-waits-for-its-own-prompt).
