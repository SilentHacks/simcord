---
title: "Versioning and support"
description: "What SimCord's semantic versioning covers, which discord.py and Python versions are supported, what stays internal, and how deprecations work."
---

# Versioning and support

SimCord follows [semantic versioning](https://semver.org/). The public API below doesn't
change incompatibly without a new major version. To move between versions, see the
[upgrade guide](upgrading.md).

<a id="migrating-from-3x-to-40"></a><a id="migrating-from-23-to-30"></a><a id="migrating-from-1x"></a>

## Supported discord.py versions

SimCord works with discord.py 2.7.1 and later 2.x releases (`discord.py>=2.7.1,<3`) on
Python 3.11 or later.

- CI tests discord.py 2.7.1 on Python 3.11 to 3.14, and runs weekly against discord.py's
  development branch. Other 2.x releases in the range aren't each tested.
- SimCord relies on a few discord.py internals, such as view timeout tasks and parser entry
  points. It checks them on import and raises an `ImportError` naming what moved, rather
  than misbehaving.
- discord.py 3 is excluded until it has been tested, because a major release may move
  those internals.

## Public API

Covered by versioning:

- everything in `simcord.__all__`: `run`, `Env`, the builders (`GuildHandle`,
  `ChannelHandle`, `AllChannelsHandle`, `UserHandle`, `RoleHandle`, `WebhookHandle`),
  `MemberActor`, `SKUHandle`, `EntitlementHandle`, `SubscriptionHandle`, the results (`ResponseMessage`,
  `InteractionResult`), `HttpLogEntry`, `Preview`, `PreviewCapture`, the assertion helpers
  and the errors (`BackendError`, `SetupError`, `OptionError`, `RouteNotImplemented`,
  `UnsupportedField`, `UnavailableGuildRequest`);
- `Env`'s documented methods and options, including `env.http_requests`, permission
  explanations, permission checks, degradations and `observed_permissions()`;
- the pytest plugin: the `simcord_env` fixture, the `simcord` marker, and the
  `--simcord-observed-permissions` and `--simcord-sweep` options with their report
  categories;
- Preview's Python API, the `PreviewCapture` fields and the documented
  `window.simcordPreview` fields.

`preview.snapshot()` and the browser protocol are versioned by their own
`protocolVersion` (currently 3), not by the package version; see the
[protocol reference](reference/preview-protocol.md). Preview's HTTP endpoints, HTML and
CSS are internal.

## Internal

These can change in any release, including a patch:

- `Backend`, its methods, state and payload shapes. It's importable for advanced reads,
  but change state only through its methods: editing stored objects directly skips its
  indexes and isn't supported.
- The route table, route handlers and `simcord.backend.serializers`.
- The gateway payloads SimCord sends, and `simcord.parity`.
- The simulated clock's implementation (`Clock`).
- Any module whose name starts with an underscore.

## Deprecations

A public name is deprecated for at least one minor release before it's removed or changed
incompatibly. It keeps working, raises a `DeprecationWarning` naming its replacement, is
listed in the changelog, and is removed only in the next major version.
