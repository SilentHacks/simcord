# Preview visual calibration

How to collect screenshots of real Discord to compare Preview against, and how to check
them. This is maintainer work; Preview's users don't need it.

Nothing here automates a Discord user account. A person logs in, clicks and types; the
tools post fixtures with a test bot and take screenshots.

## What "calibrated" means

Preview reports three separate things for every capture:

| State | Means |
| --- | --- |
| Ready | The page finished drawing |
| Complete | Nothing in scope was missing |
| Calibrated | A reviewed, provenance-checked Discord reference exists for that fixture and profile, and the comparison was reviewed |

No calibrated reference pack is bundled, so captures report `calibrated=false`. A PNG that
repeats proves the local renderer is stable, not that it matches Discord.

## The fixture ledger

[`tests/fixtures/preview/coverage.json`](../tests/fixtures/preview/coverage.json) is the
single record of Preview fixtures. Each row has its recipe, payload hash, crop and profile,
and three separate statuses: `referenceStatus`, `implementationStatus` and
`comparisonStatus`. `profiles.json`, `states.json` and `measurements.json` beside it hold
the profiles, state recipes and measured regions. The gallery factories live in
`tests/fixtures/preview/catalog.py`.

Rows without a usable reference are `blocked`, with the reason and what's needed. A
whole-window image that includes Discord's own navigation is `not_comparable`. Never mark
a row passing without a reviewed reference, and never add fixture-specific CSS or a fake
shell to make one pass.

Check the ledger without opening any image:

```bash
uv run python scripts/compare_visual_reference.py --check-manifest tests/fixtures/preview/coverage.json
```

## Capture SimCord's side

```bash
uv sync --extra dev --extra screenshot
uv run playwright install --with-deps chromium
uv run python scripts/capture_visual_reference.py --check
uv run python scripts/capture_visual_reference.py --fixture historical.ref.00.index.idle
uv run python scripts/capture_visual_reference.py --family buttons
uv run python scripts/capture_visual_reference.py --all
```

Use a fresh output directory for each selection. States the runner can't reach are
`blocked`, never saved as idle. Compare against a private reference batch:

```bash
uv run python scripts/compare_visual_reference.py \
  --manifest tests/fixtures/preview/coverage.json \
  --reference-dir .discord-reference-captures/private \
  --actual-dir .discord-reference-captures/current \
  --output-dir .discord-reference-captures/diff --required
```

Add `--fixture ID` or `--family NAME` to narrow it. Exit codes: `0` passed, `1` a visual
difference, `2` invalid, blocked or not comparable rows. Don't turn a `2` into a pass by
lowering a threshold or supplying a made-up reference.

## Capture Discord's side

You need Git, Python 3.11+, uv and a graphical desktop.

### 1. Check the tools offline

```bash
uv run python scripts/discord_reference_bot.py --check
uv run python scripts/capture_discord_reference.py --check
```

These use a local page and never contact Discord.

### 2. Prepare a private test server and bot

Create your own application in the Discord developer portal and install it in a private
test server with the `bot` and `applications.commands` scopes. In a quiet channel kept for
fixtures, allow View Channel, Send Messages, Embed Links and Attach Files. No privileged
intents, Administrator or user token are needed. For entity menus, add a second consenting
test member, a role and another text channel, with neutral names.

Start the bot (terminal A), with the server ID you copied in Developer Mode:

```bash
uv run python scripts/discord_reference_bot.py --guild-id GUILD_ID --prompt-token \
  --output-dir .discord-reference-captures/private/bot-batch-01
```

Type the bot token only at the hidden prompt. `DISCORD_TOKEN` and `DISCORD_GUILD_ID` also
work. Premium controls need an active SKU of this application in `DISCORD_SKU_ID`.

When it says the commands are synced, run `/visual_references` in the channel yourself. The
bot posts the gallery and writes `bot-fixtures.json` and the exact attachment bytes into the
output directory. It also registers the slash-command picker fixtures (`/picker_options`,
`/all-optional`, `/tag`, `/upload`, `/config set`, `/manage_settings`, the DM commands and
`/no-option`). Keep the bot running while you capture, and use a new numbered directory for
each gallery post.

### 3. Capture

In terminal B:

```bash
uv run python scripts/capture_discord_reference.py \
  --fixtures .discord-reference-captures/private/bot-batch-01/bot-fixtures.json \
  --output-dir .discord-reference-captures/private/capture-batch-01 \
  --width 1280 --height 700 --delay 8
```

