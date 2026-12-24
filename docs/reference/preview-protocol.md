---
title: "Preview protocol reference"
description: "Reference for SimCord Preview protocol 3: the window.simcordPreview status object, snapshot fields, browser actions and receipts, the command catalog, resource limits and security."
---

# Preview protocol reference

This page is for tools that read Preview's data or drive its page: browser agents, capture
scripts and custom front ends. To use Preview, read [the Preview guide](../guides/preview.md).

The current protocol is version 3 and the browser status schema is version 1. The JSON
Schema ships in the package as `simcord/preview/protocol.schema.json`; it is the complete
definition, and this page summarises it. Fields may be added within a protocol version.
Check `protocolVersion == 3` and fail on anything else; there are no compatibility aliases
for older versions.

## Browser status: `window.simcordPreview`

Each page exposes a frozen, read-only object for agents and capture tools:

```javascript
{
  schemaVersion: 1, protocolVersion: 3, contextId, contextGeneration, botGeneration,
  viewerId, targetId, activeControlKey, visibleMessageIds, projectedMessageIds,
  publishedRevision, publication, navigation, presentation, renderGeneration,
  renderState, selectDrafts, selectStates, lastAction, pendingAction, pendingQuery,
  ready, awaitingRevision, queryResultRevision, geometry, complete, diagnostics,
  activity, transport, authorized, calibration, profile, commandPicker
}
```

These are separate facts, not one success flag:

| Field | Means |
| --- | --- |
| `ready` | The current render finished: data, DOM, fonts, media and two animation frames, with no action pending. It says nothing about whether a callback succeeded. |
| `complete` | Nothing in scope is missing. Active problems stay in `diagnostics` until fixed. |
| `transport` | Whether the page can still reach the server |
| `publishedRevision` | The published state the page shows |
| `contextGeneration` | Changes when the page's viewer or focus changes |
| `botGeneration` | Changes when the bot restarts |
| `renderGeneration` | Changes with every redraw, including local changes such as an open menu |

`projectedMessageIds` matches the snapshot's `timeline`; `visibleMessageIds` lists only the
messages currently on screen. `geometry` gives measured sizes of the page, the focused
message, the timeline and any modal. `selectDrafts` and `selectStates` show menu choices not
yet sent. `pendingAction` has only `kind`, `requestId`, `sequence`, `controlKey` and
`targetId`. `activeControlKey` follows real browser focus.

### `commandPicker`

```javascript
commandPicker: {
  state,          // unavailable | closed | browsing | composing | pending
  catalog: { fingerprint, state, truncated },   // state: idle | loading | ready | failed
  query, entryKeys, activeEntryKey,
  draft: { commandId, invocation, schemaFingerprint, available, focusedOption,
           submittable, missingRequired, droppedOptions, options },
  autocomplete: { option, state, choiceCount }  // state: idle | loading | answered | failed
}
```

`entryKeys` holds at most 50 rows. `draft` is `null` outside a command. Each draft option has
`name`, `type`, `required`, `present`, `valid`, `error` and `display`; files show a name and
size, never their bytes. `ready` stays false while an open picker loads its catalog.

## Snapshots

`await preview.snapshot()` returns the same data the page draws:

| Key | Holds |
| --- | --- |
| `protocolVersion`, `runtimeVersion` | Versions |
| `publishedRevision`, `publication` | The publication: revision, real UTC `publishedAt`, and reason |
| `viewerId`, `viewers`, `channelId`, `channel`, `context`, `botGeneration` | Who and where. `channel.canUseApplicationCommands` and, in DMs, `channel.recipient`. |
| `layout`, `presentation`, `profile` | Display mode, viewport, host size, theme, locale, timezone, `presentationTime` |
| `targetId` | The focused message |
| `messages` | Full messages the viewer may see, by ID: up to 50 in channel layout, otherwise the focused one |
| `timeline` | Their IDs in display order |
| `history` | Whether older or newer messages exist beyond the window |
| `messageIndex`, `navigation` | A page of at most 50 search summaries, and its query and cursors |
| `candidates` | Choices for entity select menus, by control key: `selected` and at most 50 `entries`, with cursors |
| `modal` | The open modal, if any |
| `commands` | `{state, fingerprint, count}`; the full catalog is a separate read |
| `assets`, `entities` | Media handles and the users, roles and channels referred to |
| `status`, `diagnostics`, `lastAction`, `activity` | Status, problems with `code`s, the last action's receipt, and up to 20 recent receipts |

Each summary in `messageIndex` has the ID, author, created and edited times, a short safe
excerpt, kinds of content, component labels, attachment counts and whether it's ephemeral.
Searches are case-insensitive plain text of up to 128 characters; a number looks up that
exact message ID. A message the viewer can't see looks the same as one that doesn't exist.
Cursors are tied to the page, the query and the order. An entity cursor whose anchor has
gone restarts at the first page with a `stale-cursor` diagnostic.

Entity menus don't copy `component.default_values`; read `candidates[key]["selected"]`.

Snapshots, screenshots and the Capture panel's recipe contain private data. The
**Copy/Download support report** buttons produce a separate, safe report: versions, sizes,
the revision and up to 40 diagnostic codes, with no IDs, names, text, file names, URLs,
secrets or images.

## Actions

The page sends actions to the server. Each envelope has `protocol_version: 3`,
`generation`, `bot_generation`, `published_revision`, a per-page `sequence`, a
`request_id` and a `kind`. The 19 kinds are:

