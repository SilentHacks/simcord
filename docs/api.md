---
title: "API reference"
description: "SimCord API reference: run, Env, the builder handles, MemberActor, results, assertions, Preview and the error types, generated from the source."
---

# API reference

Everything here is importable from `simcord` unless a module path is shown. This is the
[public API](stability.md#public-api). [How SimCord works](concepts.md) explains how the pieces
fit together.

## Starting a bot

::: simcord.run

::: simcord.Env

## Builders

Builders arrange the world: guilds, channels, roles, users and webhooks. They act
immediately and skip Discord's permission checks and limits. See
[Builders arrange the world](concepts.md#builders-arrange-the-world).

::: simcord.GuildHandle

::: simcord.ChannelHandle

::: simcord.AllChannelsHandle

::: simcord.RoleHandle

::: simcord.UserHandle

::: simcord.WebhookHandle

## Premium

Created with `env.create_sku()`, `env.grant_entitlement()`, `env.seed_entitlement()`,
`env.create_subscription()` and `env.seed_subscription()`. See
[Premium features](guides/monetization.md).

::: simcord.SKUHandle

::: simcord.EntitlementHandle

::: simcord.SubscriptionHandle

## Actors

A `MemberActor` is a simulated person in a guild, returned by `guild.add_member(...)`. It
acts through Discord's rules, as a real user would. See
[Actors act as users](concepts.md#actors-act-as-users).

::: simcord.MemberActor

## Results

Returned by `slash`, `context_menu`, `click`, `select` and `submit_modal`. See
[What the bot sent](guides/interactions.md#what-the-bot-sent).

::: simcord.InteractionResult

::: simcord.ResponseMessage

## Assertions

Helpers that print what the bot did when they fail. They work with any test runner. See
[Assertions](guides/diagnostics.md#assertions).

::: simcord.assert_sent

::: simcord.assert_responded

::: simcord.assert_message

::: simcord.assert_error

::: simcord.assert_no_errors

## Requests

`env.http_requests` holds one of these for each request the bot made. See
[Every request the bot made](guides/diagnostics.md#every-request-the-bot-made).

::: simcord.HttpLogEntry

## Preview

Install `simcord[preview]` to use it, and `simcord[screenshot]` for screenshots. See the
[Preview guide](guides/preview.md) and the [protocol reference](reference/preview-protocol.md).

::: simcord.preview.Preview

::: simcord.preview.PreviewCapture

## Errors

| Error | Raised when |
| --- | --- |
| `BackendError` | Discord would refuse what a simulated user did |
| `SetupError` | The test asks for something impossible, such as clicking a message the user can't see |
| `OptionError` | A slash command gets options Discord wouldn't send; see [options are checked first](guides/testing-slash-commands.md#options-are-checked-first) |
| `RouteNotImplemented` | The bot calls an API route SimCord doesn't simulate |
| `UnsupportedField` | A request uses a field or query option SimCord doesn't simulate |
| `UnavailableGuildRequest` | The bot calls a guild that is in an [outage](guides/moderation-and-guild.md#guild-outages) |

Requests Discord would refuse raise discord.py's own `discord.HTTPException` subclasses in
the bot, as on Discord.

::: simcord.BackendError

::: simcord.SetupError

::: simcord.OptionError

::: simcord.RouteNotImplemented

::: simcord.UnsupportedField

::: simcord.UnavailableGuildRequest
