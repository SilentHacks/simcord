---
title: "Preview: see and click your bot's messages in a browser"
description: "Open your discord.py bot's messages, components and modals in a local browser page with SimCord Preview, click them for real, and take repeatable screenshots or structured snapshots."
---

# Preview your bot's messages

Preview shows the messages your bot sent in a local browser page that looks like Discord.
Clicking a button or submitting a modal there runs your bot's real callback, the same as
`alice.click(...)` in a test. Preview can also take screenshots and return what the page
shows as data.

```python
--8<-- "examples/docs/test_preview.py:snapshot"
```

??? example "The bot used on this page"

    ```python
    --8<-- "examples/docs/test_preview.py:bot"
    ```

## Install

```bash
pip install "simcord[preview]"                 # the browser page and snapshots
pip install "simcord[screenshot]"              # also screenshots
playwright install --with-deps chromium        # the browser screenshots use
```

`--with-deps` installs the system libraries Chromium needs on a bare Linux machine. Ordinary
SimCord tests never load any of this. Opening a Preview without the extra raises an error
that names the extra to install.

## Start and stop a session

`env.preview(channel, viewers=[...])` is an async context manager. Open it while the
environment is running and close it before the environment ends:

```python
async with env.preview(channel, viewers=[alice]) as preview:
    print(preview.url)              # open this in a browser
    await preview.show(panel)       # the message the page focuses on
    await preview.wait_closed()     # until you end the session in the browser
```

- One Preview at a time per `Env`. Leaving the `async with`, shutting down the
  environment, or `preview.close()` ends it.
- Closing a browser tab ends only that page. **More → End preview session** ends the whole
  session.
