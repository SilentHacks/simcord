# Behaviour evidence

SimCord's permission and validation behaviour for bot requests is checked against
recordings of real Discord. This page says what was recorded, how CI uses it and how to
record more. Users read the [coverage page](../docs/parity-matrix.md).

## The ledger

[`tests/fixtures/behavior/ledger.json`](../tests/fixtures/behavior/ledger.json) holds 184
scenarios recorded with two bots in an isolated Community server: a main run and a small
supplement with populated pins and checks against Discord's member-permission endpoint.
Overlapping rows agree. Each row keeps its scenario, the request, the status, Discord's
error code and error tree, and the effects on messages and channels. Real IDs, timestamps,
tokens and raw receipts stay out of the published rows; capture details are in the
ledger's provenance.

CI replays every row, each recording run on its own. New mismatches, changed requests,
changed mismatch signatures and known gaps that now pass all fail the build. The replay
compares behaviour, not every wire field: missing optional arrays equal empty ones,
overwrite order doesn't matter, and volatile fields such as revisions and poll tallies
aren't compared. Bot recordings say nothing about how simulated human members behave.

The deliberate differences are listed in
[`known_gaps.json`](../tests/fixtures/behavior/known_gaps.json):

- `file.text`: Discord detects `text/plain; charset=utf-8`; SimCord infers `text/plain`
  from the file name. Bytes, name, size and permissions agree.
- `hidden.guild-list`: Discord didn't yet filter hidden channels from the REST list when
  this was recorded. SimCord applies the documented filtering.
- `command.store`: Discord accepted the request; SimCord refuses it on purpose, before
  storing anything.

## The table

Generated from the ledger. Update it with
`python -m scripts.behavior_reference table --ledger tests/fixtures/behavior/ledger.json`;
`tests/conformance/test_behavior_ledger.py` checks it matches.

<!-- behavior:begin (generated — do not edit by hand) -->

