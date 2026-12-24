---
title: "Premium features: SKUs, entitlements and subscriptions"
description: "Test discord.py premium features offline with SimCord: SKUs, entitlements, subscriptions, consumables, premium buttons, expiry and event replay."
---

# Premium features

This guide shows how to test features that depend on what a user or guild has bought:
SKUs, entitlements and subscriptions. SimCord simulates Discord's side, meaning the
catalog, the entitlements and the events your bot receives. It has no checkout or billing.
Your test decides when something is bought, renewed or ends.

## Test a premium command

The bot checks `interaction.entitlements` and offers a premium button when the guild
hasn't bought the SKU:

??? example "The bot"

    ```python
    --8<-- "examples/docs/test_premium.py:bot"
    ```

```python
--8<-- "examples/docs/test_premium.py:entitlement"
```

`env.create_sku(name, id=...)` adds an SKU to the catalog. A fixed `id` lets the bot's code
name it. `grant_entitlement` gives the guild (or, with `user=`, a person) the SKU and sends
`on_entitlement_create`. It returns once the bot has finished reacting.

## Premium buttons

A premium button (`discord.ui.Button(sku_id=...)`) opens Discord's store. It doesn't call
your bot, so a test can't click it. Check that the bot offered it:

```python
--8<-- "examples/docs/test_premium.py:button"
```

`interaction.response.require_premium()` is deprecated in Discord's API and raises
`UnsupportedField`. Use a premium button instead.

## The catalog

| `type=` | For |
| --- | --- |
| `discord.SKUType.subscription` (the default) | A recurring plan |
| `discord.SKUType.subscription_group` | A group listing plans. Creating one doesn't link any plans to it. |
| `discord.SKUType.durable` | A one-time purchase that lasts |
| `discord.SKUType.consumable` | A one-time purchase the bot uses up |

Subscriptions are for guilds unless you pass
`flags=discord.SKUFlags(user_subscription=True)`. A user-only SKU can't be sold to a guild,
or the reverse.

## Entitlements

| Method | Use it for | Sends events |
| --- | --- | --- |
| `await env.grant_entitlement(sku, guild=... / user=...)` | A purchase during the test | Yes, and waits for the bot |
| `env.seed_entitlement(sku, guild=... / user=...)` | Something bought before the test started | No |

`seed_entitlement` is a plain call, so it works before the bot starts, for example to test
what `setup_hook` does with existing purchases. It accepts past `starts_at` and `ends_at`,
`deleted=True`, `consumed=True` (for consumables) and a future `scheduled_end_at`.

Owners can be handles or raw IDs, and don't have to be in the bot's cache. A guild
entitlement can name the buyer with `user=`. That person gets no access elsewhere. A
personal entitlement follows the user who triggers the interaction, never the target of a
context menu.

`EntitlementHandle` changes an entitlement later:

| Method | Effect |
| --- | --- |
| `schedule_end(when)` | Ends it at `when` on SimCord's clock. `None` cancels the end. |
| `end()` | Ends it now and sends `on_entitlement_update`. |
| `revoke()` | Deletes it and sends `on_entitlement_delete`. |
| `replay_create()` | Sends the original `on_entitlement_create` again, to test that the bot doesn't fulfil a purchase twice. |
| `snapshot()` | A new `discord.Entitlement` with the current state. Older ones don't update. |

```python
--8<-- "examples/docs/test_premium.py:expiry"
```

`ends_at` stays `None` until the end actually happens, as on Discord.

If settling fails after a grant, for example because the bot raised, the grant has
already happened. The error's notes give its ID: use `env.get_entitlement(id)` instead of
granting again.

## Subscriptions

`env.create_subscription(sku, user)` sends what Discord sends for a purchase, in order:
`on_subscription_create` with status 1 and no entitlement, then `on_entitlement_create`, then
`on_subscription_update` with status 0. Pass `guild=` for a guild subscription.

```python
--8<-- "examples/docs/test_premium.py:subscription"
```

| `sub.status` | Meaning | Access |
| --- | --- | --- |
| 0 | Active | Open |
| 1 | Inactive: not started yet, or ended | Closed |
| 2 | Ending: the user cancelled | Open until the period ends |