- No browser opens by itself. Open `preview.url`, or use [screenshots](#screenshots).
- `env.restart_bot()` keeps the session. Call `await preview.refresh()` afterwards, or
  reload the page; until then, the page's clicks are refused as stale.

`preview.url` contains a secret that grants access to the page. Treat it like a password:
keep it out of CI logs, issues, screenshots and agent transcripts.

### Options

| Option | Default | Effect |
| --- | --- | --- |
| `viewers` | required | Who the page can show the channel as; see [viewers](#viewers) |
| `layout` | `"message"` | `"message"` shows one message. `"channel"` shows the channel's recent history with a message box. |
| `display` | `"responsive"` | `"responsive"` fits the browser window. `"fixed"` keeps exactly `width` × `height`. |
| `width`, `height` | `960`, `720` | The page size for `"fixed"` and for screenshots |
| `locale`, `timezone` | `"en-US"`, `"UTC"` | How dates and times are shown |
| `presentation_time` | the simulated clock | The time relative timestamps ("5 minutes ago") count from |
| `assets` | none | Images and files for URLs the bot links to; see [offline media](#offline-media) |
| `sku_presentations` | none | Names and prices for premium buttons; see [below](#premium-button-presentations) |
| `port` | any free port | A fixed port, useful for [remote machines](#use-preview-on-a-remote-machine) |

Each browser page can also change its own layout, size and viewer from its toolbar without
affecting other pages.

## Viewers

`viewers` lists who may be shown. The first is the default; the page can switch between
them with **Viewing as**. The page only shows what that person could see on Discord:

- In a guild, viewers must be members who can see the channel and read its history, and
  members of a private thread.
- In a DM, the viewer is the user (`UserHandle`) the DM belongs to.
- Ephemeral messages appear only for the user they were sent to.

Access is checked again on every read, so a message deleted or hidden in the test disappears
from the page.

## Keep the page up to date

The page shows what was true when it was last published. Clicks and messages sent from
the page update it straight away. Changes the test makes (actor calls, `advance_time`,
builders) appear after `await preview.refresh()`, which waits for the bot and republishes
every page, keeping each page's viewer, drafts and scroll position.

If an action in the page fails or times out, it may still have changed something. Refresh
the page; never repeat the action.

## What you can do in the page

- Click buttons, choose from select menus, fill in and submit modals, including file
  uploads.
- In `layout="channel"`: scroll through history, send and reply to messages as the
  viewer, edit your own messages, delete, pin, react and vote in polls, all with the
  viewer's permissions.
- Type `/` in the message box (channel layout) to pick and run one of the bot's slash
  commands. The picker shows the commands the viewer
  [can see](testing-slash-commands.md#who-can-see-a-command), with autocomplete and the
  same option checks as `alice.slash(...)`. It doesn't list Discord's built-in commands or
  context menu commands.
- Open **Messages** to search the channel, and **Inspector** to see what each action did,
  plus any problems in **Diagnostics**.

Link buttons open their URL only when clicked. Premium buttons don't call your bot; they
show a note that buying happens on Discord. Uploads are limited to 10 MiB per file and
25 MiB per action.

Everything can be used with the keyboard: Tab between controls, arrow keys in menus,
Enter to choose, Escape to close.

## Structured snapshots

`await preview.snapshot()` waits for the bot, republishes, and returns what the page shows
as a dictionary. It suits assertions and agents that can't use a browser:

| Key | Holds |
| --- | --- |
| `targetId` | The ID of the focused message |
| `messages` | The messages the page shows, by ID |
| `timeline` | Their IDs in display order |
| `messageIndex` | Short summaries for search, up to 50 |
| `modal` | The open modal, if any |
| `diagnostics` | Problems found while rendering, each with a `code` |
| `lastAction` | What the last page action did |

The [Preview protocol reference](../reference/preview-protocol.md#snapshots) describes every
field. A snapshot holds the viewer's private data, so keep it out of shared reports.

## Screenshots

`await preview.screenshot(path, ...)` saves a PNG and returns a `PreviewCapture` report:

```python
--8<-- "examples/docs/test_preview.py:screenshot"
```

| Parameter | Default | Effect |
| --- | --- | --- |
| `path` | `None` | Where to save the PNG. `None` keeps it in memory, in `capture.png`. |
| `viewer` | the session's viewer | Who to show the channel as |
| `target` | the focused message, else the latest | A message, response, interaction result or ID |
| `mode` | `"surface"` | `"surface"` crops to the message or modal. `"viewport"` captures the whole page area. |
| `viewport` | the session's size | `(width, height)` for this capture only |
| `layout` | the session's layout | `"message"` or `"channel"` for this capture only |
| `media_time` | `0.0` | Which moment of an animation or video to capture, in seconds |
| `allow_incomplete` | `False` | Save even when something couldn't be drawn |

The report's `ready` says the page finished drawing; `complete` says nothing was missing.
`diagnostics` says what was missing, and `geometry` and `profile` describe the capture.

- Screenshots use their own read-only page, so they don't include drafts or open menus from
  a page you're using. Take a browser screenshot of that page for those.
- A modal is captured as it appears, inside the page; long modals aren't expanded.
- The same profile gives the same layout, but antialiasing can differ between runs. Compare
  what's drawn, not the PNG bytes.
- A screenshot fails if the bot is still busy, the viewer lost access, or the bot restarted
  during the capture.

## Premium button presentations

SimCord doesn't know your store's names and prices, so a premium button needs them
supplied, or it shows a placeholder and the `premium-sku-metadata-missing` diagnostic:

```python
--8<-- "examples/docs/test_preview.py:sku"
```

Each entry, keyed by the SKU ID as a string, needs `name` (up to 100 characters),
`price_text` (up to 80) and a Discord `locale`. An optional `icon_url` must have its image in
`assets`.

## Offline media

Preview never downloads anything. Files the test uploaded are shown from SimCord's own
storage. For other URLs, such as an embed image, supply the bytes:

```python
assets={"https://example.com/logo.png": ("logo.png", logo_bytes)}
```

Missing media is drawn as an "unavailable" tile and makes a screenshot incomplete.
Images, GIF and APNG animations, audio, video and Lottie stickers are shown. Files over
10 MiB, SVG and HTML files can be downloaded but aren't shown inline. Some audio and video
formats need codecs your PyAV build may lack; those then show as unavailable.

## Use Preview on a remote machine

Preview listens only on `127.0.0.1`. To use it from another computer, forward the port over
SSH with the same number on both ends. Fixing the port lets you set up the tunnel first:

```bash
ssh -N -L 8765:127.0.0.1:8765 user@remote-host
```

```python
async with env.preview(channel, viewers=[alice], port=8765) as preview:
    ...
```

Then open the session's URL on your computer. A port that's already in use raises
`SetupError` when the session starts. Anyone who can use the tunnel can open the page, so
keep it private.

## How close to Discord it looks

<a id="one-fixture-a-family-or-the-private-batch"></a>

Preview aims to look like Discord, not to match it pixel for pixel. It uses the open Noto
fonts instead of Discord's fonts, and its spacing, line wrapping and multi-image layouts can
differ. Use it to check what a message contains and how it's arranged, and to click
through flows. It doesn't show servers, other channels, voice or Discord's own screens.

## Migrating preview consumers to protocol 3

Code that reads snapshots or `window.simcordPreview` must check `protocolVersion == 3`.
The [upgrade guide](../upgrading.md#preview-snapshots-have-a-different-shape) lists what
changed, and the [protocol reference](../reference/preview-protocol.md) describes the
current format.