| Scenario | Evidence | Status/code | Single-cause control |
| --- | --- | --- | --- |
| `send.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `send.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `send.text` |
| `send.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `send.text` |
| `send.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `send.no-connect` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `embed.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `embed.no-embed` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `embed.text` |
| `embed.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `embed.text` |
| `embed.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `embed.text` |
| `file.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `file.no-attach` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `file.text` |
| `file.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `file.text` |
| `file.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `file.text` |
| `poll.text` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 200/0 | `—` |
| `poll.no-polls` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 403/50013 | `poll.text` |
| `poll.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `poll.text` |
| `reply.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `reply.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/160002 | `reply.text` |
| `reply.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `reply.text` |
| `reply.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `reply.text` |
| `history.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `history.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `history.text` |
| `history.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `history.text` |
| `fetch.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `fetch.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `fetch.text` |
| `fetch.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `fetch.text` |
| `pins.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `pins.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `pins.text` |
| `pins.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `pins.text` |
| `pin.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `pin.no-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `pin.text` |
| `pin.no-manage` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `pin.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `pin.text` |
| `pin.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `pin.text` |
| `unpin.text` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `unpin.no-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `unpin.text` |
| `crosspost.own` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `crosspost.other` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `crosspost.own-no-manage` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `crosspost.other-no-manage` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `crosspost.other` |
| `crosspost.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `crosspost.own` |
| `crosspost.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `crosspost.own` |
| `reaction.new` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `reaction.no-add` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `reaction.new` |
| `reaction.existing-no-add` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `reaction.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `reaction.new` |
| `reaction.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `reaction.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `reaction.new` |
| `reaction.remove-own` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `reaction.remove-own-no-add` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.no-parent-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.no-thread-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.send` |
| `thread.no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.send` |
| `thread.archived-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.locked-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.archived-send` |
| `thread.locked-manager-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.archived-react` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `thread.active-react` |
| `thread.active-react` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.locked-react` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `thread.active-locked-react` |
| `thread.archived-edit` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `thread.active-edit` |
| `thread.active-edit` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.archived-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `—` |
| `thread.locked-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `—` |
| `thread.unarchive` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.locked-unarchive` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/160005 | `thread.unarchive` |
| `thread.manager-unarchive` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.owner-rename` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.other-rename` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.manager-rename` |
| `thread.manager-rename` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.owner-lock` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `thread.manager-lock` |
| `thread.manager-lock` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.leave` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.leave-no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.join` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.join-no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.join` |
| `news-thread.send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `news-thread.no-parent-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `news-thread.no-thread-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `news-thread.send` |
| `news-thread.archived-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `news-thread.locked-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `news-thread.archived-send` |
| `news-thread.leave-no-view` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `voice.send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `voice.no-connect-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `voice.send` |
| `voice.no-view-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `voice.send` |
| `voice.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `voice.send` |
| `voice.pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50019 | `—` |
| `voice.no-connect-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `voice.pin` |
| `voice.no-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50019 | `voice.pin` |
| `voice.history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `voice.no-connect-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `voice.history` |
| `stage.send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `stage.no-connect-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `stage.send` |
| `stage.no-view-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `stage.send` |
| `stage.pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50019 | `—` |
| `stage.no-connect-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `stage.pin` |
| `stage.no-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50019 | `stage.pin` |
| `nickname.valid` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 200/0 | `—` |
| `nickname.max` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 200/0 | `—` |
| `nickname.over` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 400/50035 | `nickname.max` |
| `nickname.clear` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 200/0 | `—` |
| `thread.name-max` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `thread.name-over` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/50035 | `thread.name-max` |
| `thread.name-empty` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `thread.name-max` |
| `topic.max` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `topic.over` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/50035 | `topic.max` |
| `topic.clear` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `forum.topic-max` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `forum.topic-over` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/50035 | `forum.topic-max` |
| `slowmode.zero` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `slowmode.max` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `slowmode.over` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/50035 | `slowmode.max` |
| `slowmode.negative` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/50035 | `slowmode.zero` |
| `poll.duration-max` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 200/0 | `—` |
| `poll.duration-over` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 400/50035 | `poll.duration-max` |
| `poll.duration-zero` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 400/50035 | `poll.text` |
| `poll.one-answer` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 200/0 | `poll.text` |
| `timeout.short` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 200/0 | `—` |
| `timeout.over` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 400/50035 | `timeout.short` |
| `timeout.past` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 200/0 | `—` |
| `timeout.admin` | Live; [docs](https://docs.discord.com/developers/resources/guild#modify-guild-member) | 403/50013 | `timeout.short` |
| `target.category` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/50008 | `send.text` |
| `target.forum` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/50008 | `send.text` |
| `message.empty` | Live; [docs](https://docs.discord.com/developers/resources/message) | 400/50006 | `send.text` |
| `message.empty-content` | Live; [docs](https://docs.discord.com/developers/resources/message) | 400/50006 | `send.text` |
| `message.sticker-unknown` | Live; [docs](https://docs.discord.com/developers/resources/message) | 400/50081 | `send.text` |
| `message.content-max` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `message.content-over` | Live; [docs](https://docs.discord.com/developers/resources/message) | 400/50035 | `message.content-max` |
| `mentions.none` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `mentions.user` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `mentions.role-blocked` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `mentions.role-allowed` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `mentions.invalid-overlap` | Live; [docs](https://docs.discord.com/developers/resources/message) | 400/50035 | `mentions.user` |
| `tts.allowed` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `tts.no-permission` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `tts.allowed` |
| `flags.ephemeral-normal` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `flags.suppress-embeds` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `flags.silent` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `forum.post` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 201/0 | `—` |
| `forum.require-tag-missing` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 400/40067 | `forum.post` |
| `forum.require-tag-present` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 201/0 | `—` |
| `forum.no-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `forum.post` |
| `forum.no-thread-create` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 201/0 | `—` |
| `command.store` | Live; [docs](https://docs.discord.com/developers/interactions/application-commands) | 201/0 | `—` |
| `command.options-25` | Live; [docs](https://docs.discord.com/developers/interactions/application-commands) | 201/0 | `—` |
| `command.options-26` | Live; [docs](https://docs.discord.com/developers/interactions/application-commands) | 400/50035 | `command.options-25` |
| `command.required-first` | Live; [docs](https://docs.discord.com/developers/interactions/application-commands) | 201/0 | `—` |
| `command.required-after` | Live; [docs](https://docs.discord.com/developers/interactions/application-commands) | 400/50035 | `command.required-first` |
| `hidden.fetch` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 403/50001 | `hidden.visible` |
| `hidden.visible` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `hidden.guild-list` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 200/0 | `—` |
| `hidden.gateway-create` | Live; [docs](https://docs.discord.com/developers/events/gateway-events) | 201/0 | `—` |
| `hidden.gateway-update` | Live; [docs](https://docs.discord.com/developers/events/gateway-events) | 200/0 | `—` |
| `hidden.creation-self-hide` | Live; [docs](https://docs.discord.com/developers/resources/channel) | 201/0 | `—` |
| `emoji.external-allowed` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `emoji.external-denied` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `emoji.external-allowed` |
| `poll.question-max` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 200/0 | `—` |
| `poll.question-over` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 400/50035 | `poll.question-max` |
| `poll.answer-max` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 200/0 | `—` |
| `poll.answer-over` | Live; [docs](https://docs.discord.com/developers/resources/poll) | 400/50035 | `poll.answer-max` |
| `crosspost.no-history` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `crosspost.own` |
| `thread.active-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.archived-pin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `thread.active-pin` |
| `thread.active-unpin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.archived-unpin` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `thread.active-unpin` |
| `thread.active-bulk-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.archived-bulk-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 400/50083 | `thread.active-bulk-delete` |
| `thread.owner-archive` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.other-archive` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.manager-archive` |
| `thread.manager-archive` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.rename-no-thread-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.owner-rename` |
| `thread.unarchive-no-thread-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `thread.unarchive` |
| `thread.active-locked-send` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50001 | `—` |
| `thread.active-locked-react` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 204/0 | `—` |
| `thread.owner-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `thread.owner-manager-delete` |
| `thread.owner-manager-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `thread.other-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 403/50013 | `thread.manager-delete` |
| `thread.manager-delete` | Live; [docs](https://docs.discord.com/developers/topics/permissions) | 200/0 | `—` |
| `hidden.gateway-voice` | Live; [docs](https://docs.discord.com/developers/events/gateway-events) | 201/0 | `—` |
| `hidden.gateway-forum` | Live; [docs](https://docs.discord.com/developers/events/gateway-events) | 201/0 | `—` |
| `hidden.gateway-category` | Live; [docs](https://docs.discord.com/developers/events/gateway-events) | 201/0 | `—` |
| `pins.populated` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `—` |
| `pins.populated-no-history` | Live; [docs](https://docs.discord.com/developers/resources/message) | 200/0 | `pins.populated` |
| `pins.populated-no-view` | Live; [docs](https://docs.discord.com/developers/resources/message) | 403/50001 | `pins.populated` |

<!-- behavior:end -->

## Replay offline

```bash
python -m scripts.behavior_reference replay \
  --ledger tests/fixtures/behavior/ledger.json \
  --known-gaps tests/fixtures/behavior/known_gaps.json
```

## Record

Recording is manual and authorized, never part of CI. Stop anything else using the
subject bot's token first. Credentials come only from the environment:
`BEHAVIOR_ADMIN_TOKEN`, `BEHAVIOR_SUBJECT_TOKEN` and `BEHAVIOR_SUBJECT_ID`. The recorder
refuses any server but the approved lab, checks the two bots and their access, paces its
requests, and changes only resources it has a receipt for. It never overwrites existing
commands, edits managed roles or acts on people.

```bash
python -m scripts.behavior_reference preflight --directory /private/preflight
python -m scripts.behavior_reference record \
  --directory /private/behavior-run --ledger /private/behavior-live.json
```

`--case` picks scenarios and adds their controls. `crosscheck` takes the same arguments
and compares explicit permission bits with Discord's member-permission endpoint.

A write with an uncertain result is never retried as if it failed. Keep the journal,
resolve it, then clean up and publish:

```bash
python -m scripts.behavior_reference cleanup --directory /private/behavior-run
python -m scripts.behavior_reference publish \
  --directory /private/behavior-run --ledger /private/recovered-live.json
```

Publishing works offline and needs proven cleanup and unchanged scenarios.
`publish --supplement FILE` merges another recording only when overlapping rows agree.
Never rewrite old observations or loosen error trees to make a replay pass; record the
changed scenario again.
