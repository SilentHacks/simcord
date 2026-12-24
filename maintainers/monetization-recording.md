# Recording monetization behaviour

How SimCord's SKU, entitlement and subscription behaviour was checked against Discord, and
how to record more. Users read the [premium features guide](../docs/guides/monetization.md).

## What the recordings established

Recorded on Discord (sandbox and Application Test Mode, for user and guild owners):

- API-created test entitlements have null dates; a guild grant names the bot as buyer.
- Error codes and their order of checks: unknown SKU 10027, wrong-scope SKU 50057, invalid
  owner 50035 before the SKU, a live subscription in any tier blocking another grant 40074,
  repeat consume 40022, wrong-kind consume 40018, deleting or consuming a deleted
  entitlement 404/10029. Type-4 test purchases can be deleted.
- Entitlement listing with filters, in both cursor directions, past 100 rows.
- Purchase, upgrade, scheduled downgrade, cancel and resume: the events, their order and
  payloads. Subscription detail without a user fails with 400/10013; the list is
  authoritative. Cancelling keeps a scheduled downgrade. An immediate upgrade ends the old
  entitlement, creates a type-1 entitlement for the new SKU, then sends the subscription
  event.

SimCord policy (not recorded): groups can't be granted; recurring entitlements default to
type 8; IDs, slugs and fulfilment fields; exact time boundaries; zero or both scope flags
fail with 50057; deleting an entitlement of another origin fails with 40019; renewal, end,
revoke, delete and replay events; detail with a `user_id`; the 30-day default period.

Not specified: the order of guild and user entitlements in an interaction (recordings
disagree). Not simulated: checkout, payments, refunds, and application plans, credits or
trials.

Not yet verified: natural expiry, an activated downgrade, future start dates, ended
consumables, duplicates after a natural end, the default `limit`, every interaction family,
and delivery across several real shards.

Cancellation is not expiry, an upgrade's end is not natural expiry, and a scheduled
downgrade is not an activated one. "No event" findings hold only for the connected
observation window.

## Recording

All recorders need an authorized, verified, team-owned application with monetization set
up, a private test server with a `parity` text channel, the bot installed with `bot` and
`applications.commands`, and no other process using the same token. Privileged intents stay
off and the Interactions Endpoint URL blank. Networked recording needs aiohttp 3.12 or
later. Type the bot token only at the hidden prompt.

Output goes to a new ignored `.discord-reference-captures/monetization-*` directory. Its
`manifest.json` journals every created ID and the cleanup. Secrets are redacted, but IDs
and member details remain, so review before sharing.

### Subscription sandbox

Create two unpublished user-subscription SKUs, `Parity Subscription A` and `B`. Then:

```bash
uv run python scripts/capture_monetization_reference.py --guild SERVER_ID --user YOUR_USER_ID
```

Run `/simcord_parity_probe` in `#parity` when asked. The recorder grants, duplicates,
deletes and recreates test entitlements, watches 60-second windows after each change, and
cleans up only grants it can prove it created. `--self-test` checks the recorder offline.

### Test-mode purchases and consumption

Use a `Parity Consumable` and a `Parity Durable` SKU. Publishing an item can expose it to
real buyers, so get the app owner's approval first. In Discord, turn on Developer Mode and
Application Test Mode for the application, and check the orange banner names it. Then:

```bash
uv run python scripts/capture_monetization_reference.py \
  --mode purchases --test-mode-confirmed --guild SERVER_ID --user YOUR_USER_ID
```

Buy exactly one item, only when prompted. Purchases aren't deleted by cleanup.

### Remaining cases

```bash
uv run python scripts/capture_remaining_monetization.py \
  --guild SERVER_ID --user YOUR_USER_ID --other-user CONSENTING_USER_ID
```

This records rejection codes, deleting test purchases, duplicates across SKUs and owners,
listing past 100 rows, and guild projections. `--other-user` is a second consenting user;
leave it out if there isn't one. Report both the session status and the `Evidence valid`
result.

Further modes, each into a new directory:

| Flags | Records |
| --- | --- |
| `--mode guild --other-guild ID --deleted-purchase --test-mode-confirmed` | Guild subscriptions across two servers and two members, and a fresh consumable deleted before consuming |
| `--live-upgrade --team-discount-confirmed` | A real upgrade, only with the team's 100% discount and a 0.00 total; cancel every subscription afterwards |
| `--upgrade-from DIR --team-discount-confirmed --output DIR` | An immediate upgrade and a scheduled downgrade from an earlier cancelled subscription |
| `--expiry-from DIR --output DIR` | Natural expiry; start within 30 minutes of the saved period end |

Never pay to get past a missing discount. If anything is interrupted, cancel live
subscriptions in Discord first, then resume the same directory; never buy again to repair a
checkpoint.

### Recovery

Press Ctrl+C once, so cleanup can finish, and keep the directory:

```bash
uv run python scripts/capture_remaining_monetization.py --resume DIR
uv run python scripts/capture_remaining_monetization.py --resume DIR --cleanup-only
```

A write with no recorded answer is never retried or guessed from a list; ask a reviewer to
resolve it. Only resources with a matching receipt are cleaned up.

### Validation

```bash
uv run python scripts/validate_monetization_reference.py DIR
```

It checks the recording's integrity, ownership and cleanup, request matching, observation
windows and pagination. `completed_with_blockers` with `Evidence valid: True` is a valid
partial run. Validation doesn't make the simulator's behaviour approved.