It opens Chromium with its own profile in `.discord-reference-captures/browser-profile`.
Log in there, open the test channel, and set 100% zoom, the dark theme, Cozy display and a
known font size and language. Answer the tool's profile questions; leave unknowns as
`unknown`. Don't change settings during a batch. The profile holds your login: never share
it, and delete it afterwards if you like.

For each capture, give the fixture ID, a unique state name, a crop (`auto` for an idle
message or open modal, or `x y width height` in CSS pixels for menus) and notes on what you
did and saw. During the countdown, go back to Discord and set up the state yourself: hover,
focus or reopen the menu. The tool refuses the wrong page or channel, a device pixel ratio
other than 1, and existing names. Read the DOM only to measure; don't change CSS or the page.

A first batch:

| Fixture | States |
| --- | --- |
| REF-10-LEGACY-EMBED | `idle` |
| REF-20-BUTTONS | `idle`, `primary-hover`, `primary-focus` |
| REF-30-STRING-SELECT | `closed`, `open`, `two-selected`, `escape-cancel` |
| REF-31-ENTITY-SELECTS | `user-open`, `role-open`, `mentionable-open`, `channel-open`, `user-selected` |
| REF-50-MODALS | `text-empty`, `text-focus`, `text-validation`, `text-filled` |
| REF-40-V2-LAYOUT-MEDIA | `idle-top`, `idle-media`, `spoiler-revealed` |
| `planned.slash_commands.*` | `browsing`, `all-optional-options`, `choice-suggestions`, `entity-members`, `boolean`, `autocomplete-f`, `validation-error`, `attachment`, `no-option`, `narrow-360x640` |

Never buy anything, and never infer a state you didn't capture. Enter `q` to finish.

Each PNG gets a JSON sidecar, and `reference-pack.json` records hashes, the viewport,
browser, locale, timezone, fonts, your settings, the crop and your notes. Everything starts
as observed-unreviewed and uncalibrated. Check every image for the right state, private
content and cut-off edges.

### 4. Export

```bash
uv run python scripts/capture_discord_reference.py \
  --export .discord-reference-captures/private/capture-batch-01 \
  --zip .discord-reference-captures/private/calibration-batch-01.zip
```

The ZIP includes only the manifest, the declared images and sidecars and their assets. It
still holds server and user IDs, so share it only privately, never in an issue or commit.
Send a short list of captures, missing states and unknowns with it.

## Check and replay a returned pack

```bash
uv run python scripts/validate_discord_reference_pack.py --archive calibration-batch-01.zip
```

Pass `--expected-sha256` with a fingerprint received separately to confirm the archive.
`--reference` and `--output` change the default locations under
`.discord-reference-captures/`. Validation is structural only.

To reproduce the captures in SimCord, write a `replay-scene.json` beside the reference
directory with the labels you saw (viewer, roles, channels), measured `presentation.width`
and `height`, and unknowns marked as such. Then:

```bash
uv run python scripts/replay_visual_reference.py \
  --reference-dir .discord-reference-captures/calibration-batch-01/reference \
  --scene .discord-reference-captures/calibration-batch-01/replay-scene.json \
  --output-dir .discord-reference-captures/calibration-batch-01/replay
```

`--fixture` and `--state` narrow it. Values the replay needs, such as
`stringSelectLabels`, `viewerLabel` and `textModalValues`, must come from what was
observed; missing ones block the state. Unsupported states and clipped menus are blocked.

Compare two crops directly once their sizes match:

```bash
uv run python scripts/compare_visual_reference.py discord.png simcord.png --output-dir OUT
```

A size mismatch is a finding, not a reason to resize. A comparison run alone never
certifies anything.

`uv run python scripts/check_reference_modal_offline.py` checks offline that the text-modal
fixture opens (its label once exceeded Discord's 45-character limit).

## Rules for evidence

- Keep tokens, IDs, names, images and capability URLs out of commits, CI logs and shared
  reports. Private files stay in the ignored `.discord-reference-captures/`.
- Don't overwrite historical hashes or rows; add new ones.
- Before claiming a match, complete the missing measurements, review deviations and do a
  human screen-reader check of modals, menus, reactions and polls.

An assistant helping with a capture session can use the
[handoff prompt](visual-calibration-handoff.md).
