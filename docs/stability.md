---
title: "Stability & versioning"
description: "SimCord's public API, semantic versioning, and the complete 3.x to 4.0 behavior-fidelity migration."
---

# Stability & versioning

!!! warning "What changed in 2.0"
    Settlement now joins all runnable bot-owned work, including executor-backed work and
    finite callback chains. Recognized external waits may park only through
    `env.external_wait(awaitable, reason=...)`; unknown waits time out. Ownership survives
    timeout, cancellation, later operations, restart, and teardown boundaries.

## Migrating from 3.x to 4.0

This is one behavior-fidelity update, without legacy-behavior opt-outs.

- Grant `pin_messages` wherever a bot or simulated user must pin or unpin.
  `manage_messages` alone no longer authorizes those operations, matching
  Discord's [pin-permission split](https://github.com/discord/discord-api-docs/discussions/7966).
- Read hidden-channel fixture names and topics from setup `ChannelHandle` objects,
  not the bot cache. The cache receives `___hidden___` and neutral metadata;
  `Guild.fetch_channels()` omits channels the bot cannot view. Overwrite and role
  changes reveal or hide channels and their threads without restarting the bot.
  There is no obfuscation opt-out.
  Their synthetic bot-visible overwrites are not canonical evidence of other
  members' access. Use `env.explain_permissions(actor, channel)` in fixtures;
  production bots must not infer audience permissions from hidden metadata.
- Announcement threads now have type `news_thread` and inherit their parent's
  permissions like other threads. Messaging and public archived-thread listings
  support them.
- Ordinary sends now enforce embed, upload, poll and reply-history permissions.
  Bot reactions no longer require history; pin listings without history are
  empty. Voice/stage text actions require Connect. Update tests that relied on
  the old false accepts or refusals rather than catching these errors in SimCord.
- Remove old test overrides of `RequestContext.require_channel_permissions`
  when they duplicate the native thread rules; forwarding its new keyword
  arguments would retain obsolete permission semantics. Assess unrelated
  transport workarounds separately rather than removing them as a bundle.