`click`, `select`, `modal_submit`, `autocomplete_command`, `run_command`, `viewer`, `focus`,
`history`, `send_message`, `edit_message`, `delete_message`, `set_reaction`,
`set_poll_votes`, `set_pinned`, `refresh`, `close`, `browse_messages`, `browse_candidates`,
`configure_presentation`

- Every kind except `viewer`, `focus`, `refresh` and `close` must carry the page's current
  `published_revision`, or it's refused as `stale-revision`. Actions on a message carry its
  `target_id`.
- Sends carry `content` and optionally `reply_to_id`. Reactions carry the emoji and the
  wanted `reacted` state. Poll votes carry the full wanted `answer_ids` list (empty removes
  all votes). Deletes need `confirmed: true`.
- `browse_messages` takes `{query, filter: "all", cursor}`; `browse_candidates` takes
  `{control_key, query, cursor, modal_handle?}`. Neither runs bot code.
- `autocomplete_command` and `run_command` carry `command_id`, `path`,
  `schema_fingerprint` and `options`; autocomplete adds `focused` and `value`. Files travel
  as multipart parts named `file:<optionName>`; modal files also use multipart.

Each sequence number is accepted at most once. Repeating the latest request with the same
payload returns its recorded result; a different payload conflicts, and gaps are refused.
Malformed envelopes get `bad-envelope` or `unsupported-protocol`; out-of-date ones get
`stale-context` or `stale-generation`. A refusal before acceptance doesn't use up the
sequence number. Nothing is retried automatically.

### Receipts

A receipt has `requestId`, `sequence`, `expectedSequence`, `rejected`, `dispatch`,
`acknowledgement`, `settlement`, `presentation`, `revision`, `diagnostics`, `target`,
`command` (`{commandId, invocation}` or `null`), `uncertain`, `correlation` and `outcomes`.
Outcomes are tied to the action itself, not guessed from what changed in the channel:
response, followup, edit of the source message, sent message, modal, deferred, no output,
or unavailable.

An action is recorded as dispatched once it changes state, before the bot finishes. If it
then times out, the receipt is `uncertain`: refresh and read the receipt again, and don't
resend it. Message actions such as reactions and pins report
`acknowledgement: "not_applicable"`.

## HTTP endpoints

All requests need the page's secret header, and page requests also its context header.

| Endpoint | Returns |
| --- | --- |
| `GET /api/commands` | The command catalog for this page: `protocolVersion`, `fingerprint`, `state`, `truncated`, `application` (`id`, `name`, `avatarAssetId`) and `entries`, each a visible command with its ID, path, scope, schema fingerprint and options. Defined at `$defs.commandCatalog`. At most 1,000 commands and 2 MiB, else `truncated`. |
| `GET /api/action-result?request_id=...&sequence=...` | The latest autocomplete result again, after a lost response, without running the callback. 200 when available, 409 while pending, 404 if replaced or no longer valid, 410 for an expired page, 401 without access. |

Command diagnostics: `commands-unsynced` (call `await bot.tree.sync()`),
`command-unavailable`, `command-changed`, `command-option-invalid` (the option is named in
`subject.commandOption`) and `autocomplete-unanswered`. Option checks use the same codes as
[`OptionError`](../guides/testing-slash-commands.md#options-are-checked-first).

## Resource limits

These are Preview's own limits, not Discord's. Requests over a limit are refused, never
cut short:

| Resource | Limit |
| --- | --- |
| JSON action, including multipart JSON | 256 KiB |
| Whole multipart request | 26 MiB |
| Uploaded files per action, and command attachments per run | 10 MiB each, 25 MiB in all, at most 10 files |
| Command catalog | 1,000 commands, 2 MiB |
| Media kept per session | 128 MiB |
| Media decoded inline | 10 MiB source, 10 MiB display, 64 MiB still capture |
| Image and video size | 8,192 px per side, 16 megapixels per frame |
| Animation and video | 18,000 frames, 10 minutes |
| Media decoding | one worker process, 8 queued jobs, 30 s each, 512 MiB memory on Linux |
| Pages and captures | 16 pages, one capture at a time |
| Idle page | removed 10 minutes after its last request |
| Screenshot | 32,768 px per side, 32 megapixels, 30 s |

Animated images loop as their files say; capture frame times have a 10 ms minimum.
Media decoding runs outside the event loop in a separate process that can be stopped. The
memory ceiling applies only on Linux. These limits don't sandbox untrusted bot code.

## Security

The server listens only on `127.0.0.1`. It checks Host and Origin, allows no cross-origin
requests, and sends `no-store`, `no-referrer`, `nosniff`, frame protection and a strict
same-origin content security policy. It serves only its own packaged files. There is no
endpoint to run Python, shell commands or write files, and no proxy for outside URLs.

The secret in `preview.url` is shared by everyone holding the URL, who can then switch
between the session's viewers. Use separate sessions for people who shouldn't see each
other's data.

## Vendored assets

Code highlighting uses Highlight.js 11.11.1 with a fixed list of languages and no
auto-detection; its licence and hashes are in `static/vendor/highlight/`. Text uses the Noto
font family and Noto Color Emoji under the SIL Open Font License 1.1; versions, sources and
hashes are in `static/fonts/manifest.json`, with the licence files beside them. Lottie
stickers use a bundled MIT-licensed runtime without expressions.