discord.py 2.7.1 swaps the names of statuses 1 and 2. In your bot, compare
`subscription.status.value` with the numbers above, not the enum names.

The clock never changes a subscription on its own. The test calls each change, which also
lets it cover a late payment: advance past the period's end, check access is still open,
then call `renew()` or `end()`.

| Method | Effect |
| --- | --- |
| `cancel()`, `resume()` | Set or clear the pending end |
| `upgrade(sku)` | Switches to another SKU now, ending the old entitlement and starting a new period |
| `schedule_renewal_skus([sku])` | The SKUs the next renewal switches to. `None` clears them. |
| `renew()` | Starts the next period. Takes `period`, or exact `current_period_start` and `current_period_end`. |
| `end()` | Ends the subscription and its entitlements |
| `revoke()` | Ends it and deletes its entitlements, as after a chargeback |
| `delete()` | Sends `on_subscription_delete` and hides it from lists. Entitlements stay. |
| `replay_latest()` | Sends the latest subscription event again |

- `start_inactive=True` stops after the first event, so you can test a bot that sees the
  subscription before the entitlement. Continue with `await sub.activate()`.
- `period` defaults to 30 days.
- `env.seed_subscription(...)` creates one without events, also before the bot starts.
  `status=1` seeds an ended one.

### Reading subscriptions in the bot

List them with `SKU.subscriptions(user=...)`. The list includes ended subscriptions,
oldest first. After an upgrade, a subscription is listed under its new SKU:

```python
--8<-- "examples/docs/test_premium.py:list"
```

Don't use `SKU.fetch_subscription(id)`. discord.py 2.7.1 leaves out the user ID, so Discord
answers 400 with code 10013 (Unknown User) even when the subscription exists. SimCord
answers the same.

## Consumables

```python
--8<-- "examples/docs/test_premium.py:consumable"
```

Consuming a purchase marks it as delivered. Keeping track of what it bought (credits,
coins) is your bot's job. Consuming it twice fails with 400, code 40022.
`replay_create()` lets you check that the bot doesn't hand out the same purchase twice.

## Test entitlements from the bot

`Client.create_entitlement(sku, owner, owner_type)` uses Discord's API for test
purchases. It returns `None`, so list or fetch entitlements to find the new one, and
`Entitlement.delete()` removes it.

| Error | When |
| --- | --- |
| 400, 10027 (Unknown SKU) | The SKU doesn't exist |
| 400, 50057 (Invalid SKU) | It isn't a subscription for that kind of owner |
| 400, 40074 | The owner already has a subscription that hasn't ended, in any tier |
| 400, 50035 | `owner_type` or `owner_id` is invalid (checked before the SKU) |
| 404, 10029 | Deleting or consuming an entitlement that's already deleted |
| 400, 40018 | Consuming something that isn't consumable |

## Where the bot receives these events

`on_entitlement_*` and `on_subscription_*` need no intent and arrive on shard 0, even
for a guild on another shard. A bot process without shard 0 doesn't get them.
Interactions carry the entitlements of both the user and the guild, in no fixed order.
`env.restart_bot()` keeps the catalog, entitlements, subscriptions and scheduled ends.
It doesn't send their events again, so `setup_hook` should read them through REST.
Leaving a guild doesn't remove its entitlements or their scheduled ends.

## Listing every entitlement

discord.py 2.7.1's `bot.entitlements()` can skip or repeat entitlements across pages, and
it ignores `exclude_deleted=False` by default. For all entitlements that aren't deleted,
page forwards from the start:

```python
entitlements = [e async for e in bot.entitlements(limit=None, after=discord.Object(id=0))]
```

To include deleted ones, page through the raw API. It returns dictionaries:

```python
cursor = None
while True:
    page = await bot.http.get_entitlements(
        bot.application_id, limit=100, before=cursor, exclude_deleted=False
    )
    handle(page)  # your code
    if len(page) < 100:
        break
    cursor = int(page[-1]["id"])
```

SimCord answers each page exactly as asked, so these problems come from discord.py, not
the simulation. Check again after upgrading discord.py.

[Preview](preview.md#premium-button-presentations) can show premium buttons with names and
prices you supply. Clicking one there explains the purchase step and grants nothing.