- Archived/locked thread actions and thread-edit authority follow the
  [recorded rules](guides/permissions.md#bot-rest-behavior). Thread creators
  still need `manage_threads` to delete their own thread.
  A creator may archive/lock without `manage_threads`; archived threads can leave
  the active SDK cache, so use `fetch_channel()` when checking closed threads.
- Nicknames, thread names, channel topics, slowmode, polls and timeouts enforce
  captured boundary errors. Administrator timeouts, invalid message targets,
  empty messages and unknown stickers now fail with their observed Discord codes.
  Forums honor required tags.
- Stored application commands use Discord's normalized response shape, and
  bulk registration validates the complete batch before changing state. The
  26-option and required-after-optional cases are rejected server-side.
  NSFW enabling is deliberately rejected before registration changes state
  (`UnsupportedField` at REST boundaries, `NotImplementedError` in backend setup).
  False or omitted metadata remains compatible with ordinary discord.py sync.
  Pre-existing NSFW commands are omitted from `available_commands()` and Preview
  without exposing their identity; Preview reports generic incomplete command
  behavior only after ordinary visibility exclusions. Direct invocation still
  raises `NotImplementedError`. No age gating or NSFW channel features are modeled.
- `AllowedMentions` now controls parsed mention metadata and notification effects;
  a literal `<@id>` in content need not appear in `Message.mentions`. Explicitly
  opt intended recipients into your bot's notification policy in ping tests.
  Message flags also affect returned metadata. Inspect `env.degradations` or call
  `env.assert_no_degradations()` when a successful request losing an effect should
  fail your test. No default degradation assertion is enabled.
- `--simcord-sweep` and `--simcord-observed-permissions` are normal, supported
  pytest options. Sweeps require fresh function-scoped user fixtures; unsupported
  reruns are reported separately, never counted as proof of graceful handling.

These behaviors apply through discord.py's real parsers. Interaction wire
payloads remain full, but discord.py 2.7.1 can prefer an already-cached hidden
channel for `Interaction.channel`. Its formatter can also raise `AttributeError`
while formatting the authentic nested 50035 error for an oversized command
option list; SimCord preserves Discord's error tree rather than patching the SDK.

The [dated behavior evidence](parity-matrix.md#behavior-evidence) separates
independently captured facts, docs-based policies and deliberate gaps. It does
not certify every unrecorded wire field or human-actor rule.

## Migrating from 1.x

In 2.0, every dispatched handler joins its runnable bot-owned work before the
actor or public operation returns. Replace implicit parking with an explicit
external-input declaration:

- Use `await env.external_wait(awaitable, reason="...")` for an intentional
  external wait.
- Unknown waits time out with diagnostics; release the dependency, then call a
  later operation or `env.settle()` to recover. Do not replay the original action.
- Actor, builder, lifecycle, and time-control operations reject overlap before
  mutating the virtual world.

To keep production code independent of SimCord, inject the test environment's
`external_wait` adapter only in tests and use the normal awaitable in production,
or keep an indefinite wait outside a dispatched handler in the application's
own supervisor. The [prompt recipe](cookbook.md#a-command-waits-for-its-own-prompt)
shows the test-side patch.

SimCord follows [semantic versioning](https://semver.org/). The
**public API** below is covered by that promise: no breaking change to it without
a major version bump. Historical 2.0 settlement changes are described above.
CI continues to enforce honest parity, coverage, and offline-performance checks.

The fuzzer proves that across every route whose body is a field set — message
send and edits, webhook execute, bulk delete, and the rest — an unrecognised
request key raises `UnsupportedField` rather than being silently dropped. The
few routes that *cannot* be expressed as one flat field set are not swept under
the rug: those with no JSON body, nested application-command definitions, and
the polymorphic
interaction-callback envelope (whose message `data` is itself vetted) are
enumerated with a reason and drift-guarded, so the boundary stays explicit.

## Supported discord.py

SimCord targets **discord.py 2.7.1+** (`discord.py>=2.7.1,<3`). The locked CI
matrix tests 2.7.1, and a separate weekly workflow runs against upstream
`master`; other released 2.x versions in the declared range are not each
continuously tested. Because a faithful fake must shadow a few discord.py
internals (view timeout tasks, parser entry points), simcord verifies them at
import via `simcord._dpy_internals.verify()` and fails **loudly** with an
`ImportError` naming what moved, rather than miscompiling silently. The `<3`
ceiling is deliberate: a new discord.py major may move those internals, so the
range widens only once a release has been tested.
SimCord supports **Python >=3.11** and CI tests **3.11–3.14**. The settlement
engine uses the standard `asyncio` task factory, callback scheduling, and
timer-heap capabilities provided there.

## Public API

The public surface is exactly what `simcord` exports from its top-level package
(everything in `simcord.__all__`):

- the entry point `run` and the `Env` it yields;
- the world builders — `GuildHandle`, `ChannelHandle`, `UserHandle`,
  `RoleHandle` — and the `MemberActor` that drives simulated users;
- `SKUHandle`, `EntitlementHandle`, the Env SKU/entitlement fixture methods,
  `Env.now()`, `Env.time_context()` and the `Env`/`run` `start_time` option;
- the result objects `ResponseMessage` and `InteractionResult`;
- `Preview`, `PreviewCapture`, and the documented `window.simcordPreview` readiness fields for
  the optional local component preview;
- the request-observability type `HttpLogEntry` and `Env.http_requests`;
- permission explanations, check/degradation snapshots, observed permissions and
  `Env.assert_no_degradations()`;
- the assertion helpers (`assert_responded`, `assert_sent`, `assert_message`,
  `assert_error`, `assert_no_errors`);
- the error and parity-signal types `BackendError`, `SetupError`, `OptionError`,
  `RouteNotImplemented`, `UnsupportedField` and `UnavailableGuildRequest`.

Preview's public Python lifecycle, capture report fields, and readiness semantics are covered by
semantic versioning. `preview.snapshot()` is the covered structured read surface; its payload fields
may evolve under its `protocolVersion` key rather than the package version. Internal HTTP payloads,
endpoint names, DOM structure, and CSS classes are implementation details, not general extension
APIs.

SimCord 3.0 uses preview snapshot and browser action protocol 3, independently versioned from
the Python package. The 3.0 package marks this breaking cutover; version metadata is not a
release-certification claim. Protocol-2 consumers must migrate explicitly
using the [protocol-3 preview guide](guides/preview.md#migrating-preview-consumers-to-protocol-3);
there is no compatibility adapter or shim. The migration covers bounded navigation and candidate
pages, typed causal receipts, and versioned browser/capture status. Preview entry still requires the
complete `simcord[preview]` extra, and a surface-mode modal screenshot does not expand scroll content.
Modeled system events may add history entries and change `last_message` and event ordering.

`Env.http_requests` is the semver-covered request-observability API. Its
`HttpLogEntry` fields preserve discord.py transport arguments (`params`, `json`, and
`reason`); they are not wire-normalized query strings or encoded headers, and files are
not captured. The `json` field retains every supplied JSON-compatible shape, including
top-level arrays. `params` and `json` are detached deep snapshots, so later source
container mutations do not alter records.

The `pytest` plugin, including `simcord_env`, `--simcord-observed-permissions`,
and `--simcord-sweep`, is part of the public surface too. Sweep report categories,
permission names and source locations are supported; see the explicit
[fixture and revocation limits](guides/diagnostics.md#suite-reports-and-failure-sweeps).

The shared clock now advances UTC at intermediate resource/timer deadlines, not just the
final horizon. Allocating IDs no longer advances time; exact generated IDs change, and
shard-pinned guild IDs may embed a historical timestamp. Only one live Env per event
loop is supported and overlap rejects before hook mutation. Selected SDK UTC helpers
use virtual time without replacing application/global datetime. See
[time control](guides/time-control.md). Unverified monetization edge rules are explicit
[simulator policies](guides/monetization.md#evidence-and-open-parity-checks), not captured
Discord parity; future calibration may correct these policies.

`start_time=None` preserves the 2026-01-01 UTC origin and default generated IDs.
An aware custom origin takes effect before fixtures/startup and persists across restarts;
offsets normalize to UTC and unsupported origins fail with `SetupError` before backend
allocation or runtime hook installation. It does not virtualize application or SQL wall
clocks. The private `Clock` implementation is not a public clock-provider API.


## What is intentionally internal

Everything else may change in any release, including a patch:

- **`Backend`** and its methods, state dictionaries and payload shapes. It is
  importable for advanced assertions, but is not semver-covered — treat reads as
  best-effort and expect churn.
  Indexed message membership, owner fields and resource deadlines must be changed
  through Backend mutation methods, not by directly editing stored models or
  dictionaries. Raw writes bypass derived indexes and are unsupported. Read-only
  inspection remains useful; public builders and SDK operations maintain the indexes.
- The **route table**, route handlers and the serializers in
  `simcord.backend.serializers`.
- The **gateway event payloads** simcord injects, and the `simcord.parity`
  drift-guard machinery.
- Any module beginning with an underscore (e.g. `simcord._dpy_internals`).

## Parity is a moving target, honestly tracked

SimCord deliberately fails **loudly** on anything it does not implement — an
unimplemented route raises [`RouteNotImplemented`](parity-matrix.md) and an
unrecognised request field raises `UnsupportedField`, rather than letting a test
pass against behaviour that diverges from real Discord. The
[parity matrix](parity-matrix.md) lists what is implemented, what is not yet
implemented, and what is deliberately out of scope; all three are generated and
verified in CI, so they cannot quietly drift as discord.py evolves.

These exception types are part of the public API precisely so your tests can
assert on them.

## Migrating from 2.3 to 3.0

The error and result contracts available through `future_behavior=True` in 2.3
are unconditional in 3.0. Remove `future_behavior` from `simcord.run(...)` and
`@pytest.mark.simcord(...)`; the temporary option and legacy behavior are gone.

- Reading `env.errors` acknowledges only the currently captured prefix and returns
  a list snapshot. Later errors, including shutdown errors, still fail teardown.
  Exception objects and tracebacks are preserved. Explicit `raise_errors()` checks
  the entire history; preview diagnostics never acknowledge errors.
- Result handles remain live, but mutable payloads are detached on each read.
  Saved payloads no longer follow edits, and mutating them cannot change the world.
  Read the handle again after a genuine edit or followup.

Do not rely on saved error lists or payloads staying live. Keep a result handle and
read it again after changes; inspect newly captured errors after each expected failure.
See the [diagnostics guide](guides/diagnostics.md) and
[interaction guide](guides/interactions.md) for details.

The compatible correctness fixes reject previously accepted invalid messages and
prevent rejected forum requests from publishing partial state. Tests depending on
invalid Discord payloads must change; nullable edits remain supported.
Independent startup budgets and `strict_sync=False` remain supported.

The current release uses Preview protocol 3. No Discord visual calibration or
human accessibility sign-off is implied by local automated checks.

## Deprecation policy

From 1.0 onward, a public-API symbol is never removed or changed incompatibly
without first being deprecated for at least one minor release. A deprecated
symbol keeps working, emits a `DeprecationWarning` pointing at its replacement,
and is listed in the changelog; removal then waits for the next major version.
Anything documented above as intentionally internal carries no such guarantee
and may change in any release.
