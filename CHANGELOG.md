# Changelog

This changelog is generated with [towncrier](https://towncrier.readthedocs.io/).

<!-- towncrier release notes start -->

## 5.0.1 (2026-12-24)

### Documentation

- Rewrite the README and documentation home page to lead with Preview and explain which bugs SimCord catches, answer common discord.py testing questions in the guides and FAQ (including how SimCord compares with dpytest), and redirect the old dpytest migration page to that answer.


## 5.0.0 (2026-12-24)

### Features

- Fetch every command and application permission override in a guild, target every channel with `guild.all_channels` (or `discord.app_commands.AllChannels(guild)`), and receive `on_raw_app_command_permissions_update` when a test replaces overrides. `guild.set_command_permissions` accepts at most 100 targets and raises `SetupError` beyond that. Passing `{}` clears the overrides, so a later fetch raises `NotFound` (`10066`). Deleting a command, or dropping it during a sync, removes its overrides; renaming it with an edit keeps them. ([#52](https://github.com/SilentHacks/simcord/issues/52))
- AutoMod rules now run `regex_patterns`, honour `allow_list`, time members out with a timeout action, and check message edits as well as sends; a blocked edit leaves the message as it was. A whole-word keyword no longer matches inside a word with accented letters. Rules with a preset, spam or member-profile trigger, and regular expressions Python cannot run the way Discord's Rust engine does, raise `UnsupportedField` instead of being stored and never applied. Discord's rule limits apply too, such as six keyword rules per server. Tests that created such rules need a keyword or mention-spam rule within the limits.
- Following an announcement channel now works like Discord. `TextChannel.follow()` installs a channel follower webhook and posts the "has added … to this channel" notice, and publishing a message delivers a copy to every following channel. If your test follows a channel, expect that notice in the following channel's history and in `on_message`, a webhook of type `channel_follower` named after the followed server, and no token on it. Publishing a system message now fails with `50021`, publishing a poll to followers raises `UnsupportedField`, and using a button or menu on a copy raises `NotImplementedError`.
- Interactions now report the user's locale (`env.create_user(..., locale="de")` or `set_locale()`) and the guild's `preferred_locale`, instead of always `en-US`. `interaction.guild_locale` is `None` in DMs.
- Pass `created_at=` to `env.create_user()` or `env.create_guild()` to test account-age and server-age checks. `env.create_user()` also accepts `id=`.
- Simulate user and server subscriptions with `Env.create_subscription()`, `Env.seed_subscription()`, `Env.get_subscription()` and `SubscriptionHandle`, including `SUBSCRIPTION_*` events and SKU subscription lists. As on Discord, `SKU.fetch_subscription()` in discord.py 2.7.1 fails with `400/10013`; list subscriptions instead.
- Threads now archive themselves on the virtual clock, exactly as long after their last activity as their `auto_archive_duration` says (one day by default, three for forum posts). A test that advances time past that now sees `THREAD_UPDATE` and an archived thread, in which edits, reactions, pins and commands fail until something is sent or the thread is unarchived. Send a message first, pin the post, or create the thread with a longer duration if the test needs it open.
- Unknown REST query options now raise `UnsupportedField` on every implemented route, `estimate_pruned_members(roles=...)` refuses `include_roles` like `prune_members`, and the parity matrix lists every accepted query option and no-effect input. Raw incoming webhook executions and interaction callbacks now return `204 No Content` unless `wait=true` or `with_response=true` is passed; tests that call `router.dispatch` directly and inspect the returned payload should pass `params={"wait": True}` or `params={"with_response": 1}`.
- Webhooks the bot creates now carry its `application_id`, as do the messages sent through them, and they accept every component type, including buttons your bot can handle. Webhooks made with `guild.create_webhook` act as another service's: they belong to the guild owner, have no `application_id`, ignore components sent without `with_components`, and accept only link and other non-interactive components with it.
- `channel.clone()` now works. SimCord stores a channel's default archive time and default thread slowmode and gives them to new threads and posts whose creator chose none. A forum's default reaction, sort order and layout, and a voice channel's video quality, are stored too.

### Bug fixes

- Emit `WEBHOOKS_UPDATE` when a webhook is created, matching edit and delete webhook operations and Discord's documented gateway behavior. ([#53](https://github.com/SilentHacks/simcord/issues/53))
- Deleting a channel now removes its webhooks, invites, child threads (and their messages/poll deadlines), scheduled events, voice occupants, guild channel references, AutoMod channel references, and command-permission channel entries; deleting a category detaches its child channels and emits `CHANNEL_UPDATE` for each while preserving their overwrites. Tests that still fetched or executed a webhook, invite, thread, or scheduled event after deleting its parent channel now receive `NotFound` (`10015` for webhooks). ([#54](https://github.com/SilentHacks/simcord/issues/54))
- A scheduled event can only go from scheduled to active or cancelled, and from active to completed; a finished event can no longer be edited (`180000`). Tests that ended an event in one step must start it first. Fetching a stage that is not live now fails with `10067` instead of `10003`.
- Archived threads now refuse most changes, as on Discord: simulated members can no longer edit, react, pin or use commands in one, the bot cannot change one without unarchiving it in the same edit, archiving unpins a forum post, and deleting an archived thread reaches the bot as `on_raw_thread_delete`. Voting in one is refused too, and clicking a button or menu there raises `NotImplementedError`, because Discord does not document either. Tests that acted in an archived thread need to unarchive it or send a message first.
- AutoMod "send alert" actions now post a message in the alert channel, and `on_automod_action` reports `alert_system_message_id`, plus `message_id` when the message was not blocked. `execution.content` no longer ends in a stray newline. Creating a rule whose alert channel does not exist, or is a category or forum, now fails with `400` (`50035`).
- Banning with `delete_message_seconds` now deletes what the member wrote in that time, in every channel and thread, for `Guild.ban` and `Guild.bulk_ban`. discord.py asks for one day unless told otherwise, so a test that reads a banned member's messages afterwards needs `delete_message_seconds=0`. A bulk ban accepts at most 200 users, reports unknown users as failed instead of banning them, and raises `HTTPException` (`500000`) when it can ban nobody.
- Channel overwrite creation, replacement, editing, and deletion now share Discord's permission checks: `manage_roles` is required to edit/delete overwrites, non-administrators cannot set `manage_roles` in overwrites and can only allow/deny permissions they hold in the guild (or, for an existing channel, in its category); a `manage_roles` overwrite for the bot on an existing channel lifts both limits. Bulk channel moves (`PATCH /guilds/{guild_id}/channels`) now honour `lock_permissions` (requiring `manage_roles`), validate every entry before mutating anything, fail with `400` (`40009`) when more than one channel changes category, and allow position-only entries on hidden channels.
- Commands and interaction responses now follow Discord's limits. Syncing more than 100 slash, 15 user or 15 message commands in one scope raises `HTTPException` (`30032`), and so do more than 25 choices, over-long names, descriptions or choice values, or more than 8000 characters in one command (`50035`). A response type that does not suit the interaction, such as a component defer for a slash command, and more than 25 autocomplete choices are refused, and the bot can still answer afterwards. Raw deferred responses that also carry message fields such as `content` raise `UnsupportedField`. Tests that send any of these to Discord need to stay within the limit.
- Deleting a role now sends `GUILD_MEMBER_UPDATE` for every member who had it and `CHANNEL_UPDATE` for every channel that had overwrites for it, both before `GUILD_ROLE_DELETE`. Tests that count member or channel updates may see these extra events.
- Deleting a role now strips it from channel overwrites, emoji role lists, AutoMod `exempt_roles`, and command permissions; leaving a guild now removes all guild webhooks, invites, stage instances, voice states, guild commands, command permissions, and pending deadlines.
- Ephemeral interaction responses stay private across every read and mutation path: replying to an ephemeral message fails with `400` by default (and omits `referenced_message` when `fail_if_not_exists=False`), bulk deletion skips ephemeral IDs without deleting them or broadcasting them in `MESSAGE_DELETE_BULK`, and ephemeral sends no longer overwrite `channel.last_message_id`.
- Every list Discord sends in pages now honours its cursors, limit and documented order, and says when there is more: archived threads, pins, thread members, reactions, poll voters, bans, event subscribers and message history (`history(after=...)` no longer skips messages past the first page). Archived threads and pins come newest first, a pin reports when it was pinned, and `Guild.active_threads()` leaves out threads the bot cannot see. `Thread.fetch_members()` needs the members intent. Tests that relied on creation order may need their expected order changed.
- Gateway event delivery now matches Discord's intent, permission, and content rules: the bot's own `GUILD_MEMBER_UPDATE` arrives without the `members` intent, `THREAD_MEMBERS_UPDATE` hides other users' joins/leaves without `members`, invite/audit/ban/AutoMod events require their documented permissions (`manage_channels`, `view_audit_log`, `ban_members` or `view_audit_log`, `manage_guild`), `AUTO_MODERATION_ACTION_EXECUTION` blanks `content` and `matched_content` without `message_content`, and ephemeral message events follow `dm_messages` without `guild_id`/`member`. Grant the required intents or permissions in tests whose listeners expect these events.
- Interaction responses and followups now have `Message.application_id`.
- Invites with a non-zero `max_age` now expire on the virtual clock (`advance_time`); `max_age=0` invites never expire. Tests that advance virtual time past an invite's `max_age` must create it with `max_age=0` if the invite should remain valid.
- Kicking, banning, pruning, or removing a member—and deleting a voice or stage channel—now disconnects affected voice states (emitting `VOICE_STATE_UPDATE` with `channel_id=None` before `GUILD_MEMBER_REMOVE` or `CHANNEL_DELETE`).
- Literal path segments now beat wildcards, and ID wildcards no longer swallow unimplemented literal routes. `GET /guilds/{id}/roles/member-counts` and `GET /guilds/{id}/members/search` now raise `RouteNotImplemented`.
- Missing required REST fields, malformed IDs and cursors, conflicting history cursors, and out-of-range limits now return Discord `400` (`50035`) errors without modifying state instead of raising raw Python exceptions.
- Moderators can suppress embeds on other people's messages. Edited and published messages keep the bot's own reactions (`Reaction.me`), including in `on_message_edit`. A reply, thread starter or message-command response whose original was deleted now has a `DeletedReferencedMessage` in `reference.resolved`; "pinned a message" notices no longer include the original message itself, only its ID. Webhook sends with files always return the message.
- Pinning or unpinning a message now fires `on_message_edit`, marks the bot's cached message, and writes an audit entry. Renaming a channel no longer posts a message or fires `on_message`; only renaming a thread does, in that thread. Remove workarounds that skipped the extra message.
- REST requests now need the permissions Discord asks for. If a test fails with `Forbidden`, find its area here and grant the bot what is listed:

  - Bans: reading them needs `ban_members` or `view_audit_log`.
  - Prunes: estimating and running one both need `manage_guild` and `kick_members`.
  - Invites: listing a server's invites needs `manage_guild` or `view_audit_log`, and leaves out usage details without `manage_guild`. Deleting one needs `manage_channels` or `manage_guild`.
  - Emojis and stickers: creating one needs `create_expressions`. That is also enough to edit or delete the bot's own; others need `manage_expressions`.
  - Members: listing them needs the `members` intent to be approved.
  - Voice: fetching another member's voice state needs `connect`. Suppressing someone needs a stage channel.
  - Stages: starting, editing or ending one needs `manage_channels`, `mute_members` and `move_members`. A second stage in the same channel fails with `150006` instead of `50035`.
  - Scheduled events: creating one needs `create_events`, plus `connect` in a voice channel or the stage permissions in a stage. That is also enough to change the bot's own; others need `manage_events`. Events in channels the bot cannot see are hidden.
  - AutoMod: a rule with a timeout action needs `moderate_members`. New rules are off unless created with `enabled=True`.
  - Another application's ID raises `RouteNotImplemented`, or `NotFound` (`10002`) for monetization and server command permissions.
- Replies to context menu commands now carry Discord's own fields: `message.interaction_metadata.target_user` for a user command and `target_message_id` for a message command. Tests that read the raw `target_id`, `target_type` or `target_channel_id` keys need these names instead.
- Sending with a repeated `nonce=` within five minutes returns the first message instead of posting twice, and the nonce appears on the message. Discord's refusals now apply: replying to a deleted message (unless `fail_if_not_exists=False`, which sends an ordinary message), editing a poll message, bulk deleting duplicates, messages over two weeks old or messages in a DM, and reacting with text that is not an emoji. Tests that relied on these succeeding need to expect `discord.HTTPException`.
- Servers and invites now carry what Discord sends: member counts for `with_counts=True`, `invite.guild`, `guild.vanity_url_code`, and a bot role that `guild.self_role` finds. `guild.set_vanity_url()` now fires `on_guild_update`. The online count is always 0, because SimCord simulates no presence. A role created over raw HTTP without `permissions` now starts with those of `@everyone`.
- Simulated members now wait out a channel's slowmode (`BackendError` with code `20016`) unless they have `bypass_slowmode`, and cannot join a full voice channel (`SetupError`) unless they have `move_members`. Tests that send quickly in a slowmode channel need `env.advance_time(...)` between messages or that permission. The bot is never held back.
- Some thread and message changes now need the permission they need on Discord. In a locked thread only someone with `manage_threads` can edit messages or the thread; that permission is also needed to set a thread's slowmode and to add or remove a forum's moderated tags. "Added a member", rename and thread starter notices can no longer be deleted (`50021`), and AutoMod alerts need `manage_messages`. Give the bot the permission in tests that do this, or skip messages whose `type.is_deletable()` is false.
- Subscribing to a scheduled event twice, or unsubscribing without a subscription, no longer fires another user add or remove event.
- The audit log now records every audited change your bot makes over the API: channel overwrites, its own nickname, invites, webhooks, emojis, stickers, stages, threads, AutoMod rules, and channel and role positions were missing. Entries list only the fields that changed, a request that changes nothing writes no entry, and thread changes are logged as thread actions. Role changes are now in `entry.before.roles` and `entry.after.roles` instead of `options["$add"]` and `options["$remove"]`, and member moves, disconnects and prunes have no target, as on Discord. Update tests that count entries or read those options.
- The bot is now held to Discord's limits: how many webhooks, reactions, roles, channels, attachments, pins, invites, events, tags and overwrites fit, and which webhook names, invite uses, stage topics, AFK times, server names and role names are allowed. For example, the 16th webhook in a channel fails with `30007`, and a webhook name containing "discord" with `50035`. Set up larger worlds with the builders (`guild.create_webhook()` and so on), which have no limits.
- Threads and forum posts match Discord more closely. A post and its first message share one ID, the first message is not counted, and deleting a message lowers `message_count` but not `total_message_sent`. `create_thread` without a type makes a private thread, `invitable=False` is kept and enforced, and a private thread's creator can remove members. Refused now: a second thread on one message, threads inside threads or voice channels, unknown tags, undocumented archive durations, and a channel whose parent is not a category. Tests that need a public thread must ask for one.
- Threads now send the events and notices Discord documents. Starting one from a message fires `on_message_edit` for that message, sets `message.flags.has_thread` and `message.thread`, and puts a starter message in the thread. Adding or removing someone posts a notice in the thread, and creating a private or announcement thread no longer posts one in the parent. Joining sends `THREAD_CREATE`, and `Thread.me` survives a restart. `purge()` leaves join, rename and starter notices behind, because Discord lets nobody delete them. Tests that count messages in a thread or its parent may need new numbers.
- Webhooks now post where they are told to: `thread=` sends to, fetches from, edits in and deletes from that thread (waking it if archived), and a thread of another channel is refused. A webhook of a forum needs `thread=` or `thread_name=`, and `thread_name=` starts a real post, with its events and audit log entry. Renaming a webhook also names the messages it sends afterwards. Tests that found these messages in the parent channel need to look in the thread.
- `Client.create_guild()` and `Guild.delete()` now raise `RouteNotImplemented`: Discord no longer lets bots create or delete servers. Tests that used them to set up a server should call `env.create_guild()`.
- `Guild.edit()` now refuses (`50035`) a system, rules, updates or AFK channel that is not in that server, and an AFK channel that is not a voice channel. Creating a media channel raises `UnsupportedField`; before, it made a channel that behaved like no other. Tests must use a channel of the server being edited.
- `WEBHOOKS_UPDATE` now reaches the bot for channels it cannot view, and `TextChannel.webhooks()` and `Client.fetch_webhook()` work there when the bot has Manage Webhooks. Without that permission they raise `Forbidden` (`50013`). The bot can always fetch a webhook its own application created, and a webhook fetched or edited with its token has no `user`.
- `interaction.is_guild_integration()` is now true for commands and components used in a server; every interaction previously arrived without its installation owner.
- `on_typing` now reports the virtual time instead of 1 January 1970. Closing a DM no longer destroys it: sending to that user again uses the same channel, with its history. Tests that expected a new channel ID or a `NotFound` for a closed DM need updating.

### Documentation

- The documentation has been rewritten. The menu is now organised by what you want to do: get started, test a feature, set up and debug, background and reference. There is a new upgrade guide organised by the symptom a test shows, and a Preview protocol reference. Complete samples in the docs are now tests that run with the suite. Maintainer procedures (behaviour recordings, monetization recordings, visual calibration, benchmarks) moved out of the site into `maintainers/` in the repository, and old page addresses redirect.


## 4.1.0 (2026-12-21)

### Features

- Simulate guild outages and recovery, including startup, restart, and shard reconnect. Guild-owned bot requests fail loudly by default. For gateway-only outages, pass `allow_requests=True` to `guild.set_unavailable()` or to `env.create_guild(unavailable=True, ...)` before startup. Matching `env.inject_error` faults still take precedence. ([#50](https://github.com/SilentHacks/simcord/issues/50))
- Use `WebhookHandle.url` to seed stored webhook subscriptions in tests, including for guilds that start unavailable. Use `env.clear_injected_errors(guild=...)` to remove faults scoped to a recovering guild, or omit `guild` to remove all injected faults. ([#50](https://github.com/SilentHacks/simcord/issues/50))

### Bug fixes

- Injected server errors now follow discord.py's retry policy. A single REST 500 (or a single webhook 5xx) is retried once virtual time advances. For a bot handler, drive the first retry with `await env.advance_time(1)`; an SDK request awaited directly by the test advances time as needed. To test a failure that reaches your bot, inject `times=5` or `times=None` and use `await env.advance_time(25)` to exhaust the virtual backoff. REST 503 still fails immediately. ([#50](https://github.com/SilentHacks/simcord/issues/50))
- Live guild creation now dispatches `on_guild_join`. Startup and restart dispatch `on_guild_available` and finish requested member chunking before `on_ready`, without advancing the clock. `env.settle()` now waits for shard reconnect handlers. Injected server failures raise `discord.DiscordServerError` when the request fails. ([#50](https://github.com/SilentHacks/simcord/issues/50))
- Simulated webhook tokens now work with `discord.Webhook.from_url()` using either `client=` or `session=`. ([#50](https://github.com/SilentHacks/simcord/issues/50))

### Miscellaneous

- Allow PyAV 19 in the optional Preview and screenshot extras, and refresh the locked media dependency to PyAV 19.1.0 (18.1.1 on Python 3.11). ([#49](https://github.com/SilentHacks/simcord/issues/49))


## 4.0.1 (2026-11-20)

### Bug fixes

- Settlement timeout diagnostics for an unknown wait now explain that `env.external_wait(...)` must wrap the awaited input inside the bot task, how to declare it from a test without SimCord-specific bot code, and that a component prompt can await `view.wait()` instead. Settlement semantics are unchanged: application-owned futures still time out unless declared. ([#47](https://github.com/SilentHacks/simcord/issues/47))

### Documentation

- Add the "A command waits for its own prompt" recipe, covering a slash command that sends a button prompt and resumes after the click, either through `view.wait()` or a test-side `external_wait` patch of the bot's wait function, and link it from the components, interactions and stability guides. ([#47](https://github.com/SilentHacks/simcord/issues/47))


## 4.0.0 (2026-11-09)

### Features

- Add an independently recorded 184-scenario Discord behavior ledger, receipt-safe manual recorder and recovery tooling, permission-endpoint cross-checks, strict offline mismatch/stale-gap ratchets, and a generated dated evidence table. Deliberate metadata and pre-rollout REST differences remain explicitly documented rather than counted as parity.
- Add permission explanations, structured denial details on HTTP request records and transcripts, observed-permission reports, and explicit degradation assertions. Nonthrowing history and pin-list checks contribute observed flags without inventing HTTP errors. `pytest --simcord-sweep` reruns passing function-scoped tests with authentic permission revocation, reports unhandled bot exceptions/timeouts and application assertions with source locations, and distinguishes unsupported configurations from exercised coverage, including xdist runs.
- Project the bot's gateway cache through Discord channel obfuscation and omit hidden channels from guild REST channel listings. Role, overwrite and bot-membership changes refresh visibility; authoritative test handles retain their real data. Deferred gateway delivery retains emission-time access rather than authorizing old events against later permission changes. There is no legacy-visibility opt-out. See the permissions guide for the distinction between documented behavior and unrecorded field details.

### Bug fixes

- Match independently recorded Discord behavior for message payload permissions, reply/history access, reactions, pins and crossposts; archived and locked threads, creator edit authority, voice/stage text access, mentions and silent effects. Require `pin_messages` rather than `manage_messages` for bot and simulated-user pin/unpin operations. Add announcement threads and required forum tags, enforce captured validation boundaries and error trees, reject invalid timeouts and message targets, and normalize stored application commands with atomic bulk validation. See the 3.x-to-4.0 migration guide and dated behavior ledger for deliberate gaps and bot-versus-actor boundaries.
  Keep permission reads side-effect-free during sweeps, report unsupported role-sharing transitions explicitly, preserve visible voice departures without exposing hidden destinations, and round-trip forum pin flags. Reject NSFW enabling on commands and channels while keeping unrelated previews usable; observe requested permission-dependent send effects and preserve exact Administrator permission explanations.
  Skipped revocation lifecycles no longer count as exercised coverage, and previously captured unhandled bot failures retain precedence over skips.

### Miscellaneous

- Allow PyAV 17 and 18 in the optional Preview and screenshot extras, and refresh the locked media dependency to PyAV 18.1.0.
- Repair the weekly discord.py development-branch check by installing Preview/browser dependencies and retaining the upstream SDK installation instead of resynchronizing it back to the locked release.


## 3.3.0 (2026-11-02)

### Features

- Add the aware `start_time` option to `Env`, `simcord.run` and pytest markers, applying a validated UTC origin before fixtures and startup while preserving the deterministic default and elapsed time across bot restarts. Application and SQL clocks still require explicit application clock injection.

### Bug fixes

- Recognize discord.py's native typing interval as a virtual-only wait while preserving the initial typing request, every five-second refresh, HTTP work, and normal cancellation and lifecycle cleanup.
- Deliver already-real-due native asyncio cancellation deadlines through blocked input during automatic clock advancement, preserving chronological resource/timer processing, strict settlement, executor ownership, and undelivered settlement failures.

### Documentation

- Clarify the guild-versus-DM handle scopes enforced since 3.2.1, with actionable setup errors and migration examples: use `member.user.send_dm(...)` for DM messages and `member.user` for DM slash commands, autocomplete, components, and modals. The existing `member.send_dm(...)` convenience remains supported; accepted and rejected actions are unchanged.


## 3.2.2 (2026-10-31)

### Bug fixes

- Detach nested AutoMod create/edit inputs and returned rule data so SDK object mutation cannot silently change enforcement. Lazily retain visited keyword patterns on each live rule, replacing preparation when its actual keyword filter changes and avoiding dependence on the shared regex cache.
- Synchronize per-Env callback publication, retirement and settlement snapshots when owned executor threads schedule callbacks. Preserve cancellation, context and exact-once completed effects without holding the lifecycle lock while user callbacks run.
- Settlement now considers the earliest live recognized wake across tracked and native timers, so a later timer cannot make an actor operation return before an earlier wake completes. Future-valued timer results are not mistaken for wake targets. Retired callbacks release their Handle links without changing native cancellation, Context or error behavior.
- Payload detachment uses exact type identity for its wire fast path. Custom metaclass equality can no longer bypass independent copying or the original whole-graph deepcopy hooks and failures.
- Retire all live message deadlines before publishing explicit finalization of a shared backend Poll, including when a subscriber raises. Keep automatic Poll expiry index-driven without an additional alias index.
- Preserve scheduled-event pass membership during synchronous subscriber creation without losing later-event rescheduling. Accept unhashable AutoMod string keywords and keep text-identical keyword definitions distinct with lazy positional preparation. Centralize edit preparation and callback-index lifecycle ownership while preserving upload atomicity, deferred-response identity, cancellation and native callback behavior; remove the superseded sleep recognizer.
  Keep the standalone attribution overlay aligned with the canonical edit commit so documented comparison runs remain executable.

### Miscellaneous

- AutoMod lazily skips impossible ASCII keyword matches before compiling or searching regexes, using the existing live-rule preparation owner. Keyword priority, Unicode and wildcard semantics, in-place edit detection and detached rule payloads are unchanged. No-rule, early-hit and Unicode workloads are not claimed as universal speedups.
  Deferred preparation retains the original keyword's regex definition, including across equal-valued string-subclass replacements.
- Reconstruct send, edit and history dispatch worlds for every measured benchmark round, including their HTTP/transcript state. Add a small complete command/reply scenario to the existing public-operation lane and distinguish its setup/shutdown scope from bare dispatch and stress workloads.
- Reuse the publication schema fingerprint when validating live command catalogs, hashing only published keys without reconstructing wire option trees. Preserve live permissions, stale-entry removal, bounded publication and refresh behavior.
- Reduce settlement CPU for bots with live Views and native I/O: drain owned progress before rescanning SDK waits, and read verified View lifecycle fields directly rather than scanning their attributes. Preserve completed effects, executor ownership, virtual time and settlement deadlines. Add a fresh-world local-I/O/live-View scenario to the existing reported benchmark lane without adding caches or scheduling indexes.
- Avoid redundant wait recognition when neither an owned task nor its waiter has an indexed timer wake. Skip Preview mention/emoji discovery and command-map construction when all relevant message texts lack their opening syntax, preserving everyone mentions, channel mention inventories, rendered search and live authorization. No new cache, scheduler, ownership representation or tuning option; sparse search, repeated composition classification and expanded reply-history retention retain their existing scaling limits.
- Detach nested REST/SDK message responses, edit inputs and retained HTTP/gateway history from canonical state and live subscriber envelopes. Complete fallible ingress detachment before upload, deferred-response and index side effects; retain shared-Poll and ordered subscriber/partial-commit behavior. These correctness fixes add copying CPU and retained-memory costs. Avoid task scans for callbacks without wake targets, eager ordered-bucket allocation, unchanged message index membership updates and per-ID removal of discarded channel buckets. Exact rendered Preview text search now seeks bounded pages with correct surviving-pivot witnesses and empty-page semantics; sparse/absent queries remain linear. No new dependency, cache, retention policy or public protocol change.

  Preserve previously functioning deep reply ancestry using stack-safe wire-payload detachment at event, response and SDK parsing boundaries. Keep independent mutable snapshots and custom-data deepcopy behavior; avoid an unused live envelope when no subscribers exist. Add reproducible interleaved original/correctness-reference/optimized comparisons rather than attributing all measured overhead to necessary isolation.
- Reduce simulator CPU overhead in callback tracking, wait classification, virtual-time scheduling, component preparation, bounded history/entitlement queries, and Preview projection. Wake settlement on tracked progress rather than imposing a callback-only polling delay. Preserve detached request/result payloads and authorization; mutate indexed backend state through Backend methods, not raw internal fields. Ordered selection adds the pure-Python Sorted Containers runtime dependency. Rejected actor/webhook message validation no longer leaves partially installed upload assets.

  Retire callbacks canceled during settlement and inactive due poll schedules without waiting for a safety sweep. Preserve traversal-order errors when malformed deadlines and mixed timezone awareness coexist.


## 3.2.1 (2026-10-24)

### Bug fixes

- Fix obsolete preview responses restoring an older viewer, and reauthorize cached references, identities, command catalogs, and retained autocomplete results without publishing unrelated edits. Centralize browser read/poll ownership and capture geometry; release evicted media, clear private modal and command-picker state, preserve native keyboard focus, and make simulated layouts follow their logical viewport. Preserve affected-message diagnostic navigation and terminal completeness across Inspector redraws; recover cached catalogs even when an obsolete read fails. Keep protocol 3 and status schema 1 unchanged; add development-only checks for the extracted JavaScript boundaries.

  Give browser actions, assets, catalog observations, File-bearing drafts and rendered surfaces explicit lifetimes; strictly check all first-party JavaScript and preserve frozen publication/result provenance across revocation and capture. Validate compound member/voice and forum mutations before committing state, enforce actor and bot REST authority without conflating token access, and track actual executor execution separately from caller cancellation. Split capture configuration, journal/recovery and transport responsibilities; independently verify exact API test-grant provenance and retain distinct capture crop policies. Networked reference capture now requires aiohttp 3.12+ to prevent implicit uncertain-write retries; Preview library requirements are unchanged.

  Preserve supported native SDK overwrite targets while rejecting foreign state and cross-guild roles/members; apply existing-emoji reaction permissions consistently in actors, REST and preview controls. Keep newer Reply intents when older sends settle, reconcile refreshed entity selections, and restore Escape after applying modal choices. Verify captured animation content and timing without depending on unrelated avatar antialiasing.

  Move selection-state reporting into its owner, leaving the bootstrap to assemble read-only status.

  Observe native executor submission and completion independently of failed or cancelled caller facades, including initializer rejection and picklable process-pool calls. Preserve live gateway, shard and webhook machinery after a native-work shutdown timeout. Keep deleted session-owned grants out of later baselines without weakening receipt checks. Preserve earlier bot avatars when a human DM message is focused or captured, while retaining live revocation checks; construct uncached SDK messages with native partial channels.

  Release successful executor callables without retaining them until long-lived parent tasks finish; preserve unobserved-error handling.

  Reject DM and cross-guild service-message references at the fixture boundary while preserving valid same-guild, cross-channel references. ([#41](https://github.com/SilentHacks/simcord/pull/41))


## 3.2.0 (2026-10-22)

### Features

- Add offline SKU and entitlement simulation: catalog/history/live fixtures, six REST routes, interaction access, gateway lifecycle, consumable fulfilment, replay and restart reconciliation. Publish explicit uncalibrated Discord edge policies and the observations needed to reach parity. Unify virtual UTC with chronological resource/timer advancement and supported SDK clock helpers; allocating IDs no longer moves time. Enforce one live Env per loop and preserve application entitlements when the bot leaves a guild.

  Retain undelivered automatic-clock settlement failures until a public operation receives them, and select pytest virtual UTC from the unique running environment even when fixtures also expose inactive foreign worlds.

  Add an opt-in user-subscription reference recorder with hidden token entry, raw protocol evidence, authorized interaction checkpoints, session-owned test-grant cleanup and a local boundary self-check.

  Correct reference-recorder subscription scope detection using named SDK flags; accept unpublished user SKUs and reject guild-only or ambiguous matches.

  Fix stalled reference interaction checkpoints by decoding discord.py's supported raw Gateway receive event; exercise probe advancement through a local WebSocket and SDK dispatch in the self-check.

  Preserve rejected different-SKU and post-deletion recreation probes as reference evidence without aborting the remaining subscription capture sequence.

  Add a manual Application Test Mode purchase capture mode for consumable/repeated consumption and durable wrong-kind consumption. Require operator test-mode confirmation and new type-4 app/SKU/user-matched entitlements before consumption; retain purchase IDs and leave preexisting/live entitlements untouched.

  Prepare remaining reference evidence with a paced rejection/duplicate/pagination runner, optional guild and legitimate lifecycle capture, durable ownership journals and safe recovery. Add a raw-evidence validator for new and existing bundles; report unavailable prerequisites without claiming full parity or repeating purchase flows.

  Extend the follow-up recorder with unpublished same-app guild SKU selection, two-server/two-member projection checks, cross-scope grant ordering and owner validation. Add explicit fresh deleted-unconsumed purchase capture and optional zero-total team live-upgrade capture, with per-server command provenance, raw-evidence validation, resumable manual purchase IDs and persistent real-subscription cancellation obligations.

  Fix checkout baselines stopping on 100 retained test grants by traversing complete history and validating both cursor branches. Resume blocked checkout stages without replaying completed guild/purchase sections, correlate interaction checkpoints to their accepted invocation, print blocker reasons and numbered checkout steps, and retain deleted-unconsumed evidence without a stale missing-fixture blocker.

  Recognize observed PURCHASE-type live subscription entitlements alongside APPLICATION_SUBSCRIPTION for selection and cancellation recovery, retaining exact app/SKU/user and type-4 mutation boundaries. Preserve cancellation-only recovery after failed checkout identification and validate cleaned historical commands across recorder resumes.

  Use complete subscription-list objects as authoritative cancellation proof instead of discarding them when a redundant detail lookup fails. Clear stale blocker reasons after positive verification and retain exact-reference, audited offline recovery without repeating Discord actions or altering raw protocol streams.

  Add an expiry-only follow-up that derives and hashes an authenticated canceled-subscription source, reuses its before interaction, revalidates the real billing schedule, captures entitlement/subscription events and polls, and needs one post-end command. Automate a provenance-safe post-end sandbox grant probe/cleanup, preserve late-start and unavailable-reporting limits, and resume without repeating successful interactions or known grant outcomes.

  Add an immediate upgrade/scheduled-downgrade follow-up linked to existing canceled-A evidence. Reuse, resume or freely restart A, capture A→B and cross-tier sandbox overlap, record pending B→A renewal, and verify cancellation for every managed real entitlement. Preserve missing-probe-only recovery, bounded read-only propagation settling and raw downgrade evidence links; reject manual/wrong-type/SKU/owner create receipts before cleanup ownership.

  Calibrate monetization against bounded Discord reference captures without claiming full parity. Migrate catalog fixtures to explicit subscription groups and matching scope flags; interaction entitlements are stably guild-first, while REST pagination descends for default/before and ascends for after. API test grants retain null dates and guild bot purchasers, cross-tier scoped subscription conflicts, structured owner-validation errors and corrected Invalid SKU/Unknown SKU statuses. Consume/delete now reject repeats or deleted rows with calibrated errors; type-4 purchases permit DELETE without implying recorder cleanup ownership. Correct consumed-field presence and fulfillment/source metadata, preserving observed upgrade UPDATE snapshots separately from committed REST state. Document discord.py 2.7.1 raw-history traversal and distinguish fixture policy, unsupported billing/reporting and unverified lifecycle boundaries.

  Harden recorder credential redaction and verify test-create receipts before granting cleanup ownership. Require explicit unconsumed state for consumables while preserving omitted consumed fields on durable purchases.

### Miscellaneous

- Require certifi>=2026.10.19 for documentation dependencies and update the lock, removing the affected eMudhra root certificate from its CA bundle. Existing environments require a separate dependency sync.


## 3.1.0 (2026-10-16)

### Features

- Thinking interaction defers now create fetchable, stable-ID originals; completing them through the first followup preserves defer-time visibility, while later followups are independent. Initial callbacks expire after three seconds (`10062`), separately from 15-minute continuation tokens (`10015`) and deleted originals (`10008`).

  Add native actor and SDK forwarding with immutable rich snapshots, shared Message Content projection, permissions, and frozen Preview media authorized against the forward rather than the live source. Reject foreign-environment message handles before deterministic-ID resolution. Already-forwarded sources remain explicitly unsupported; snapshot metadata is copied while immutable CDN bytes are reused.

  Keep strict task-scoped settlement diagnostics, but withdraw the unsafe blanket framework-run adapter recipe: only verified external handoffs should be declared, and no generic pydantic-ai adapter is established.


## 3.0.2 (2026-10-16)

### Bug fixes

- Honor explicit application Message Content approval on REST message responses independently of Gateway intents, including nested references. Restore ping-enabled replies to regular bot messages without exposing replies to interaction responses, preserve contextual interaction/token access, and keep backend fixtures complete. The default `approved_intents=None` retains unrestricted REST access; explicit absent approval is restricted.

  Explicitly unapproved applications now receive redacted REST content, so tests that previously relied on unauthorized reads may fail and expose consumer bugs. Selecting a message in an interaction does not authorize later REST reads. Reply wire metadata and edit/deletion details remain offline-tested rather than live-Discord calibrated.


## 3.0.1 (2026-10-06)

### Features

- Actors now refuse application commands that are not visible to the user in the current context, with stable visibility reason codes. `UserHandle.slash()` and `UserHandle.autocomplete()` exercise bot-DM commands, and `available_commands()` lists the slash-command leaf invocations visible in a channel or DM. Channel mutations and command registration reject unsupported input fields before changing state.
- Slash commands and autocomplete now enforce Discord option constraints with structured `OptionError` codes, and `ATTACHMENT` options accept `(filename, bytes)` uploads.
- The local Preview now includes a slash-command picker in Conversation layout, showing only commands available to the active viewer and channel. It supports typed options, choice, entity and autocomplete suggestions, attachments, and validation, then runs a real interaction so responses, followups, modals, and ephemeral visibility appear through the existing Preview receipts and response controls. Its authorized command catalog is fetched separately from the state snapshot.
  Picker presentation now follows supplied Discord screenshots with a full-composer popup, application rail, compact command rows, framed context bar, and inline option pills. Entity suggestions load on focus; Boolean values display as True/False and can be typed case-insensitively.
  Keyboard navigation reaches all composer buttons without trapping focus; Boolean suggestions follow typed values. Commands can be submitted in command-only channels, and failed submissions restore the retained draft's editable controls.

### Bug fixes

- Changing the preview URL fragment now reloads the page and activates the new preview session instead of retaining the previous capability.
- Direct-message previews now identify the bot as the recipient and use Discord-style @ labels in the channel header and composer.
- Message edits now preserve immutable Discord flags, including ephemerality, so editing an ephemeral Components V2 message cannot expose it to other viewers.
- Re-syncing application commands keeps the IDs of existing commands, as Discord's bulk overwrite does.
- Keep channel-message avatars, text width and wrapping invariant when focus changes; avoid prematurely truncating short channel names, including beside long topics. Separate author groups from compact continuations, tighten initial date-divider placement, enlarge standalone emoji, and soften body-text contrast while retaining the licensed Noto fonts. Format message headers and day dividers using the configured locale and timezone. Managed captures continue to exclude developer controls; these improvements do not certify Discord visual parity.
- Match preview poll cards to Discord's single-select and multi-select layouts, including selection indicators, full-row percentage fills, vote counts, time remaining, disabled voting, results navigation, and vote removal. Countdown labels update on refresh, and narrow cards reflow results without clipping. Preview polls continue to use the bundled offline text and emoji fonts.

### Documentation

- Showcase the real offline Preview in the README with Components V2 containers, sections, thumbnails and media galleries, rich embed edits, interactive button states, a booking modal, Discord-style poll voting, and spoiler reveal. Include a render gallery with a slash-command picker screenshot and a reproducible browser recorder using scenery-only artwork, with absolute asset URLs so the showcase also renders on PyPI; the demo establishes functional behavior, not Discord pixel-parity certification.

### Miscellaneous

- Remove unused internal command resolution, parser forwarding, capture bookkeeping, and unmatched Preview CSS without changing supported behavior.
- Separate internal Preview action preparation, authorized projections and queries, frontend controllers, modal submission, environment runtime bookkeeping, and media decoding steps while retaining supported public APIs and behavior.
- Publish SimCord 3.0 as 3.0.1, the first supported 3.0 release. The mistakenly published 3.0.0 remains yanked on PyPI; its distribution filenames cannot be reused. This release includes the 3.0 features and breaking migrations documented below, together with the latest preview layout and poll fixes.


## 3.0.0 (2026-10-05)

### Features

- Discord message parity now retains sticker items and upload metadata, TTS, and allowed-mention notification policy. Pin/thread/member/channel service messages are typed and affect channel history; application-command responses retain command and target metadata. Static PNG stickers can be previewed safely; animated formats and blocked Discord visual-reference captures are explicitly incomplete rather than represented as calibrated parity. ([#8](https://github.com/SilentHacks/simcord/issues/8))
- Preview now parses message, Text Display and embed text with field-specific safe Markdown, resolves authorized mentions and custom emoji, formats all Discord timestamp styles from the published time profile, and highlights fenced code using a pinned offline grammar set. Unknown languages remain plain code; custom emoji without authorized supplied bytes remain unavailable. ([#9](https://github.com/SilentHacks/simcord/issues/9))
- Preview media manifests now distinguish retained source bytes from validated display readiness and publish EXIF-oriented intrinsic dimensions. Shared normalized variants are charged once; browser media loading is generation-aware and uses only local blob URLs. Images keep their intrinsic ratio, spoilers and text previews are accessible, and an Escape/arrow-key lightbox restores focus. File cards provide safe text preview and explicit download actions without embedding SVG or HTML. Multi-image attachment mosaics remain uncalibrated: the available `ref-11-attachments-idle` evidence covers one image only, so the preview retains a bounded vertical-list fallback rather than inventing 2–10-image geometry. ([#10](https://github.com/SilentHacks/simcord/issues/10))
- Preview media now keeps original downloads separate from validated browser display and deterministic captures. Animated raster and licensed expression-free Lottie stickers play interactively; screenshots select `media_time`. Optional PyAV support validates audio/video, reports codec transformations, and provides accessible native players. Source/display/capture ceilings, a bounded serial worker, per-session memory accounting, and live authorization checks apply. Audio/video availability depends on platform decoder/encoder support; unsupported codecs remain download-only. ([#11](https://github.com/SilentHacks/simcord/issues/11))
- Redesign the browser Preview as a Discord-inspired workbench with a compact app bar, readable authorized message navigation, responsive drawers, and an on-demand tabbed inspector instead of the sprawling toolbar and vertical diagnostics strip. Present human-readable action results and recovery guidance, keep viewport and capture tools outside the simulated surface, and place multi-select draft helpers beside their menu. Preserve page-local layouts, real callbacks, authorization, and managed capture isolation; fix local channel rendering so select drafts and other local interaction state update visibly.

  Keep mobile inspector isolation across snapshot and resize updates, preserve panning access to oversized fixed viewports, restore owning select focus after draft helper actions, retain the avatar gutter in narrow focused-message views, and preserve custom dimension drafts while refreshed state is published.

  Fix line-scoped subtext, including multiline spoilers with a shared reveal, and highlighted declarations; conceal formatted spoiler descendants and exclude unrevealed container media from lightbox navigation. Preserve accessibility after failed spoiler media loads, expose original downloads for all inline attachments, honor legacy file spoilers, and wrap playback controls in narrow columns.

  Keep dropdown scrolling and modal search/selection focus stable, support clearing optional selections and minimum-length optional text, cancel keyboard focus-out drafts, and disable clear controls with their owner. Keep searched channel targets visible and keyboard navigation focus intact; reconcile delayed lost send receipts in both stored drafts and the visible composer without discarding newer typing. Honor small exact captures, distinguish duplicate summaries, clear corrected viewport warnings, offer safe clipboard recovery and visible callback outputs, and improve timestamp contrast. Extend the real dogfood gallery with Markdown/media boundaries, editable messages, replies, reactions, polls, and callback outcomes. ([#22](https://github.com/SilentHacks/simcord/issues/22))
- Add a local, human-operated Discord reference capture kit with setup instructions and a self-contained agent handoff. Reuse the shared gallery payloads in the official test bot, export exact fixture assets and input hashes, and capture prepared UI with explicit provenance, lossless crops, no-overwrite protection and private allowlisted evidence export. Login and all Discord interactions remain manual; new captures are unreviewed, not parity certification.

  Preserve the bot's actual guild display identity in exported provenance even when member context is absent from its cache.
- Make the error-prefix acknowledgement and detached mutable result observations introduced by the 2.3 bridge unconditional; remove the temporary `future_behavior` option and legacy aliasing paths. Result handles remain live, explicit `raise_errors()` checks all captured errors, and later/shutdown errors still fail teardown. Integrate the released 2.3 shared message validation, atomic forum preparation and Python 3.14.8 shield-wait correction while preserving 3.0 sticker, mention, webhook identity and system-message behavior. Complete structural schema coverage for all 17 protocol-3 action kinds without changing runtime authorization or replay checks. The maintainer approved releasing 3.0 with explicitly documented preview evidence gaps; this is not Discord calibration or screen-reader certification.
- Polish the local preview with a restrained, independently styled SimCord toolbar and compact message navigation around the Discord-like conversation. Add consistent accessible SVG action icons, an auto-growing Enter/Shift+Enter composer with IME protection, expanded safe text-attachment previews, and hover/focus/touch image-download controls. Replace the boxed image lightbox with a preview-scoped scene showing authorized author/time, fit/zoom, keyboard/drag/touch panning, spoiler-safe navigation, and original-byte download/open actions. Preserve actor callbacks, authorization, page-local state, and exact capture boundaries. The checkout gallery includes a media/composer walkthrough; this does not certify Discord visual or interaction parity.

  Late file selections remain visible and removable after a modal redraw.
  Keep viewer avatar loads and original-image links scoped to the active image draw across Refresh and delayed navigation.

  Record actor mutations before settlement so failed, timed-out and cancelled receipts remain truthful.
  Redact channel topics and history boundaries immediately on permission revocation. Keep Unicode
  paging tokens bounded, discard stale derived media on source replacement, and allow explicit retry
  after transient worker failures. Validate and freeze animated emoji during captures, respect code-span
  and escape boundaries in spoilers, require MarkdownIt 4.1+, and derive font metadata from its validated
  manifest instead of a second inventory.

  Keep browser readiness false while actions or page intents are pending, including resize
  reconfiguration, so consumers do not interact with a render about to be replaced.

  Restore newly-created thread event routing and forum parent updates. Render poll answer text as
  accessible voting choices. Reject lost candidate cursor anchors before admission and recover retained
  queries on publication. Apply the selected timezone and deterministic emoji capture time to modal text.
- Validate the returned private calibration pack against its immutable archive and full sidecars, register an uncertainty-aware Ash profile, and replay its bot messages and visible states through the actual local preview. Emit natural-size captures, geometry/font diagnostics and per-capture comparison/gap reports without resizing references or certifying parity.

  Correct shared embed thumbnail/field layout and image aspect, two-item gallery geometry, obscured spoiler pixels, button focus and channel hover contrast, and role-option decoration. Keep select constraints accessible without adding default helper rows to the bot message; preserve visible validation errors. Refresh channel entity menus when query loading completes.

  Shorten the reference text-modal feedback label to meet Discord's 45-character limit. Verify the real offline bot-to-modal dispatch and document the narrow live bot-log/recapture follow-up; offline success does not establish the live timeout cause.

  Keep non-image spoiler media concealed until reveal, and clear entity listbox loading state after unchanged queries in channel, message and modal layouts. Mark callback buttons unavailable while an action or its publication is pending, retaining their keyboard focus and declared disabled state.

  Validate fresh exporter packs with dynamic inventories and an optional externally supplied archive
  fingerprint, without inheriting historical visual judgments. Replay documented select and V2 states
  with explicit crop recipes, retain honest evidence gaps as dogfood status evolves, and correct the
  optional single-select modal label so the real launcher acknowledges and opens it.

### Bug fixes

- Resolve receipt targets only for target-dependent preview actions, so deleting a stale focused message does not block an unrelated composer send. Native service messages now expose their recipients and referenced messages, and channel/thread notifications carry their actual names while preview presentation remains separate.
- Reject non-canonical Base64 cursor encodings, including changes to unused padding bits, consistently across message and candidate queries.
- Legacy embed previews now compose mixed field runs, thumbnails, images, author/footer metadata, timestamps, and provider attribution without a fixed thumbnail reservation. Embed media plays only from authorized offline bytes; external-only media remains unavailable, suppressed embeds leave message content and attachments visible, and reference geometry stays blocked pending measurements. ([#12](https://github.com/SilentHacks/simcord/issues/12))
- V2 galleries now use a responsive intrinsic-ratio grid, retain image descriptions as alt text, support keyboard spoiler reveal, and render zero/nonzero container accents correctly. Browser coverage exercises 1-, 3-, and 10-item galleries, narrow width, and component/media suppression and reuse; backend validation tests reject unknown type 20 and illegal V2 message compositions.

  Reference geometry remains blocked: `tests/fixtures/preview/measurements.json` → `historical-family-v2` requires authorized Discord interaction notes and measured crop/region coordinates, including mixed-aspect gallery captures across counts 1–10 at wide and narrow message widths. No reference parity budget is claimed. ([#13](https://github.com/SilentHacks/simcord/issues/13))
- Button previews now preserve all six style colors, use responsive rows for long labels and emoji controls, and expose keyboard focus intentionally even though the dated reference showed button focus equal to idle. Disabled links cannot navigate; disabled controls and style-5/6 controls are not dispatched as callbacks.

  Premium details are strictly caller-supplied through `sku_presentations` (`name`, `price_text`, `locale`, optional offline `icon_url`); values are never inferred or formatted. Missing metadata reports `premium-sku-metadata-missing`. A click only reports that purchases belong to Discord outside the message surface. No proprietary shop icon or purchase backend is included.

  `historical-family-buttons` calibration remains blocked: `measurements.json` has no crop regions, region boxes, or wrap points, and no legitimate SKU price/icon observations. No Discord button geometry or premium price/icon parity is claimed. ([#14](https://github.com/SilentHacks/simcord/issues/14))
- Select previews now use a select-only combobox/listbox: focus stays on the trigger, keyboard navigation exposes the active option, entity selections keep identity decorations, and long lists are viewport-positioned and scroll the active option into view. Candidate updates prune stale local choices without dispatching.

  The uncalibrated input fallback is explicit: single choices commit immediately; multi choices toggle until Enter, trigger close, or outside click and commit only within min/max; Escape and blur cancel. Message selections use the existing callback only on valid commit, while modal choices remain local until submit. Clearing a required modal select validates locally instead of sending an invalid request. No search or Apply control is inferred.

  `tests/fixtures/preview/states.json` marks `select-commit` and `select-cancel` blocked pending authorized Discord client access, a private test server/application, permitted fixture assets, and an interaction trace. `historical-select-popup` has no measured popup region boxes in `measurements.json`. Exact per-variant pointer, keyboard, clear, and commit parity is not claimed. ([#15](https://github.com/SilentHacks/simcord/issues/15))
- Modal previews now render the projected application identity and disclosure, title, close control, and viewport backdrop. The dialog remains bounded by the preview viewport and scrolls normally; surface screenshots no longer expand modal content. Labels, legacy text rows, Text Display, text/select/radio/checkbox/file-upload controls, effective defaults, and local field-associated validation feed the real Python modal action. Python remains authoritative. Upload copy matches SimCord's 10 MiB per-file and 25 MiB per-action limits; this may be lower than Discord's current allowance.

  Modal visual and interaction parity remains uncertified. `historical-modal-window` is non-comparable because the original crop includes Discord navigation; `historical-family-modals` has no measured region boxes, spacing, or wrap points. The modal validation and select transitions in `tests/fixtures/preview/states.json` remain blocked pending authorized Discord client/application access, permitted assets, and interaction traces. The bounded accessible rendering is a functional fallback, not invented measured geometry. ([#16](https://github.com/SilentHacks/simcord/issues/16))
- The independent preview review corrected channel component actions targeting the wrong message, centered focused history and kept its paging cursor consistent, removed private pending draft content from the browser's public status, and reauthorized message-linked media against the live message before serving cached bytes. Capture recipes now block unsupported or unobserved states instead of writing mislabeled evidence; a real idle and select-popup capture exercise the corrected runner. ([#19](https://github.com/SilentHacks/simcord/issues/19))
- Preview Markdown emits safe absolute HTTP(S) bare links only in link-enabled fields; fuzzy domains/emails and unsupported protocols remain plain text. Shared summaries conceal spoiler bodies and truncate at grapheme boundaries. Native font fallback now uses the full pinned Noto Color Emoji build, including regional flags; rendered Unicode glyphs were exercised across text and controls in Chromium. Substitute artwork remains an explicit, uncertified Discord-fidelity deviation.

  Preview snapshot and action consumers now use breaking protocol 3, with bounded authorized message and control-scoped candidate pages, typed causal receipts, and no protocol-2 compatibility shim. Screenshot viewport/layout overrides are capture-local and reports carry versioned visible-crop geometry.

  Preview preserves unchanged native media players across select redraws, captures swallowed View/Modal callback errors in Env.errors, and reports failed settlement without retrying callbacks. Meaningful error/recovery announcements are deduplicated; downloaded support reports omit private content, drafts, identifiers, URLs and raw exceptions.

  Native interaction webhook fetch/edit/delete now require admitted original/followup ownership, rather than accepting any message in the interaction's channel. Behavioral core checks cover malformed mention/sticker payloads, external sticker authorization, callback rejection without consuming acknowledgement, and protection of ordinary channel messages.

  Preview summaries no longer reveal Text Display spoiler bodies, and their schema matches grapheme-safe truncation. Presentation-only changes retain history anchors; viewer changes clear prior private activity. Observed receipts recover transport diagnostics, Close can escape an unadmitted uncertain action without replay, cached select identities are reauthorized on publication, and replaced rendering surfaces no longer retain obsolete failures. ([#21](https://github.com/SilentHacks/simcord/issues/21))
- Preview readiness now waits for retained message/modal media, avatars, and premium icons across redraws; late failures remain incomplete while their DOM owner is present. Viewer changes and bot restarts reload media under the new authorization boundary rather than reusing disposed players. Browser status exposes the strict protocol-3 public fields without internal draft, close-probe, or rendering-owner bookkeeping. Active incomplete diagnostics survive the bounded historical log until their surface is repaired or removed.

  Channel captures pin a bounded history window containing the requested target and crop the rendered message rather than its navigation button. Every projected message, nested reply/system/context-menu reference, and attachment owner is reauthorized before rendering and atomic PNG installation, including text previews whose source bytes exceeded the retention budget. Retained asset bytes are also validated. Deletion, attachment replacement/removal, or revoked access invalidates the capture even with `allow_incomplete=True`.

  Animation captures exclude separate APNG default images, honor GIF repeat versus APNG/WebP total-play semantics, preserve fractional APNG timing, and read decoded WebP durations before enforcing the ten-minute per-cycle ceiling. Finite playback holds its final frame. Lottie capture times are relative to the composition in-point.

  The 3.0 release excludes local planning/review documents, review screenshots, and the contributor-only calibration prompt from published documentation and distributions. Existing changelog fragments now use recognized Towncrier categories, and migration notes consistently describe breaking protocol 3 without compatibility shims. Package metadata and the lockfile are versioned 3.0.0; the maintainer explicitly waived outstanding external preview-evidence publication gates while retaining the known calibration and accessibility limitations.

### Documentation

- Preview's 3.0 migration uses breaking protocol-3 snapshots (`messageIndex` summaries, full `messages` keyed by ID, `timeline` ordering), explicit message action targets, channel layout and virtual presentation time. Opening Preview now requires the complete optional runtime; modeled system events can add history messages; modal surface captures no longer expand scrollable content. The guide documents media ceilings, offline assets, structured capture diagnostics and the private-reference workflow.

  The fixture ledger tracks feature and comparison states separately. Licensed Noto fonts replace unspecified system-font rendering for supported scripts, while Discord's proprietary font, external purchase/provider services and visible keyboard focus remain deliberate differences. No Discord pixel parity or human screen-reader certification is claimed without authorized provenance-checked references, measurements, interaction traces and manual accessibility review. ([#18](https://github.com/SilentHacks/simcord/issues/18))

### Miscellaneous

- Preview browser verification now covers six message widths at both 700/900 px heights, long mixed-direction content and zoom, and delayed media during viewer revocation across two pages. Narrow diagnostics no longer overflow the viewport. Distribution checks require packaged runtime assets, licenses, schemas and fixture tools; the installed wheel runs outside the checkout with a sparse system-font set.

  These checks establish local functional behavior only. Visual calibration still requires authorized private reference captures with measured regions and reviewed comparisons, and accessibility certification still requires human screen-reader smoke for modal, select, reaction and poll flows. Neither prerequisite is represented by an automated pass. ([#17](https://github.com/SilentHacks/simcord/issues/17))
- Register D01–D12 and U01–U09 as 21 reusable dogfood scenarios with separate implementation, reference, and human-review evidence states. The local gallery supports message, channel, and DM launches plus a capability-free catalog check. Missing authorized Discord traces and measured references remain blocked, not passing parity claims. ([#21](https://github.com/SilentHacks/simcord/issues/21))


## 2.3.0 (2026-10-05)

### Features

- Add the temporary `future_behavior=False` migration bridge in SimCord 2.3. Opt in with `simcord.run(bot, future_behavior=True)` or the pytest marker to acknowledge only the current error prefix and detach nested mutable result observations. Legacy live error lists, lifetime acknowledgement and payload aliasing remain the defaults, with targeted deprecation warnings. SimCord 3.0 removes the flag and makes the opt-in semantics the defaults. Startup/restart READY and restart guild-replay settlement retain their independent five-second budgets.

### Bug fixes

- Describe all seven existing protocol-2 preview actions in the packaged schema, including required targets/controls and envelope fields. Preserve focus defaults, unknown metadata, multipart modal uploads, and runtime authorization/replay checks. Reuse the existing builder operation guard for actors without changing ownership or permissions.
- Share message validation across HTTP, actors and backend creation/editing: enforce the 10-embed count, combined 6000-character limit and individual embed text/field limits, excluding surrounding whitespace without changing stored text. Reject empty new user/bot messages while retaining attachment-, embed-, component- and poll-only sends, nullable/partial edits and empty interaction deferrals. Previously accepted invalid messages now fail with code 50035, and invalid interaction responses do not consume acknowledgement.
  Interaction update callbacks without a source message now fail before acknowledgement instead of silently succeeding.

  Prepare forum starter fields, components and every upload read before creating thread/message/CDN state, then publish the existing ordered events only after thread, starter and parent state are complete. Validation or upload-read failures no longer leave orphan posts or gateway events. Preparation consumes upload streams; an earlier successfully read stream must be rewound or replaced if a later read fails. Subscriber exceptions after publication begins are outside this atomicity boundary.
  Starter reference identifiers are also validated before publication, preventing malformed references from corrupting the forum's previous last-post pointer.
- Recognize shielded Discord waits on Python 3.14.8 without treating the caller captured by asyncio's cancellation cleanup as an additional dependency.


## 2.2.1 (2026-09-24)

### Bug fixes

- Fixed View/Modal expiry recognition for views that never reach the store's dispatch tables — a view whose dispatchable items are all `DynamicItem`s (e.g. a `LayoutView` built only from patterned custom IDs) registered a live expiry task that settlement never recognized, so its `timeout=` blocked actor operations and fired on the wall clock. Expiry tasks are now identified by the coroutine they run (`BaseView.__timeout_task_impl`), which covers every registered view regardless of how the store indexes it.


## 2.2.0 (2026-09-23)

### Features

- Add an optional local component preview with real callback interactions, authorized viewer contexts, offline media assets, and deterministic Playwright screenshot reports. The base package remains lazy and networkless; install `simcord[preview]` for the bridge or `simcord[screenshot]` plus Chromium for capture.
- Breaking in SimCord 2.2: remove `Env.http_log`; use `Env.http_requests` and its `HttpLogEntry` records instead.
- Extend the local component preview: `env.preview(port=...)` pins the loopback port for stable capability URLs and pre-created SSH forwards, `await preview.snapshot()` returns the detached JSON projection as the structured/agent read surface, `screenshot(path=None)` captures in memory with PNG bytes on `PreviewCapture.png`, `window.simcordPreview` exposes `viewerId`/`targetId`, localhost origins are accepted, and internal bridge methods are now private by default.
- Hardened the local preview with deterministic presentation diagnostics, generation-scoped media readiness, modal focus isolation, safe page release, and strict action-envelope validation.
- Preview snapshots now publish protocol 2: `messageIndex` is picker-only summary data, `messages` maps authorized IDs to full projections, and `targetId` replaces `selected`. Component and modal controls use scoped stable control keys, mutating browser actions carry an explicit target and published revision, and `presentation_time` is deterministic and timezone-aware. Snapshot consumers must migrate; protocol 1 keys are not supported.
- Settlement now recognizes intentional timer-bounded waits — store-registered View/Modal expiry timers, `wait_for` timeouts on listener waits, `discord.ext.tasks` loop intervals, and wake-up timers scheduled inside `env.external_wait` — and makes them virtual-only: they fire only via `env.advance_time()` or their awaited input, never the wall clock, so they no longer burn real settle time or expire mid-operation. Migration: tests that relied on a View expiring on the wall clock without `advance_time` must now call `await env.advance_time(<timeout>)`.

### Documentation

- Improve the preview demo onboarding: `examples/preview_example.py` gains a `--keep-open` flag
  that keeps the session live for clicking (it calls `preview.wait_closed()`), the URL and
  human-facing notes move to stderr so stdout carries only the JSON capture report, the
  quickstart's next-steps list links to the preview guide, and CONTRIBUTING documents which
  optional extras unlock the preview tests, example, and type-checking.

### Miscellaneous

- Removed redundant code in the preview snapshot projection.
- The local component preview renders the Discord dark theme only: the `theme=` option and the browser theme toggle were removed. `profile.theme` still reports `"dark"` in snapshots and capture reports.


## 2.1.0 (2026-09-19)

### Features

- Add `Env.http_requests` records with query parameters and audit reasons while preserving the deprecated live `Env.http_log` tuple list for 2.x compatibility.


## 2.0.2 (2026-09-18)

### Bug fixes

- Fixed ``create_role`` leaving stale ``Role.position`` values in the bot's cache: inserting a role bumps every existing role's position, and the backend now announces each shift with ``GUILD_ROLE_UPDATE`` after ``GUILD_ROLE_CREATE``, as real Discord does. ``Member.top_role``, ``Role`` comparisons, and hierarchy checks now see the true ordering after role creation.
- Fixed ``role.colour`` always reading ``0`` in the bot's cache: role payloads now carry the ``colors`` object (``primary_color``/``secondary_color``/``tertiary_color``) that discord.py reads, alongside the deprecated flat ``color`` field.
- Fixed guild role listings to match real Discord's ordering: ``GET``/``PATCH /guilds/{id}/roles`` responses and the ``roles`` array inside guild payloads (``GUILD_CREATE``/``GUILD_UPDATE`` events and guild REST responses) are now sorted by role id ascending instead of insertion order (observable when a guild is created with an explicit id, which can make ``@everyone``'s snowflake the largest).


## 2.0.1 (2026-09-10)

### Bug fixes

- Fixed a 2.0.0 crash where ``Env.start()`` raised ``ValueError: ... was created in a different Context`` whenever ``setup_hook`` suspended on a timer or socket — for example opening a database pool with ``asyncpg.create_pool``, the documented discord.py startup pattern. Task resumption callbacks are now scheduled in the task's own ``Context`` instead of a copy, so ``ContextVar`` tokens created before a suspension remain valid after it. ([#24](https://github.com/SilentHacks/simcord/issues/24))


## 2.0.0 (2026-09-08)

### Features

- Settlement is now deterministic in 2.0: handlers now join all runnable bot-owned work,
  including executor/thread-backed work (`run_in_executor`, `asyncio.to_thread`, aiosqlite),
  instead of returning while a reaction is still in flight. This is a breaking change for
  1.x tests that relied on implicit coroutine-name parking or reconstructed ownership.
  Intentional external waits must use `await env.external_wait(awaitable, reason="...")`;
  unknown waits time out with diagnostics, while ownership survives timeout or cancellation
  so a later operation can recover the work without replaying the action. Public operations
  reject overlap before mutating state, and caller tasks survive teardown.
- Python 3.11+ is required; CI exercises Python 3.11, 3.12, 3.13, and 3.14.
- Components V2 parity now covers `discord.ui.LayoutView` wire-tree nesting, stable component
  IDs, custom ID and component limits, V2 message invariants, deterministic uploaded media
  metadata, and incoming-webhook `with_components` and message-edit handling. Remote media URLs
  remain offline metadata only; `attachment://` references resolve to uploaded files.

## 1.2.2 (2026-07-23)

### Documentation

- Fix social preview metadata to use the deployed Read the Docs asset URL.
- Replace the static README illustration with an animated terminal recording generated from the real example test suite.


## 1.2.1 (2026-07-23)

### Documentation

- Improve technical search and AI-answer discoverability with structured metadata, social previews, crawler and agent indexes, intent-focused discord.py testing guides, and a working example demo. Remove the obsolete dpytest migration guide.


## 1.2.0 (2026-07-23)

### Features

- Support discord.py `AutoShardedClient` and `AutoShardedBot` with per-shard readiness, Discord-compatible event routing, partial shard workers, chunking, shard controls, and targeted test guild creation via `Env.create_guild(shard_id=...)`.


## 1.1.0 (2026-06-26)

### Features

- Simulate bot, system and webhook message sources. `env.create_user` gained `bot`, `system`, `global_name`, `discriminator` and `public_flags` keywords, so a simulated account posts with `message.author.bot` set the way an application does. `GuildHandle.create_webhook(channel)` returns a new `WebhookHandle` whose `send()` posts a message with `message.webhook_id` set (the distinct webhook source). `env.create_guild` also gained `owner`, `description`, `verification_level`, `notifications`, `content_filter`, `preferred_locale` and `afk_timeout` keywords for seeding guild settings up front. ([#18](https://github.com/SilentHacks/simcord/issues/18))


## 1.0.1 (2026-06-18)

### Documentation

- Expanded the bundled `examples/` into a realistic mixed-feature bot (prefix command, cooldown, permission-gated slash, modal, button confirm flow and a persistent select menu) with a test per feature, and added context-menu, deferred-followup and embed-assertion recipes to the cookbook.


## 1.0.0 (2026-06-17)

### Features

- Added a performance benchmark suite and a CI guard for the offline-speed value proposition. A generous absolute budget catches catastrophic regressions (a real network call, an accidental quadratic) and a same-run scaling ratio proves message-send latency stays constant in channel size, without the flakiness of baseline percentage gating. See the new [Performance](https://simcord.readthedocs.io/en/latest/performance/) page.
- Closed the honesty layer's remaining silent-drop blind spots and added property-based fuzzing to prove it stays closed. Message create, webhook execute, interaction responses and bulk message delete now route their bodies through `ctx.fields` like every edit, so an unmodelled key (e.g. `sticker_ids`) fails loudly with `UnsupportedField` instead of vanishing. As part of this, `Webhook.send(username=...)` is now modelled (the message posts under that per-message display name) rather than silently ignored; `avatar_url` is accepted (simcord models no avatars); and creating a forum thread via webhook (`thread_name`/`applied_tags`) is rejected with a reason, since it is unmodelled offline. A Hypothesis sweep proves that across every route whose body flows through `ctx.fields`/`list_fields`, an unrecognised request field always raises and a recognised one never does, and a drift guard fails loudly if a new write route is neither honesty-vetted nor explicitly exempted with a reason.


## 0.11.0 (2026-06-16)

### Features

- Added the final common-bot route sweep as the surface settles heading into 1.0: `Guild.delete` (owner-only; the discord.py wrapper is deprecated but the route is kept for parity), `Member.fetch_voice` (read a member's voice state), `TextChannel.follow` (follow an announcement channel into a destination webhook), and `Guild.vanity_invite` (with `guild.set_vanity_url(code)` to populate it in the world builder). Routes whose result would have to be a constant empty value — integrations, welcome screen, widget, onboarding — are deliberately left as loud `RouteNotImplemented` gaps rather than faked; the parity matrix documents this as the frozen gap surface heading into 1.0.

### Bug fixes

- Closed the last silent-fake gaps in the request layer: the bulk-ban, prune, channel-permission-overwrite, and voice-state handlers read the raw body directly and so silently dropped unrecognised fields. They now route through the same `RequestContext.fields` honesty check as every other handler, raising `UnsupportedField` on an unmodelled key. Role-filtered prune (`include_roles`) is now rejected loudly rather than pruning a different cohort than asked, and `compute_prune_count=false` correctly omits the count.

### Miscellaneous

- Marked SimCord's public API as stable ahead of 1.0: the package now declares `Development Status :: 5 - Production/Stable`, the README and docs landing page describe the semantic-versioning commitment that takes effect from the upcoming 1.0 (see Stability & versioning, which now also documents the supported discord.py range and the deprecation policy), and the test-coverage ratchet is raised to 95%.


## 0.10.0 (2026-06-15)

### Features

- Create handlers now reject unrecognised request fields with `UnsupportedField` instead of silently dropping them, extending field-level honest parity from edits to creates (channels, roles, threads, webhooks, invites, emojis, stickers, scheduled events, stage instances and auto-moderation rules). The same honesty now also covers the JSON-array bodies of the bulk reorder endpoints, so an unknown per-item key fails loudly there too. Channel creation honours an explicit `position` rather than always appending.
- Implemented several common-bot REST routes: `Guild.fetch_role`, role and channel reordering (`Guild.edit_role_positions`, `Channel.move`), editing the bot's own nickname (`guild.me.edit`), `Guild.leave`, `Client.fetch_guilds`, and bot username edits (`ClientUser.edit`). Role reordering enforces hierarchy — moving a role to or above the bot's own top role raises `Forbidden`, as on real Discord.

### Bug fixes

- Fixed sticker creation via the REST route: multipart scalar form fields (`name`/`description`/`tags`) are now reconstructed into the request body. Also fixed `create_role` to honour discord.py 2.7's gradient `colors` payload (previously the colour was silently dropped on create).

### Documentation

- Added a "Stability & versioning" reference page documenting which parts of the API are public and semver-covered versus deliberately internal.

### Miscellaneous

- The parity matrix now separates deliberately out-of-scope routes (actions a bot account cannot perform, e.g. creating group DMs) from not-yet-implemented gaps, with the new section generated and drift-guarded like the others.


## 0.9.0 (2026-06-15)

### Features

- Make parity honesty machine-checked. Edit handlers now reject unrecognised request fields loudly with the new public `simcord.UnsupportedField` instead of silently dropping them (and wire through the previously-dropped voice `bitrate`/`user_limit`/`rtc_region`, channel `parent_id`, and guild rules/public-updates channel pointers); serializer payloads are conformance-tested against discord.py's real model constructors; and the parity matrix's "not yet implemented" list is now derived from `discord.http.HTTPClient` and enforced in sync, so a discord.py upgrade that adds a route fails the build until triaged. **Behaviour change:** an edit that sends a field SimCord does not model now raises loudly rather than appearing to succeed, so a test that previously passed while exercising an unmodelled field (e.g. `Guild.edit(icon=...)`, forum channel settings, member flags) will now fail with `UnsupportedField` — surfacing a real parity gap. Catch `simcord.UnsupportedField` (or open a parity-gap issue) if your bot relies on one.


## 0.8.1 (2026-06-14)

### Miscellaneous

- Split the monolithic `Backend` class into a shared `BackendBase` kernel plus coupling-aligned subsystem mixins under `simcord.backend.ops`. Pure structural refactor — the `Backend` public surface and all behaviour are unchanged.


## 0.8.0 (2026-06-14)

### Features

- Support application-owned emojis (`Client.create_application_emoji`, `fetch_application_emojis`, `fetch_application_emoji`, edit/delete) and stage instances (`StageChannel.create_instance`/`fetch_instance`, `StageInstance.edit`/`delete`) with `STAGE_INSTANCE_*` gateway events.
- Add the high-frequency moderation and announcement calls: `Guild.bulk_ban`, `Guild.prune_members`/`Guild.estimate_pruned_members` (roleless members modelled as inactive), and `Message.publish` for announcement (news) channels, with a new `guild.create_news_channel(...)` builder.
- Complete the thread surface: `Thread.join`/`leave`, `add_user`/`remove_user`, `fetch_members`/`fetch_member`, `Guild.active_threads`, `TextChannel.archived_threads`, and `Thread.edit(archived=..., locked=..., auto_archive_duration=..., invitable=...)` — which previously returned `200` but silently dropped the change.

### Bug fixes

- Harden the new parity surface: a member who is kicked/banned/pruned now also leaves every thread (so `member_count` and thread-member listings stay correct), `bulk_ban` returns its `banned`/`failed` split instead of a spurious `Forbidden` when nobody could be banned (and rejects an empty `user_ids`), `estimate_pruned_members` enforces `kick_members`, deleting a stage channel closes its live stage instance, opening a second stage instance on a channel is rejected, re-publishing an already-crossposted message raises (`40033`), the thread-member endpoints fail with `50024` on non-thread channels, and an application-emoji edit that omits `name` no longer errors.

### Miscellaneous

- Drop the "multiple bots in one Env" non-feature from the docs (it is not a planned direction), and ratchet the coverage floor to 84%.


## 0.7.0 (2026-06-13)

### Features

- Added `Guild.edit()` (`PATCH /guilds/{id}`) — name, description, verification level, default notifications, explicit-content filter, AFK channel/timeout, system channel and preferred locale — and runtime guild creation `Client.create_guild()` (`POST /guilds`); guild edits record a `GUILD_UPDATE` audit entry.
- Added application command permission fetching: `AppCommand.fetch_permissions(guild)` reads per-guild overrides seeded by `GuildHandle.set_command_permissions(...)`, and returns `NotFound` when a command is unchanged from the guild default.
- Added reaction clearing: `Message.clear_reactions()` (`DELETE /channels/{id}/messages/{id}/reactions`, emits `MESSAGE_REACTION_REMOVE_ALL`) and `Message.clear_reaction(emoji)` (`DELETE .../reactions/{emoji}`, emits `MESSAGE_REACTION_REMOVE_EMOJI`).
- Added runtime channel management: bots can now `Guild.create_text_channel()` / `create_voice_channel()` / etc. (`POST /guilds/{id}/channels`) and `Guild.fetch_channels()` (`GET /guilds/{id}/channels`), reusing the same backend path as test-setup builders and recording a `CHANNEL_CREATE` audit entry.
- Added stage voice-state editing (`PATCH /guilds/{id}/voice-states/@me` and `/{user_id}`): `Member.request_to_speak()` and `Member.edit(suppress=...)` now work, emitting `VOICE_STATE_UPDATE`.
- Added the list-guild-members endpoint (`GET /guilds/{id}/members`) so `Guild.fetch_members()` pages through the full member list.
- Auto-moderation now evaluates mention-spam rules (`trigger_type` 5): a message whose user/role mention count exceeds `mention_total_limit` fires `AUTO_MODERATION_ACTION_EXECUTION` and is blocked, alongside the existing keyword triggers.
- Completed webhook management: fetch/edit/delete a webhook by id or token (`GET`/`PATCH`/`DELETE /webhooks/{id}` and the `/{token}` variants) and list a guild's webhooks (`GET /guilds/{id}/webhooks`), emitting `WEBHOOKS_UPDATE`.
- Forum channels are now usable end to end: `ForumChannel.create_thread(name=..., content=...)` creates a post (a public thread with its starter message) and `applied_tags`, and forum tags can be configured via `ForumChannel.edit(available_tags=...)`.
- Implemented bulk message deletion (`TextChannel.delete_messages` / `purge`): `POST /channels/{id}/messages/bulk-delete` removes 2–100 messages at once, emits a single `MESSAGE_DELETE_BULK`, and records a `MESSAGE_BULK_DELETE` audit-log entry.
- Scheduled events now auto-transition on the virtual clock: `advance_time()` moves an event from scheduled to active at its start time and to completed at its end time (emitting `GUILD_SCHEDULED_EVENT_UPDATE`), in addition to the existing manual status edits.


## 0.6.0 (2026-06-13)

### Features

- Audit logs are now recorded for the privileged actions the backend performs — bans, kicks, member nick/timeout/role updates, role and channel edits/deletes, member voice moves, and scheduled-event CRUD. Read them through `guild.audit_logs()` (with `user`/`action`/`before`/`after` filtering), the `on_audit_log_entry_create` event, or `env.guild.audit_log()`. Reasons passed via discord.py's `reason=` are captured (and now also stored on the ban record itself). ([#15](https://github.com/SilentHacks/simcord/issues/15))
- Polls are supported end to end: a bot sends `discord.Poll`, users cast and retract votes with `MemberActor.vote` / `remove_vote` (firing `MESSAGE_POLL_VOTE_ADD`/`REMOVE`), poll answer voters are fetchable, and polls finalize either via `Message.end_poll()` or when `env.advance_time` passes their deadline. ([#16](https://github.com/SilentHacks/simcord/issues/16))
- Guild scheduled events are supported: create/list/fetch/edit/delete plus subscriber listing, with `GUILD_SCHEDULED_EVENT_*` events. `MemberActor.subscribe_event` / `unsubscribe_event` mark interest, and `GuildHandle.create_scheduled_event` sets one up directly. Stage/voice/external entity types are validated. ([#17](https://github.com/SilentHacks/simcord/issues/17))
- Voice state is modeled (state only — never audio). Users join/leave/move with `MemberActor.join_voice`, `leave_voice` and `set_voice`; server mute/deaf and channel moves over `Member.edit`/`move_to` are reflected and audit-logged; all fire `VOICE_STATE_UPDATE` so `member.voice` and `on_voice_state_update` work. ([#18](https://github.com/SilentHacks/simcord/issues/18))
- Invites, custom emojis and stickers are supported: create/list/fetch/delete invites (`INVITE_CREATE`/`INVITE_DELETE`) and guild expression CRUD (`GUILD_EMOJIS_UPDATE`/`GUILD_STICKERS_UPDATE`), with builder helpers `GuildHandle.create_emoji` / `create_sticker` for setup. ([#19](https://github.com/SilentHacks/simcord/issues/19))
- Auto-moderation rules can be created, edited and deleted, and keyword rules are evaluated on message send: a matching `block_message` action drops the message and fires `AUTO_MODERATION_ACTION_EXECUTION`, honoring exempt roles and channels. ([#20](https://github.com/SilentHacks/simcord/issues/20))
- New channel kinds can be created from builders: voice, stage, category and forum channels (`GuildHandle.create_voice_channel`, `create_stage_channel`, `create_category`, `create_forum_channel`), and `create_text_channel` accepts a `category=`. ([#21](https://github.com/SilentHacks/simcord/issues/21))


## 0.5.0 (2026-06-13)

### Features

- Entity select menus are now fully supported. `MemberActor.select` accepts the handles a user could pick (`UserHandle`/`MemberActor`, `RoleHandle`, `ChannelHandle`) for user, role, channel and mentionable selects, building the resolved data so the bot's callback receives real `discord.Member`/`Role`/channel objects. Wrong handle kinds and out-of-range value counts fail with a `SetupError`. ([#12](https://github.com/SilentHacks/simcord/issues/12))
- Added `Env.restart_bot()` to simulate a bot restart while the virtual world persists. It detaches the current bot, attaches a freshly built one, and replays the existing guilds so the new client's cache repopulates — letting tests prove that persistent views (`bot.add_view` in `setup_hook`) re-attach to messages they never saw created. ([#13](https://github.com/SilentHacks/simcord/issues/13))

### Bug fixes

- Passing the wrong handle kind to a typed slash-command option (e.g. a `RoleHandle` to a `USER` option) now fails with a clear `SetupError` at the call site, instead of resolving into the wrong bucket and failing deep inside discord.py. ([#14](https://github.com/SilentHacks/simcord/issues/14))


## 0.4.0 (2026-06-13)

### Features

- Added assertion helpers — `assert_sent`, `assert_responded`, `assert_message`, `assert_error` and `assert_no_errors` — whose failure messages print what the bot actually did (the channel's recent history, the interaction result, the captured errors).
- `Env.create_guild` now accepts an optional `id=` so a guild can be pinned to a known id — e.g. to match a bot that syncs its commands to a hardcoded guild id, keeping `strict_sync` on.


## 0.3.0 (2026-06-13)

### Features

- Added a `@pytest.mark.simcord(...)` marker whose keyword arguments are forwarded to `simcord.run()` (e.g. `strict_sync=False`, `check_errors=False`), so the bundled `simcord_env` fixture can be configured per-test without writing a custom fixture.

### Bug fixes

- Fixed `member.context_menu(...)` failing to resolve context-menu commands whose names contain spaces (e.g. `"Report Member"`). The name is no longer split into a subcommand path — only slash commands nest.

### Documentation

- Documented the `@pytest.mark.simcord(...)` marker in the fixtures guide as the way to override `simcord.run` options per test.

### Miscellaneous

- Replaced remaining bare wire-protocol integer literals (channel types, message types, permission-overwrite target types, application-command types, modal component types) with `IntEnum` members, so the backend reads as the protocol does instead of scattering magic numbers.
- Typed the backend's permission-overwrite `type` field as the `OverwriteType` enum (and coerce it at the HTTP boundary), so overwrites carry a uniform enum value everywhere instead of a mix of enums and bare ints.


## 0.2.0 (2026-06-12)

### Features

- Gateway events outside the bot's declared intents are dropped, matching real Discord. Dropped events are recorded in the transcript so a mysteriously-quiet test can explain itself.
- Message content is censored without the `message_content` intent: `content`, `embeds`, `attachments`, `components` and `poll` are blanked on guild messages, with Discord's documented exemptions (DMs, bot-authored messages, messages mentioning the bot). Recorded as `CENSORED` in the transcript.
- `GUILD_CREATE` now inlines only the bot's own member. The rest arrive via authentic `GUILD_MEMBERS_CHUNK` responses, so `Guild.chunk()` and `Guild.query_members()` work as they would in production.
- `simcord.run(bot, approved_intents=...)` can simulate unapproved privileged intents raising `discord.PrivilegedIntentsRequired`, mirroring the Discord developer portal behaviour at connect time.
- New [Intents guide](https://simcord.readthedocs.io/en/latest/guides/intents/) covering event delivery, message content censoring, member chunking, and privileged intents.


## 0.1.0 (2026-06-12)

### Features

- Added `env.advance_time(seconds)`: fast-forward the virtual clock so view timeouts fire, cooldowns reset, and `asyncio.sleep` chains complete — instantly, with no real waiting. The event-loop clock and message timestamps advance together.
- Added `env.raise_errors()`, which re-raises everything the bot raised during the test (command handlers, app-command callbacks, event listeners) as an `ExceptionGroup` — a one-call way to assert the bot ran cleanly. Does nothing when no errors were captured.
- Failing tests now automatically include a transcript of everything that crossed the two seams — gateway events injected and REST calls the bot made, in order — attached by the pytest plugin. Also available programmatically as `env.transcript()`.
- Uninspected bot errors now fail the test: `simcord.run` re-raises captured errors as an `ExceptionGroup` at teardown unless the test read `env.errors` or called `env.raise_errors()`. Opt out with `simcord.run(bot, check_errors=False)`.

### Bug fixes

- A deferred component interaction (callback type 6) followed by `edit_original_response` now edits the clicked message in place, matching real Discord, instead of creating a new message. `@original` for a type-6 defer also resolves to the component's source message.
- An interaction is now marked acknowledged only after its callback is handled successfully, so a callback that 400s (e.g. an oversized embed) no longer consumes the interaction — a retried response gets through instead of a spurious `40060`.
- DMing a bot now opens the channel successfully and fails on send with `403 50007` (caught by `except discord.Forbidden`), matching Discord. Ephemeral messages no longer leak into the bot-facing channel history and pins endpoints, and webhook-authored messages now carry `webhook_id`.
- Serialized timestamps now come from the same virtual clock as snowflakes, so a message's `created_at` (derived from its id) and its `timestamp` agree instead of differing by months, and timestamps are deterministic across runs.
- Tightened server-side permission parity: the bot can no longer edit another user's message (`50005`), assign/edit roles at or above its own top role or grant permissions it lacks (`50013`), or delete the `@everyone` role. `mention_everyone` is only set when the author actually has the permission.
- Unimplemented routes now raise `RouteNotImplemented` directly rather than as a `discord.HTTPException`, so a bot's broad `except discord.HTTPException` can no longer silently swallow the "not implemented" signal. `history(around=...)` is now supported.
- `Env.settle()` now waits out `asyncio.sleep`-style pauses in handlers (cooldowns, backoff) instead of returning early, and only abandons tasks genuinely parked on a future. Assertions after an actor verb no longer race against a handler that paused before replying.

### Miscellaneous

- CI hardening: pinned the PyPI publish action to a commit SHA, added a test gate before release publishing, and set default `contents: read` permissions on the CI workflows.
- Centralised the Discord wire-protocol magic numbers (interaction, callback, option and component types) into `IntEnum`s in `simcord.enums`, replacing scattered bare integer constants in the actors, payload builders and interaction route.
- Dropped Python 3.10 support; the minimum is now Python 3.11.
- Every state mutation now lives on `Backend` paired with its own gateway emit (channel/overwrite edits, member field/role edits, role edits), and route handlers parse, permission-check via the new `ctx.require_channel_permissions`/`ctx.require_guild_permissions` helpers, then call a single backend method. This removes the copy-pasted permission preamble and the "mutate then remember to announce" pattern, so a write can't be announced inconsistently or forgotten as route coverage grows.
- Setup and not-implemented errors now attach supporting detail (available options, the parity-matrix pointer) as exception notes, keeping the primary message tight while still surfacing the context in tracebacks.
- The interaction response lifecycle is now a typed `Interaction` dataclass with a `ResponseKind` enum, replacing the untyped dict that was mutated across the route, actor, and result layers. `InteractionResult` no longer exposes the raw `.record` dict; use its typed properties (`acknowledged`, `deferred`, `ephemeral`, `modal`, `response`, `followups`) instead.
- The parity matrix's route inventory is now generated from the route table (`python -m simcord.parity`) and guarded by a sync test, so it is exact by construction. Also: `Backend` is no longer in `__all__` (still importable, documented as internal/unstable), and CI now enforces a coverage floor.
