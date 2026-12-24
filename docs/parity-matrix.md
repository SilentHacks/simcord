---
title: "Discord coverage: what SimCord simulates"
description: "Which Discord features, REST routes and request options SimCord simulates for discord.py tests, which rules are SimCord policy, and what is not supported."
---

# Discord coverage

This page lists what SimCord's simulated Discord does. Anything else fails loudly instead
of pretending to work:

- a request SimCord doesn't simulate raises `simcord.RouteNotImplemented`;
- an unknown body field or query option raises `simcord.UnsupportedField`;
- [request options accepted without effect](#request-options) are listed below.

If your bot needs something missing, please
[open a parity gap issue](https://github.com/SilentHacks/simcord/issues/new?template=parity-gap.md).

The route lists are generated from SimCord's route table and checked against discord.py's
`HTTPClient` in CI. Payloads are checked against discord.py's own parsers.

**SimCord policy** marks behaviour Discord doesn't document, where SimCord had to choose.
Everything else follows Discord's documentation or [recordings of Discord](#checked-against-discord).

✅ simulated · ⚠️ simulated with limits noted · ❌ not simulated

## Messages

| Feature | | Notes |
| --- | --- | --- |
| Send, edit, delete, fetch, history | ✅ | Content and embed limits (`50035`); flags that can't change stay as they were |
| Bulk delete (`purge`, `delete_messages`) | ✅ | 2–100 messages, one `MESSAGE_DELETE_BULK`, written to the audit log |
| Embeds, attachments, replies, mentions | ✅ | Files are kept in memory; `attachment.read()` works |
| Forwarding | ⚠️ | `actor.forward(message, channel)` and `message.forward(channel)`, with snapshots, permissions and Preview. Forwarding a forwarded message fails rather than guessing. |
| Pins | ✅ | Paged endpoints; needs `pin_messages`. Sends `MESSAGE_UPDATE`, `CHANNEL_PINS_UPDATE`, then the notice (that order is SimCord policy). |
| Typing | ✅ | Both directions |
| Reactions | ✅ | Add, remove, list, clear all or one emoji, gateway events |
| Polls | ✅ | `actor.vote`, ending by request or by `advance_time`, vote events |
| Announcement channels | ✅ | `TextChannel.follow`; `publish` posts to every following channel |
| DMs | ✅ | Both directions. A closed DM keeps its ID and history and reopens as the same channel (SimCord policy: it stays reachable while closed). |
| Threads | ✅ | Public, private and announcement threads, from a message or on their own; join, leave, add and remove members, `fetch_members`, `archived_threads`, `Guild.active_threads`, archiving and locking, notices, `Message.thread` and `Thread.me` (also after a restart) |
| Forum posts | ✅ | `ForumChannel.create_thread` with a starter message and `applied_tags`; tags set by editing the forum |
| Webhooks | ✅ | Create, send (with a per-message `username`), fetch, edit, delete by ID or token, list per guild; removed with their channel or guild |

## Commands and interactions

| Feature | | Notes |
| --- | --- | --- |
| Prefix commands | ✅ | Converters, checks, cooldowns, error handlers |
| Slash commands | ✅ | Option rules and choices, resolved data, subcommand groups, Discord's limits per scope, command and option. `available_commands()` lists what a user can see; actors refuse hidden commands with a reason. |
| Command permissions | ✅ | [Set per guild](guides/testing-slash-commands.md#set-command-permissions) with `guild.set_command_permissions`, including `guild.all_channels`; read one or all; sends `APPLICATION_COMMAND_PERMISSIONS_UPDATE`. Editing them over OAuth2 isn't supported. |
| Context menus | ✅ | User and message |
| Autocomplete | ✅ | The focused option must be declared with autocomplete |
| Locales | ✅ | `interaction.locale` and `interaction.guild_locale` (`None` in DMs) for every interaction type; `app_commands.Translator` and `interaction.translate()` |
| Interaction responses | ✅ | Only the response types Discord lists for each interaction (SimCord policy: others get `50035`). The 3-second deadline (`10062`), "thinking" replies, followups, `@original`, `40060` for a second acknowledgement, `10008` for a deleted message, `10015` after the token expires. |
| Ephemeral messages | ✅ | Hidden from other users' history and components |
| Buttons, selects, modals | ✅ | Real `View` dispatch; disabled or missing controls are refused |
| User, role, channel and mentionable selects | ✅ | Pass the handles a user could pick |
| Components V2 (`LayoutView`) | ✅ | Nesting rules, the 40-component limit, IDs, the V2 flag rules, media attachments; interactive components on application-owned webhooks, link-only on other webhooks. Remote media is metadata only. |

## Members, roles and moderation

| Feature | | Notes |
| --- | --- | --- |
| Members | ✅ | Join, leave, kick, ban, unban, nickname (also the bot's own), roles, timeout, `fetch_members`, `bulk_ban`. Deleting messages on ban (SimCord policy: after `GUILD_BAN_ADD`, one `MESSAGE_DELETE_BULK` per channel). `prune_members` counts roleless members as inactive; `days` is recorded but doesn't filter. |
| Roles | ✅ | Create, edit, delete, `Guild.fetch_role`, `Guild.edit_role_positions`. Deleting a role removes it from members, overwrites, emojis, AutoMod exemptions and command permissions. |
| Permissions | ✅ | Overwrites, hierarchy, timeouts, owner and Administrator. See [permissions](guides/permissions.md). |
| Channels the bot can't see | ✅ | Hidden from the gateway and from REST channel lists; role and overwrite changes update this. Webhook reads with Manage Webhooks still work in hidden channels. Setup and interaction payloads aren't hidden; neutral fields are SimCord policy. |
| Audit log | ✅ | One entry, with changes and reason, for every audited action the bot takes; `guild.audit_logs()`, filters, `on_audit_log_entry_create`. Builders and simulated members write none. SimCord policy: the entry's event comes after the change's own events, a request that changes nothing writes no entry, and a request made with a webhook token has no user. Discord merges some repeated actions into one entry; SimCord writes one each time. AutoMod's own actions (143–145) write no entry. discord.py 2.7.1 doesn't know actions 16 and 33 (channel and role positions), so `entry.target` fails for them. |
| AutoMod | ✅ | Rules (`enabled=False` by default; a timeout action needs `moderate_members`; Discord's limits). Keyword, regex, allow-list and mention-spam checks on members' messages and edits, with block, alert and timeout actions; `message_content` controls the matched text and the alert's embed. Preset, spam and member-profile rules, blocking interactions, and Rust-only regex syntax raise `UnsupportedField`; mention-raid protection is stored but not simulated. SimCord policy: a blocked edit leaves the message unchanged, regexes are case-sensitive unless they use `(?i)`, an allowed word ending in `*` covers the rest of the word, a whole word may touch punctuation, owners and administrators aren't timed out, and the alert's author and embed. |
| Invites | ✅ | Create, list, fetch, delete, events; `max_age` runs on the simulated clock. Joining by invite isn't simulated, so `max_uses` never runs out. Removed with their channel or guild. |

## Guilds and their resources

| Feature | | Notes |
| --- | --- | --- |
| Guilds | ✅ | `env.create_guild()` (sends `on_guild_join` while running), `Guild.edit` (audited), `Guild.leave` (removes everything in it), `Client.fetch_guilds`, `ClientUser.edit`, `Guild.vanity_invite` (set with `guild.set_vanity_url`). Bots can't create or delete guilds on Discord, so those calls raise `RouteNotImplemented`. Guilds count as small at startup, and stage instances aren't sent then. |
| Guild outages | ⚠️ | Startup stubs, outage and recovery events, shard routing. Withholding events and refusing user actions are SimCord policy. What Discord answers to requests during an outage is unknown, so they raise `UnavailableGuildRequest` unless the test uses `allow_requests=True` or injects errors. See [guild outages](guides/moderation-and-guild.md#guild-outages). |
| Channels | ✅ | Text, voice, stage, category and forum; create, edit, delete, overwrites, `Channel.move`. Deleting a category detaches its children (`CHANNEL_UPDATE`); deleting a channel removes its threads, webhooks, invites, stage, events, voice states, guild settings, AutoMod and command permission references. |
| Scheduled events | ✅ | Create, edit, delete, subscribe; status changes on the simulated clock. Only Discord's documented status changes are allowed: a finished event refuses edits (`180000`); SimCord policy: other wrong changes fail with `50035`, and repeating the current status is allowed. |
| Voice | ✅ | State only, never audio: join, leave, move, mute, request to speak, `VOICE_STATE_UPDATE`; disconnects on kick, ban, prune, leave and channel deletion; `Member.fetch_voice` (needs `connect`). SimCord policy: a full channel admits a simulated member only with `move_members`. |
| Stage instances | ✅ | Create, fetch, edit, delete, events |
| Emojis and stickers | ✅ | Guild emojis and stickers with update events; application emojis |

## Premium

| Feature | | Notes |
| --- | --- | --- |
| SKUs and entitlements | ⚠️ | Subscription, group, durable and consumable SKUs; six REST routes; events on shard 0; access per owner in interactions (order between owners not specified); consume, history, replay and restart. No checkout or application plans, credits or trials. See [premium features](guides/monetization.md). |
| Subscriptions | ⚠️ | User and guild subscriptions through `SubscriptionHandle`, with events on shard 0, linked entitlements, and the list and detail routes. Purchase, upgrade, scheduled downgrade, cancel, resume, and detail without `user_id` (`400/10013`) follow recordings. SimCord policy: renewal, end, revoke, delete and replay events, detail with `user_id`, the 30-day default period. Nothing happens on the clock by itself. |

## Running the bot

| Feature | | Notes |
| --- | --- | --- |
| Login, READY, `setup_hook` | ✅ | discord.py's real login, with application info |
| Intents | ✅ | Events filtered by intent, portal approval separate from the requested intents, message content rules, member chunking, close code 4014. See [intents](guides/intents.md). |
| Restarts and persistent views | ✅ | `on_guild_available` before `on_ready`, with chunking if requested. Persistent views reattach. Entitlements and subscriptions survive; their events aren't replayed. |
| Sharding | ✅ | `AutoShardedClient` and `AutoShardedBot`, all or some shards, Discord's guild routing, per-shard READY, chunking, presence, latency and controls. One process only. |
| Simulated clock (`advance_time`) | ✅ | See [time control](guides/time-control.md). One running `Env` per event loop. |
| Fault injection and request log | ✅ | `env.inject_error` (optionally for one guild); discord.py's retries use the simulated clock; `env.http_requests` records every attempt |
| Rate limits | ❌ | Not simulated, so tests stay fast. Use `inject_error` with status 429 to test them. |

## Preview

| Feature | | Notes |
| --- | --- | --- |
| Browser preview | ✅ | Optional local page on protocol 3: message search, entity choices, action receipts, refresh, viewers per page. See [Preview](guides/preview.md). |
| Screenshots | ✅ | Optional Playwright capture with a `PreviewCapture` report: viewport, geometry, readiness, diagnostics, completeness |
| Messages and embeds | ✅ | Text, Markdown, embeds with offline media, buttons, selects, modals, Components V2, reactions, polls, attachments |
| Look | ⚠️ | Looks like Discord but isn't matched to it pixel for pixel. Uses the open Noto fonts; keyboard focus rings are deliberately visible. Multi-image layouts, menu behaviour and modal spacing aren't measured against Discord. Premium buttons need names and prices supplied. |

## Not supported

NSFW channels and commands are not supported.

These aren't simulated either: checkout and payments, audio, joining by invite, users'
presence, rate limits, and Discord's own client screens.

## Rules for requests

Where Discord's documentation leaves a request's outcome open, SimCord answers as below.
Unless a line says otherwise, these are SimCord policy.

### Invalid input

- Malformed input without a recorded code, and conflicting history cursors, fail with
  `400` / `50035` (Invalid Form Body).
- A voice state edit must name the channel the user is in. A stage's linked event must
  belong to that stage.
- A guild setting naming a channel outside the guild, or an AFK channel that isn't a voice
  channel, fails with `50035`.
- An AutoMod alert channel that is missing, a category or a forum fails with `50035`.
- Requests naming another application's ID on command and application emoji routes raise
  `RouteNotImplemented`; monetization and command permission routes answer `404` / `10002`.
- Text that isn't an emoji fails as a reaction with `404` / `10014` (Discord documents the
  code, discord.py the status). Whether a custom emoji exists isn't checked.
- A flags-only edit of someone else's message without Manage Messages fails with `50013`;
  replying to a system message fails with `50035`.

### Limits

The bot's requests are held to Discord's maximums, with Discord's codes: 250 pins per
channel (`30003`), 250 roles (`30005`, counting `@everyone`), 15 webhooks per channel
(`30007`) and 1,000 per guild (`30058`), 2,000 application emojis (`30008`), 20 different
reactions (`30010`), 500 channels (`30013`), 10 attachments (`30015`), 1,000 invites per
guild (`30016`), 1,000 thread members (`30033`), 100 unfinished scheduled events (`30038`),
20 forum tags (`30048`) and 1,000 overwrites per channel (`30060`). A 51st channel in a
category fails with `50035`, as Discord documents no code. Builders and simulated members
aren't limited. Guild emoji, sticker and pinned post counts aren't checked, as Discord
documents no number.

### Repeated requests

Discord compares an enforced nonce with "the past few minutes"; SimCord uses five. A repeat
gets the first message back, whatever else it contains, unless that message was deleted.
An interaction response repeats only within its channel, and a forum post only within its
forum.

### Paging and ordering

- Archived thread lists default to 50 and cap at 100.
- Threads archived, or messages pinned, at the same simulated moment get timestamps a
  microsecond apart, so lists paged by time skip none.
- `fetch_members` on a thread pages only with `with_member=true`, as Discord documents
  before API v11, in user ID order.
- Scheduled event subscribers page in ascending user ID order, as Discord documents;
  discord.py expects the opposite and repeats rows past 100.

### Threads

- A thread archives itself `auto_archive_duration` after it was created, its last message
  (not a notice), being unarchived, a change to that setting, or a post being unpinned.
  The bot gets `THREAD_UPDATE`; nothing goes in the audit log.
- Editing an archived thread without unarchiving it fails with `400` / `50083`, unless the
  request only repeats `archived=true`. Deleting messages in it fails too, as recorded,
  although Discord's guide allows it. Voting there is refused; using a component there
  raises `NotImplementedError`. Joining, leaving, adding and removing members still work,
  and a modal opened earlier can still be submitted. Deleting an archived thread sends
  `THREAD_DELETE` if the bot could see it.
- In a locked thread, editing a message or the thread, setting slowmode or changing a
  moderated tag without Manage Threads fails with `403` / `50001`, the code recorded for
  sending. Discord documents locking as moderators' only, but a thread's creator was
  recorded doing it.
- In a private thread with `invitable=false`, only someone with Manage Threads can add a
  member who lacks it, including the thread's creator.
- Starting a thread where that kind can't go fails with `400` / `50024`. A parent that isn't
  a category, an unknown tag or an undocumented `auto_archive_duration` fails with `50035`.
- Starting a thread from a message sends `THREAD_CREATE`, then the message's
  `MESSAGE_UPDATE`, as Discord documents. The starter message (type 21) sends no
  `MESSAGE_CREATE` and is written by whoever started the thread; deleting the thread clears
  the message's `HAS_THREAD` flag without an event.
- Adding someone who isn't a member of the server fails with `404` / `10007`.
  `THREAD_LIST_SYNC` is sent when access to other threads changes, not for the thread an
  event is about.
- A thread or post created without an archive time or slowmode takes its channel's
  defaults, for bots and webhooks.
- Notices Discord marks undeletable fail with `403` / `50021`; a bulk delete still removes
  them.

### Webhooks

- A `thread_id` that isn't a thread of the webhook's channel fails with `404` / `10003`, as
  does an interaction token's request naming another channel.
- A webhook can post in a locked thread, but can't edit or delete its messages in an
  archived one (`400` / `50083`, as recorded for bots). A forum post started by a webhook
  is logged without a user, like every request made with a token, and the webhook doesn't
  join it. Messages sent before a webhook was renamed keep the old name.
- Reading a hidden channel's webhooks with a channel-level Manage Webhooks overwrite, and
  refusing to create, edit or delete webhooks there, are policy; only server-wide reads
  were recorded.

### Following announcement channels

Following installs a follower webhook, named after the followed server and without a
token, and posts the type 12 notice. Publishing posts a copy in each following channel,
pointing at the original. By policy only text and announcement channels can follow
(`50024`), copies ping nobody and come after the original's `MESSAGE_UPDATE`, and
publishing a system message fails with `403` / `50021`. The webhook outlives the channel
it follows. Later edits and deletions aren't copied. Publishing a poll raises
`UnsupportedField`, and using a component on a copy raises `NotImplementedError`.

### Clean-up after deletion

When something is deleted, what depended on it goes quietly, without events Discord
doesn't document: a channel's webhooks, invites, threads, scheduled events, guild setting
references, AutoMod references and command permissions; a role's place in emoji role
lists, AutoMod exemptions and command permissions; a removed member's thread
memberships; invites past `max_age`; a stage's link to a deleted event.

The events Discord does send still arrive: `CHANNEL_DELETE` (from which discord.py drops
child threads and events), `CHANNEL_UPDATE` for each child of a deleted category,
`STAGE_INSTANCE_DELETE`, and `VOICE_STATE_UPDATE` for disconnected members before the
channel goes. Expired invites fail to fetch with `404` / `10006`. Deleting a role follows
recordings: `GUILD_MEMBER_UPDATE` for each member who had it, `CHANNEL_UPDATE` for each
channel with an overwrite for it, then `GUILD_ROLE_DELETE`.

### Other

- Only administrators can put `MANAGE_ROLES` in overwrites when creating a channel, as
  Discord documents; SimCord applies the same rule when editing one.
- The approximate online member count is always 0, as nobody has a presence.

## Request options


<!-- inputs:begin (generated — do not edit by hand) -->

Routes not listed for query options accept none. Unknown query options raise `UnsupportedField`.

| Route | Query option | Behavior |
| --- | --- | --- |
| `DELETE /webhooks/{webhook_id}/{token}/messages/{message_id}` | `thread_id` | Implemented |
| `GET /applications/{application_id}/commands` | `with_localizations` | No effect: Command reads always include the stored localization dictionaries. |
| `GET /applications/{application_id}/entitlements` | `after` | Implemented |
| `GET /applications/{application_id}/entitlements` | `before` | Implemented |
| `GET /applications/{application_id}/entitlements` | `exclude_deleted` | Implemented |
| `GET /applications/{application_id}/entitlements` | `exclude_ended` | Implemented |
| `GET /applications/{application_id}/entitlements` | `guild_id` | Implemented |
| `GET /applications/{application_id}/entitlements` | `limit` | Implemented |
| `GET /applications/{application_id}/entitlements` | `sku_ids` | Implemented |
| `GET /applications/{application_id}/entitlements` | `user_id` | Implemented |
| `GET /applications/{application_id}/guilds/{guild_id}/commands` | `with_localizations` | No effect: Command reads always include the stored localization dictionaries. |
| `GET /channels/{channel_id}/messages` | `after` | Implemented |
| `GET /channels/{channel_id}/messages` | `around` | Implemented |
| `GET /channels/{channel_id}/messages` | `before` | Implemented |
| `GET /channels/{channel_id}/messages` | `limit` | Implemented |
| `GET /channels/{channel_id}/messages/pins` | `before` | Implemented |
| `GET /channels/{channel_id}/messages/pins` | `limit` | Implemented |
| `GET /channels/{channel_id}/messages/{message_id}/reactions/{emoji}` | `after` | Implemented |
| `GET /channels/{channel_id}/messages/{message_id}/reactions/{emoji}` | `limit` | Implemented |
| `GET /channels/{channel_id}/messages/{message_id}/reactions/{emoji}` | `type` | Implemented |
| `GET /channels/{channel_id}/polls/{message_id}/answers/{answer_id}` | `after` | Implemented |
| `GET /channels/{channel_id}/polls/{message_id}/answers/{answer_id}` | `limit` | Implemented |
| `GET /channels/{channel_id}/thread-members` | `after` | Implemented |
| `GET /channels/{channel_id}/thread-members` | `limit` | Implemented |
| `GET /channels/{channel_id}/thread-members` | `with_member` | Implemented |
| `GET /channels/{channel_id}/thread-members/{user_id}` | `with_member` | Implemented |
| `GET /channels/{channel_id}/threads/archived/private` | `before` | Implemented |
| `GET /channels/{channel_id}/threads/archived/private` | `limit` | Implemented |
| `GET /channels/{channel_id}/threads/archived/public` | `before` | Implemented |
| `GET /channels/{channel_id}/threads/archived/public` | `limit` | Implemented |
| `GET /channels/{channel_id}/users/@me/threads/archived/private` | `before` | Implemented |
| `GET /channels/{channel_id}/users/@me/threads/archived/private` | `limit` | Implemented |
| `GET /guilds/{guild_id}` | `with_counts` | Implemented |
| `GET /guilds/{guild_id}/audit-logs` | `action_type` | Implemented |
| `GET /guilds/{guild_id}/audit-logs` | `after` | Implemented |
| `GET /guilds/{guild_id}/audit-logs` | `before` | Implemented |
| `GET /guilds/{guild_id}/audit-logs` | `limit` | Implemented |
| `GET /guilds/{guild_id}/audit-logs` | `user_id` | Implemented |
| `GET /guilds/{guild_id}/bans` | `after` | Implemented |
| `GET /guilds/{guild_id}/bans` | `before` | Implemented |
| `GET /guilds/{guild_id}/bans` | `limit` | Implemented |
| `GET /guilds/{guild_id}/members` | `after` | Implemented |
| `GET /guilds/{guild_id}/members` | `limit` | Implemented |
| `GET /guilds/{guild_id}/prune` | `days` | No effect: Offline prune estimates use role membership, not activity history. |
| `GET /guilds/{guild_id}/prune` | `include_roles` | Refused: SimCord models inactivity as having no roles and cannot apply a role filter. |
| `GET /guilds/{guild_id}/scheduled-events` | `with_user_count` | Implemented |
| `GET /guilds/{guild_id}/scheduled-events/{event_id}` | `with_user_count` | Implemented |
| `GET /guilds/{guild_id}/scheduled-events/{event_id}/users` | `after` | Implemented |
| `GET /guilds/{guild_id}/scheduled-events/{event_id}/users` | `before` | Implemented |
| `GET /guilds/{guild_id}/scheduled-events/{event_id}/users` | `limit` | Implemented |
| `GET /guilds/{guild_id}/scheduled-events/{event_id}/users` | `with_member` | Implemented |
| `GET /invites/{code}` | `guild_scheduled_event_id` | Refused: Invite responses do not include scheduled event objects. |
| `GET /invites/{code}` | `with_counts` | Implemented |
| `GET /skus/{sku_id}/subscriptions` | `after` | Implemented |
| `GET /skus/{sku_id}/subscriptions` | `before` | Implemented |
| `GET /skus/{sku_id}/subscriptions` | `limit` | Implemented |
| `GET /skus/{sku_id}/subscriptions` | `user_id` | Implemented |
| `GET /skus/{sku_id}/subscriptions/{subscription_id}` | `user_id` | Implemented |
| `GET /users/@me/guilds` | `after` | Implemented |
| `GET /users/@me/guilds` | `before` | Implemented |
| `GET /users/@me/guilds` | `limit` | Implemented |
| `GET /users/@me/guilds` | `shard` | Refused: Large-bot REST shard filtering is not modeled. |
| `GET /users/@me/guilds` | `with_counts` | Implemented |
| `GET /webhooks/{webhook_id}/{token}/messages/{message_id}` | `thread_id` | Implemented |
| `PATCH /webhooks/{webhook_id}/{token}/messages/{message_id}` | `thread_id` | Implemented |
| `PATCH /webhooks/{webhook_id}/{token}/messages/{message_id}` | `with_components` | Implemented |
| `POST /channels/{channel_id}/threads` | `use_nested_fields` | No effect: Forum starter messages are always nested. |
| `POST /interactions/{interaction_id}/{token}/callback` | `with_response` | Implemented |
| `POST /webhooks/{webhook_id}/{token}` | `thread_id` | Implemented |
| `POST /webhooks/{webhook_id}/{token}` | `wait` | Implemented |
| `POST /webhooks/{webhook_id}/{token}` | `with_components` | Implemented |
| `PUT /guilds/{guild_id}/bans/{user_id}` | `delete_message_seconds` | Implemented |

| Route | Body input accepted without effect | Reason |
| --- | --- | --- |
| `PATCH /channels/{channel_id}/messages/{message_id}` | `tts` | Message edits do not change text-to-speech. |
| `PATCH /webhooks/{webhook_id}/{token}/messages/@original` | `tts` | Message edits do not change text-to-speech. |
| `PATCH /webhooks/{webhook_id}/{token}/messages/{message_id}` | `tts` | Message edits do not change text-to-speech. |
| `POST /applications/{application_id}/emojis` | `image` | Emoji images are not stored. |
| `POST /channels/{channel_id}/invites` | `unique` | SimCord always issues a new invite code. |
| `POST /channels/{channel_id}/messages` | `attachments` | New attachments use the uploaded files. |
| `POST /channels/{channel_id}/threads` | `attachments` | Forum starter attachments use the uploaded files. |
| `POST /channels/{channel_id}/webhooks` | `avatar` | Webhook profile images are not stored. |
| `POST /guilds/{guild_id}/emojis` | `image` | Emoji images are not stored. |
| `POST /guilds/{guild_id}/scheduled-events` | `image` | Event cover images are not stored. |
| `POST /interactions/{interaction_id}/{token}/callback` | `attachments` | New attachments use the uploaded files. |
| `POST /interactions/{interaction_id}/{token}/callback` | `tts` | Interaction message edits do not change text-to-speech. |
| `POST /stage-instances` | `send_start_notification` | Stage start notifications are not simulated. |
| `POST /webhooks/{webhook_id}/{token}` | `attachments` | New attachments use the uploaded files. |
| `POST /webhooks/{webhook_id}/{token}` | `avatar_url` | Interaction followups use the application's identity. |
| `POST /webhooks/{webhook_id}/{token}` | `tts` | Completing a deferred response does not change text-to-speech. |
| `POST /webhooks/{webhook_id}/{token}` | `username` | Interaction followups use the application's identity. |

<!-- inputs:end -->

## Checked against Discord

184 permission and validation scenarios were recorded against real Discord with two test
bots. CI replays every one and fails on any new difference. Three differences are
deliberate:

- A text file's content type is `text/plain`, where Discord adds `; charset=utf-8`.
- Hidden channels are always left out of REST channel lists, as Discord now documents.
- One recorded command registration is refused, as described under
  [not supported](#not-supported).

The scenarios and how to record more are in the repository's
[maintainer notes](https://github.com/SilentHacks/simcord/blob/master/maintainers/behavior-evidence.md).

## Implemented routes

Generated from the route table with `python -m simcord.parity`.

<!-- routes:begin (generated — do not edit by hand) -->

**145 routes implemented**, grouped by resource below. Anything else fails loudly with `RouteNotImplemented`.

???+ success "Applications · 21 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/applications/{application_id}/commands` |
    | `PUT` | `/applications/{application_id}/commands` |
    | `GET` | `/applications/{application_id}/emojis` |
    | `POST` | `/applications/{application_id}/emojis` |
    | `GET` | `/applications/{application_id}/emojis/{emoji_id}` |
    | `PATCH` | `/applications/{application_id}/emojis/{emoji_id}` |
    | `DELETE` | `/applications/{application_id}/emojis/{emoji_id}` |
    | `GET` | `/applications/{application_id}/entitlements` |
    | `POST` | `/applications/{application_id}/entitlements` |
    | `GET` | `/applications/{application_id}/entitlements/{entitlement_id}` |
    | `DELETE` | `/applications/{application_id}/entitlements/{entitlement_id}` |
    | `POST` | `/applications/{application_id}/entitlements/{entitlement_id}/consume` |
    | `GET` | `/applications/{application_id}/guilds/{guild_id}/commands` |
    | `POST` | `/applications/{application_id}/guilds/{guild_id}/commands` |
    | `PUT` | `/applications/{application_id}/guilds/{guild_id}/commands` |
    | `GET` | `/applications/{application_id}/guilds/{guild_id}/commands/permissions` |
    | `GET` | `/applications/{application_id}/guilds/{guild_id}/commands/{command_id}` |
    | `PATCH` | `/applications/{application_id}/guilds/{guild_id}/commands/{command_id}` |
    | `DELETE` | `/applications/{application_id}/guilds/{guild_id}/commands/{command_id}` |
    | `GET` | `/applications/{application_id}/guilds/{guild_id}/commands/{command_id}/permissions` |
    | `GET` | `/applications/{application_id}/skus` |

???+ success "Channels · 40 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/channels/{channel_id}` |
    | `PATCH` | `/channels/{channel_id}` |
    | `DELETE` | `/channels/{channel_id}` |
    | `POST` | `/channels/{channel_id}/followers` |
    | `GET` | `/channels/{channel_id}/invites` |
    | `POST` | `/channels/{channel_id}/invites` |
    | `GET` | `/channels/{channel_id}/messages` |
    | `POST` | `/channels/{channel_id}/messages` |
    | `POST` | `/channels/{channel_id}/messages/bulk-delete` |
    | `GET` | `/channels/{channel_id}/messages/pins` |
    | `PUT` | `/channels/{channel_id}/messages/pins/{message_id}` |
    | `DELETE` | `/channels/{channel_id}/messages/pins/{message_id}` |
    | `GET` | `/channels/{channel_id}/messages/{message_id}` |
    | `PATCH` | `/channels/{channel_id}/messages/{message_id}` |
    | `DELETE` | `/channels/{channel_id}/messages/{message_id}` |
    | `POST` | `/channels/{channel_id}/messages/{message_id}/crosspost` |
    | `DELETE` | `/channels/{channel_id}/messages/{message_id}/reactions` |
    | `GET` | `/channels/{channel_id}/messages/{message_id}/reactions/{emoji}` |
    | `DELETE` | `/channels/{channel_id}/messages/{message_id}/reactions/{emoji}` |
    | `PUT` | `/channels/{channel_id}/messages/{message_id}/reactions/{emoji}/@me` |
    | `DELETE` | `/channels/{channel_id}/messages/{message_id}/reactions/{emoji}/@me` |
    | `DELETE` | `/channels/{channel_id}/messages/{message_id}/reactions/{emoji}/{user_id}` |
    | `POST` | `/channels/{channel_id}/messages/{message_id}/threads` |
    | `PUT` | `/channels/{channel_id}/permissions/{target_id}` |
    | `DELETE` | `/channels/{channel_id}/permissions/{target_id}` |
    | `GET` | `/channels/{channel_id}/polls/{message_id}/answers/{answer_id}` |
    | `POST` | `/channels/{channel_id}/polls/{message_id}/expire` |
    | `GET` | `/channels/{channel_id}/thread-members` |
    | `PUT` | `/channels/{channel_id}/thread-members/@me` |
    | `DELETE` | `/channels/{channel_id}/thread-members/@me` |
    | `GET` | `/channels/{channel_id}/thread-members/{user_id}` |
    | `PUT` | `/channels/{channel_id}/thread-members/{user_id}` |
    | `DELETE` | `/channels/{channel_id}/thread-members/{user_id}` |
    | `POST` | `/channels/{channel_id}/threads` |
    | `GET` | `/channels/{channel_id}/threads/archived/private` |
    | `GET` | `/channels/{channel_id}/threads/archived/public` |
    | `POST` | `/channels/{channel_id}/typing` |
    | `GET` | `/channels/{channel_id}/users/@me/threads/archived/private` |
    | `GET` | `/channels/{channel_id}/webhooks` |
    | `POST` | `/channels/{channel_id}/webhooks` |

???+ success "Guilds · 55 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/guilds/{guild_id}` |
    | `PATCH` | `/guilds/{guild_id}` |
    | `GET` | `/guilds/{guild_id}/audit-logs` |
    | `GET` | `/guilds/{guild_id}/auto-moderation/rules` |
    | `POST` | `/guilds/{guild_id}/auto-moderation/rules` |
    | `GET` | `/guilds/{guild_id}/auto-moderation/rules/{rule_id}` |
    | `PATCH` | `/guilds/{guild_id}/auto-moderation/rules/{rule_id}` |
    | `DELETE` | `/guilds/{guild_id}/auto-moderation/rules/{rule_id}` |
    | `GET` | `/guilds/{guild_id}/bans` |
    | `GET` | `/guilds/{guild_id}/bans/{user_id}` |
    | `PUT` | `/guilds/{guild_id}/bans/{user_id}` |
    | `DELETE` | `/guilds/{guild_id}/bans/{user_id}` |
    | `POST` | `/guilds/{guild_id}/bulk-ban` |
    | `GET` | `/guilds/{guild_id}/channels` |
    | `POST` | `/guilds/{guild_id}/channels` |
    | `PATCH` | `/guilds/{guild_id}/channels` |
    | `GET` | `/guilds/{guild_id}/emojis` |
    | `POST` | `/guilds/{guild_id}/emojis` |
    | `GET` | `/guilds/{guild_id}/emojis/{emoji_id}` |
    | `PATCH` | `/guilds/{guild_id}/emojis/{emoji_id}` |
    | `DELETE` | `/guilds/{guild_id}/emojis/{emoji_id}` |
    | `GET` | `/guilds/{guild_id}/invites` |
    | `GET` | `/guilds/{guild_id}/members` |
    | `PATCH` | `/guilds/{guild_id}/members/@me` |
    | `GET` | `/guilds/{guild_id}/members/{user_id}` |
    | `PATCH` | `/guilds/{guild_id}/members/{user_id}` |
    | `DELETE` | `/guilds/{guild_id}/members/{user_id}` |
    | `PUT` | `/guilds/{guild_id}/members/{user_id}/roles/{role_id}` |
    | `DELETE` | `/guilds/{guild_id}/members/{user_id}/roles/{role_id}` |
    | `GET` | `/guilds/{guild_id}/prune` |
    | `POST` | `/guilds/{guild_id}/prune` |
    | `GET` | `/guilds/{guild_id}/roles` |
    | `POST` | `/guilds/{guild_id}/roles` |
    | `PATCH` | `/guilds/{guild_id}/roles` |
    | `GET` | `/guilds/{guild_id}/roles/{role_id}` |
    | `PATCH` | `/guilds/{guild_id}/roles/{role_id}` |
    | `DELETE` | `/guilds/{guild_id}/roles/{role_id}` |
    | `GET` | `/guilds/{guild_id}/scheduled-events` |
    | `POST` | `/guilds/{guild_id}/scheduled-events` |
    | `GET` | `/guilds/{guild_id}/scheduled-events/{event_id}` |
    | `PATCH` | `/guilds/{guild_id}/scheduled-events/{event_id}` |
    | `DELETE` | `/guilds/{guild_id}/scheduled-events/{event_id}` |
    | `GET` | `/guilds/{guild_id}/scheduled-events/{event_id}/users` |
    | `GET` | `/guilds/{guild_id}/stickers` |
    | `POST` | `/guilds/{guild_id}/stickers` |
    | `GET` | `/guilds/{guild_id}/stickers/{sticker_id}` |
    | `PATCH` | `/guilds/{guild_id}/stickers/{sticker_id}` |
    | `DELETE` | `/guilds/{guild_id}/stickers/{sticker_id}` |
    | `GET` | `/guilds/{guild_id}/threads/active` |
    | `GET` | `/guilds/{guild_id}/vanity-url` |
    | `GET` | `/guilds/{guild_id}/voice-states/@me` |
    | `PATCH` | `/guilds/{guild_id}/voice-states/@me` |
    | `GET` | `/guilds/{guild_id}/voice-states/{user_id}` |
    | `PATCH` | `/guilds/{guild_id}/voice-states/{user_id}` |
    | `GET` | `/guilds/{guild_id}/webhooks` |

???+ success "Interactions · 1 route(s)"

    | Method | Route |
    | --- | --- |
    | `POST` | `/interactions/{interaction_id}/{token}/callback` |

???+ success "Invites · 2 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/invites/{code}` |
    | `DELETE` | `/invites/{code}` |

???+ success "OAuth2 · 1 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/oauth2/applications/@me` |

???+ success "Monetization · 2 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/skus/{sku_id}/subscriptions` |
    | `GET` | `/skus/{sku_id}/subscriptions/{subscription_id}` |

???+ success "Stage instances · 4 route(s)"

    | Method | Route |
    | --- | --- |
    | `POST` | `/stage-instances` |
    | `GET` | `/stage-instances/{channel_id}` |
    | `PATCH` | `/stage-instances/{channel_id}` |
    | `DELETE` | `/stage-instances/{channel_id}` |

???+ success "Users · 6 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/users/@me` |
    | `PATCH` | `/users/@me` |
    | `POST` | `/users/@me/channels` |
    | `GET` | `/users/@me/guilds` |
    | `DELETE` | `/users/@me/guilds/{guild_id}` |
    | `GET` | `/users/{user_id}` |

???+ success "Webhooks · 13 route(s)"

    | Method | Route |
    | --- | --- |
    | `GET` | `/webhooks/{webhook_id}` |
    | `PATCH` | `/webhooks/{webhook_id}` |
    | `DELETE` | `/webhooks/{webhook_id}` |
    | `GET` | `/webhooks/{webhook_id}/{token}` |
    | `POST` | `/webhooks/{webhook_id}/{token}` |
    | `PATCH` | `/webhooks/{webhook_id}/{token}` |
    | `DELETE` | `/webhooks/{webhook_id}/{token}` |
    | `GET` | `/webhooks/{webhook_id}/{token}/messages/@original` |
    | `PATCH` | `/webhooks/{webhook_id}/{token}/messages/@original` |
    | `DELETE` | `/webhooks/{webhook_id}/{token}/messages/@original` |
    | `GET` | `/webhooks/{webhook_id}/{token}/messages/{message_id}` |
    | `PATCH` | `/webhooks/{webhook_id}/{token}/messages/{message_id}` |
    | `DELETE` | `/webhooks/{webhook_id}/{token}/messages/{message_id}` |

<!-- routes:end -->

## Not yet implemented

discord.py routes with no handler yet. Most are rarely used, such as soundboards and guild
templates, or have a common path that works: single command edits aren't listed, because
`CommandTree.sync` is fully simulated. Integrations, the welcome screen, widgets and
onboarding are left out on purpose: SimCord has no state behind them, and a handler
returning a fixed empty value would hide bugs. Open an issue if your bot needs one.

<!-- gaps:begin (generated — do not edit by hand) -->

**41 Discord REST routes are not yet implemented**, grouped by resource below; calling one fails loudly with `RouteNotImplemented` (path parameters shown as `{}`). Open an issue if your bot needs one.

???+ warning "Applications · 6 route(s)"

    | Route | discord.py `HTTPClient` method |
    | --- | --- |
    | `PATCH /applications/@me` | `edit_application_info` |
    | `POST /applications/{}/commands` | `upsert_global_command` |
    | `GET /applications/{}/commands/{}` | `get_global_command` |
    | `PATCH /applications/{}/commands/{}` | `edit_global_command` |
    | `DELETE /applications/{}/commands/{}` | `delete_global_command` |
    | `PUT /applications/{}/guilds/{}/commands/{}/permissions` | `edit_application_command_permissions` |

???+ warning "Authentication · 1 route(s)"

    | Route | discord.py `HTTPClient` method |
    | --- | --- |
    | `POST /auth/logout` | `logout` |

???+ warning "Channels · 2 route(s)"

    | Route | discord.py `HTTPClient` method |
    | --- | --- |
    | `POST /channels/{}/send-soundboard-sound` | `send_soundboard_sound` |
    | `PUT /channels/{}/voice-status` | `edit_voice_channel_status` |

???+ warning "Guilds · 28 route(s)"

    | Route | discord.py `HTTPClient` method |
    | --- | --- |
    | `GET /guilds/templates/{}` | `get_template` |
    | `POST /guilds/templates/{}` | `create_from_template` |
    | `PUT /guilds/{}/incident-actions` | `edit_incident_actions` |
    | `GET /guilds/{}/integrations` | `get_all_integrations` |
    | `POST /guilds/{}/integrations` | `create_integration` |
    | `PATCH /guilds/{}/integrations/{}` | `edit_integration` |
    | `DELETE /guilds/{}/integrations/{}` | `delete_integration` |
    | `POST /guilds/{}/integrations/{}/sync` | `sync_integration` |
    | `GET /guilds/{}/members/search` | `—` |
    | `POST /guilds/{}/mfa` | `edit_guild_mfa_level` |
    | `GET /guilds/{}/onboarding` | `get_guild_onboarding` |
    | `GET /guilds/{}/preview` | `get_guild_preview` |
    | `GET /guilds/{}/roles/member-counts` | `get_role_member_counts` |
    | `GET /guilds/{}/soundboard-sounds` | `get_soundboard_sounds` |
    | `POST /guilds/{}/soundboard-sounds` | `create_soundboard_sound` |
    | `GET /guilds/{}/soundboard-sounds/{}` | `get_soundboard_sound` |
    | `PATCH /guilds/{}/soundboard-sounds/{}` | `edit_soundboard_sound` |
    | `DELETE /guilds/{}/soundboard-sounds/{}` | `delete_soundboard_sound` |
    | `GET /guilds/{}/templates` | `guild_templates` |
    | `POST /guilds/{}/templates` | `create_template` |
    | `PUT /guilds/{}/templates/{}` | `sync_template` |
    | `PATCH /guilds/{}/templates/{}` | `edit_template` |
    | `DELETE /guilds/{}/templates/{}` | `delete_template` |
    | `PATCH /guilds/{}/vanity-url` | `change_vanity_code` |
    | `GET /guilds/{}/welcome-screen` | `get_welcome_screen` |
    | `PATCH /guilds/{}/welcome-screen` | `edit_welcome_screen` |
    | `PATCH /guilds/{}/widget` | `edit_widget` |
    | `GET /guilds/{}/widget.json` | `get_widget` |

???+ warning "Soundboard · 1 route(s)"

    | Route | discord.py `HTTPClient` method |
    | --- | --- |
    | `GET /soundboard-default-sounds` | `get_soundboard_default_sounds` |

???+ warning "Sticker packs · 2 route(s)"

    | Route | discord.py `HTTPClient` method |
    | --- | --- |
    | `GET /sticker-packs` | `list_premium_sticker_packs` |
    | `GET /sticker-packs/{}` | `get_sticker_pack` |

???+ warning "Stickers · 1 route(s)"

    | Route | discord.py `HTTPClient` method |
    | --- | --- |
    | `GET /stickers/{}` | `get_sticker` |

<!-- gaps:end -->

## Out of scope

Actions a bot account can't perform. They won't be implemented, and still raise
`RouteNotImplemented`.

<!-- out-of-scope:begin (generated — do not edit by hand) -->

3 discord.py REST route(s) are intentionally out of scope — actions a bot cannot perform, so they will not be implemented (calling one still fails loudly with `RouteNotImplemented`).

| discord.py `HTTPClient` method | Route |
| --- | --- |
| `create_guild` | `POST /guilds` |
| `delete_guild` | `DELETE /guilds/{}` |
| `start_group` | `POST /users/{}/channels` |

<!-- out-of-scope:end -->
