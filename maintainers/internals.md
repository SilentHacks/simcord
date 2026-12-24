# Internals

How SimCord is put together, for contributors. The user-facing summary is
[docs/architecture.md](../docs/architecture.md).

## The two seams

- Every REST call goes through `HTTPClient.request(route)`. Interaction responses go
  through the async webhook adapter, which also has one `request` method. SimCord's fake
  transports route both into the in-memory `Backend`.
- Every gateway event enters through `ConnectionState.parsers[event](payload)`.
  `gateway.py` injects Discord-shaped payloads there.

## Rules for the backend

- Every state change lives on `Backend` and emits its own gateway event there. Route
  handlers parse the request, check permissions with `ctx.require_*_permissions`, call one
  `Backend` method and serialize the result. A change can't be announced inconsistently or
  forgotten.
- Compound changes validate every input before changing models or emitting events. HTTP
  routes keep the caller, reason and audit context.
- Message edits go through prepare and commit. HTTP parses and stages uploads; preparation
  owns validation and the changed payload; commit updates the existing message.
  Attachments are bound before CDN installation. A failure while delivering after the
  commit doesn't roll state back.
- Serializers are annotated with discord.py's `discord.types` TypedDicts, so shape drift
  in a new discord.py release shows up in pyright.
- Every private discord.py touchpoint lives in `_dpy_internals.py`, behind the import-time
  self-check. A weekly workflow runs against discord.py `master`.
- Ordered ID indexes serve bounded message reads. Deadline scheduling tracks only
  actionable poll, event and entitlement deadlines. Indexes are updated before events are
  published and never replace the models.
- Explicitly ending a backend `Poll` shared by several messages scans their aliases to
  retire every deadline (O(history), rare). Automatic expiry stays index-driven.
- A scheduled-event pass fixes the set of guilds when it starts, and each guild's events
  when it reaches that guild, in registration order. Events added to the current guild
  wait for the next pass.
- Payload copies: REST and SDK responses, retained request and event history and live
  subscriber envelopes have independent nested data. Input is copied before edit and
  upload side effects. Exact dict and list wire graphs are copied iteratively, keeping
  aliases and cycles; anything else falls back to `deepcopy`. Type checks use identity.
  A subscriber-free emission keeps one snapshot. Don't remove these copies to improve a
  benchmark.
- AutoMod rules prepare literals and regexes lazily, per keyword position, only for
  keywords reached while matching. A keyword tuple detects in-place changes; preparation is
  replaced, not accumulated, and there is no global rule cache. Pure-ASCII text and
  keywords skip regex work when the lowercase literal is absent.

## Settling

- `Env` owns the lifecycle and the world. `_runtime.py` installs paired loop hooks and
  owns task, callback, executor and external-wait records. `_settlement.py` classifies
  them through a narrow view.
- A context-local bot scope is captured before task and callback creation, so work stays
  owned by the bot across parking, waking, timeouts, restarts and teardown.
- Settling joins every runnable owned task and callback, including executor work, and
  recognises discord.py waits, composition, `external_wait` and verified sleep timers.
  Executor completion is tracked separately from cancelling the caller's future. Pool
  hooks are restored after the last `Env` detaches.
- Callback registration, invocation-before-publication and retirement share one short
  reentrant lock per `Env`. Settlement takes snapshots under it and runs callbacks after
  releasing it. `_WorkState` alone changes callback indexes and picks one live handle at a
  time, so cancellation and new work are seen between callbacks.
- Wait recognition first consults the task and waiter wake index; a task with no indexed
  wake can't have a real timer to cancel. Sleep parking uses the earliest live wake across
  tracked and native timers. View discovery reads the lifecycle fields verified for the
  supported discord.py.
- Settling drains progress across loop turns before classifying waits again, checks the
  deadline during continuous progress, and needs a stable result before returning.
- Public actions, builders, lifecycle calls and `advance_time` take an exclusive guard
  before changing anything. A failed settle keeps ownership, so later operations can
  join resumed work without replaying the action.
- `_modal.py` validates and serializes modals through the actor permission checks and
  interaction dispatch.

## Preview

- `Env.preview(...)` runs an `aiohttp` server bound to `127.0.0.1`. A random capability in
  the URL fragment plus page context headers authorize reads and actions. Each page and
  managed screenshot has its own viewer, focus and generation.
- Polling is revision-based. `refresh()` settles and republishes; background changes
  aren't pushed live. Pillow media work is bounded and runs off the `Env` loop. Base
  imports start no server, worker or browser.
- Python side: `_action_plans.py` prepares lazy actions; identity, projection and query
  modules feed `_snapshot.py`. Publications and the latest result keep their own frozen
  dependencies. Capture pins check for lost dependencies before and after taking the PNG.
- Navigation seeks through the numeric message indexes and stops once the page and its
  boundary witnesses are known. Messages without `<` skip mention and emoji discovery.
  Live command catalog checks hash only published keys.
- Browser side, native ES modules without a bundler: `app.js` composes and wires events;
  `actions.js` sequences POSTs; `session.js` owns state reads, checkpoints, cancellation
  and polling; `command-catalog.js`, `command-drafts.js` and `commands.js` own the
  catalog, drafts and picker; `assets.js` owns shared URLs and metadata; `geometry.js`
  measures. Managed captures round inside the visible area; complete control and menu
  captures round outward and reject off-host bounds.

## Project layout

- `src/simcord/backend/`: models, serializers, the permission engine, the error catalog,
  the in-memory CDN and the `Backend` store.
- `src/simcord/http/`: the route table, REST handlers, and the fake `HTTPClient` and
  webhook adapter.
- `src/simcord/gateway.py`: feeds payloads to discord.py's parsers.
- `src/simcord/{env,builders,actors,results,interactions}.py`: the public API.
- `src/simcord/preview/`: Preview, with its browser code in `static/`.
- `scripts/monetization_reference_{config,journal,transport}.py`: capture configuration,
  recovery journal and raw transport for [monetization recordings](monetization-recording.md).
