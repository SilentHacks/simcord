---
title: "API reference"
description: "Complete SimCord API reference: run, Env, the builder handles (Guild, Channel, Role, User), the MemberActor verbs, InteractionResult, and the error types — generated from the source."
---

# API reference

The public API, generated from the source where possible. Names here are importable from the
top-level `simcord` package unless a module-qualified path is shown.

!!! tip "New here?"
    Read [Core concepts](concepts.md) first — it explains how these objects relate
    (builders arrange the world, actors act as users, queries assert) before you dive into
    signatures.

## Entry point

::: simcord.run

::: simcord.Env

### `Env(start_time=None)`

Sets the immutable initial virtual UTC instant before backend IDs, fixtures and startup.
`None` preserves 2026-01-01 UTC. Supply an aware `datetime`; offsets normalize to UTC.
Invalid values raise `SetupError`. Supported UTC instants are at least
2015-01-01 00:00:00 and strictly before 2154-05-15 07:35:11.104.
Elapsed time advances normally and survives bot restarts. `simcord.run` and
`@pytest.mark.simcord` accept the same option. This does not synchronize application or
SQL wall clocks; bind application time seams to `env.now` before startup when needed.
See [time control](guides/time-control.md#choosing-the-initial-utc-instant).

### `Env(settle_timeout=5.0)`

`settle_timeout` is the default maximum time spent joining runnable bot work. A direct
`await env.settle(timeout=...)` override is available; `idle=` is only the polling interval.
Use `await env.external_wait(awaitable, reason="...")` for one explicitly scoped external
input wait. It applies to the calling task only. Unknown waits remain active and produce
a diagnostic timeout. Do not label whole framework runs as external waits; see the
[framework integration limits](concepts.md#actors-act-as-a-real-user).

### `Env(approved_intents=None)`

`None` skips explicit privileged-intent approval checks and permits REST Message Content
access, preserving the permissive fixture default. An explicit `discord.Intents.none()`
denies that access. REST authorization follows this Portal/API setting independently of
the bot's requested Gateway mask; normal exemptions and interaction-selected access remain.
Bot-visible projections never redact authoritative actor/backend fixture state.


## Request observability

::: simcord.HttpLogEntry

`Env.http_requests` exposes these records for transport-level assertions. The `params` and
`reason` fields contain discord.py transport arguments, not wire-normalized query strings or
encoded headers; uploaded files are not captured. The `json` field preserves the supplied
JSON-compatible shape, including top-level arrays. `params` and `json` are detached deep
snapshots, so later mutations to source containers do not alter a record.

Permission refusals additionally populate `denial` with structured authorization
detail; successful requests leave it `None`. This diagnostic is separate from the
authentic Discord error body.

Use `Env.clear_injected_errors()` to remove all injected HTTP faults, or pass
`guild=` with a guild handle or ID to remove only faults scoped to that guild.

### Permission diagnostics

`Env.explain_permissions(actor, channel)` returns a JSON-friendly mapping with
`actor_id`, `guild_id`, the requested `channel_id`, `permission_channel_id`,
ordered `steps`, and final integer `effective` bits. Each step includes `source`,
`before`, `allow`, `deny` and `after`, satisfying `after = (before & ~deny) | allow`;
roles and overwrites include their target identifiers. Administrator resets to the
canonical all-permissions mask, discarding unknown bits. Thread explanations resolve
inherited parent overwrites.

`Env.permission_checks` is a detached snapshot of bot authorization checks.
`Env.observed_permissions()` returns a `discord.Permissions` union of exercised
flags, including denied checks and nonthrowing checks for requested send effects:
enabled TTS, known external emoji references, and policy-permitted mass mentions
or unmentionable role pings. Refused effects still degrade successfully and do not
populate a successful request's `denial`. Plain text, suppressed mentions, and DMs
do not add irrelevant guild effect flags. This reports exercised paths, not the
permissions needed by every possible bot execution. See
[permission diagnostics](guides/diagnostics.md#permission-diagnostics).

## Builders

Omnipotent handles for arranging the virtual Discord. Builders usually mutate
synchronously; guild outage transitions are asynchronous and settle before returning.
See [Core concepts → Builders](concepts.md#builders-arrange-the-world).

::: simcord.GuildHandle

See [guild outages](guides/moderation-and-guild.md#guild-outages) for startup
seeding, `set_unavailable(allow_requests=True)` for gateway-only outages,
`set_available()` and `remove_bot()`.

::: simcord.ChannelHandle

::: simcord.AllChannelsHandle

::: simcord.RoleHandle

::: simcord.UserHandle

::: simcord.WebhookHandle

### SKUs, subscriptions and entitlements

`Env.create_sku()` arranges explicit catalog entries (including non-grantable groups);
`seed_entitlement()` arranges history without CREATE; `await grant_entitlement()` emits
a live grant and settles. Recover a committed grant by ID with `get_entitlement()`.

`Env.seed_subscription(sku, user, ...)` arranges history without gateway events.
`await env.create_subscription(sku, user, ...)` creates a live subscription.
Use `start_inactive=True` to delay the first grant until `await sub.activate()`.
Tests are responsible for all billing state transitions (`renew()`, `cancel()`,
`resume()`, `upgrade()`, `schedule_renewal_skus()`, `expire()`, `chargeback()`,
and `delete()`); advancing the clock does not renew or expire subscriptions. With
discord.py 2.7.1, check `sub.snapshot().status.value` for active (0), inactive (1)
or ending (2). See the [monetization guide](guides/monetization.md) for examples,
REST pagination, fixture policies and calibration boundaries.

::: simcord.SKUHandle

::: simcord.EntitlementHandle

::: simcord.SubscriptionHandle


## Actors

The simulated human that drives your bot. Created by `guild.add_member(...)`. See
[Core concepts → Actors](concepts.md#actors-act-as-a-real-user).

::: simcord.MemberActor

### Slash command helpers

::: simcord.MemberActor.available_commands
    options:
      heading_level: 4

::: simcord.UserHandle.available_commands
    options:
      heading_level: 4

::: simcord.UserHandle.slash
    options:
      heading_level: 4

::: simcord.UserHandle.autocomplete
    options:
      heading_level: 4

`UserHandle.slash()` and `.autocomplete()` invoke global commands in the user's bot DM when
`BOT_DM` is an allowed context. `available_commands()` lists visible leaf invocations for the
member/channel or user's DM.

## Local preview

The optional [`Env.preview`](guides/preview.md#start-and-stop-a-session) context manager serves
viewer-authorized messages and real component callbacks from a loopback browser. It is not a
Discord connection. Install `simcord[preview]` for the bridge, or
`simcord[screenshot]` and `playwright install --with-deps chromium` for managed PNG capture.
`port=` pins the loopback origin so a pre-created forward can use the same origin on both ends;
it never makes the capability-bearing URL stable or safe to log. Keep `preview.url` secret.

`Env.preview(..., sku_presentations=...)` optionally accepts a mapping from positive SKU snowflake
strings to exactly `{"name": str, "price_text": str, "locale": str}` (`name` 1–100 characters,
`price_text` 1–80, supported Discord locale) with optional `icon_url`. Text is caller-supplied and
displayed verbatim. An icon URL must match a supported raster asset provided through `assets`;
no remote fetch or purchase action occurs. See the
[premium button preview contract](guides/preview.md#premium-button-presentations).

::: simcord.preview.Preview

::: simcord.preview.Preview.screenshot
    options:
      heading_level: 4

::: simcord.preview.PreviewCapture

`Preview.snapshot()` returns the detached JSON projection the bundled page renders — the structured
read surface for non-visual checks and text-only tooling. `PreviewCapture` is an immutable report.
Its `ready`, `complete`, and `calibrated` fields are independent; inspect `diagnostics`, `action`,
`profile`, and `geometry` rather than inferring success from a PNG path. When `screenshot()` is
called with `path=None`, `PreviewCapture.path` is `None` and `PreviewCapture.png` carries the PNG
bytes in memory. Internal `/api/*` payloads and DOM/CSS names are not extension APIs.
`Preview.screenshot(..., media_time=...)` selects a deterministic capture time; `PreviewCapture.media_metadata`
reports each validated asset's effective time, codecs, and transformation.

`viewport=(width, height)` and `layout="message" | "channel"` override only the managed capture pin;
they do not reconfigure a human page or the session defaults. Capture reports include
`schema_version=1`, `protocol_version=3`, and geometry for the visible crop, scroll offset, content
extent, overflow, logical viewport, and output dimensions.

Modal `mode="surface"` captures keep the dialog within the configured preview viewport; they do
not expand scrollable content. Use a browser session to inspect both scroll positions.

For historical protocol-1 consumers, replace the old `selected` full message with
`snapshot["messages"].get(snapshot["targetId"])` and the old `messages` picker list with
`snapshot["messageIndex"]`; `snapshot["timeline"]` orders full projections.

The current snapshot and action contract is protocol 3. Protocol-2 consumers must migrate explicitly;
there is no protocol-2 compatibility adapter or shim. See the
[protocol-3 migration guide](guides/preview.md#migrating-preview-consumers-to-protocol-3) for bounded
navigation and candidate pages, causal action receipts, authorization, publication state and capture.

## Results

Returned by the interaction verbs (`slash`, `context_menu`, `click`, `select`,
`submit_modal`). See [Slash commands → Inspecting the result](guides/interactions.md#inspecting-the-result).

::: simcord.InteractionResult

::: simcord.ResponseMessage

## Assertions

Runner-agnostic helpers whose failure messages print what the bot actually did. See
[Errors & diagnostics → Assertions](guides/diagnostics.md#assertions).

::: simcord.assert_sent

::: simcord.assert_responded

::: simcord.assert_message

::: simcord.assert_error

::: simcord.assert_no_errors

## Errors

::: simcord.OptionError

Its `.code` names the validation failure and `.option` is the option
name, or `None` for `command-not-leaf`; the [slash command guide](guides/testing-slash-commands.md#validate-slash-options)
lists the codes.

::: simcord.BackendError

::: simcord.SetupError

::: simcord.RouteNotImplemented

::: simcord.UnsupportedField

::: simcord.UnavailableGuildRequest

This is a SimCord exception, not `discord.HTTPException`. Its `guild_id`
identifies the affected guild and `request` describes the attempted operation.
For HTTP requests, use `allow_requests=True` to route normally or
`Env.inject_error(..., guild=...)` to declare an HTTP error. Neither applies
to gateway member requests.
