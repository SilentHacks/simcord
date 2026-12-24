# SimCord examples

- `bot.py`: a small community bot. It has a prefix command (`!ping`), a daily reward with a
  cooldown (`!daily`), a slash command that needs a permission (`/ban`), a modal
  (`/feedback`), a panel whose button opens a modal and edits the message (`!panel`), a
  confirm button (`/purge`) and a persistent role menu.
- `conftest.py`: the `simcord_bot` fixture the pytest plugin uses.
- `test_bot.py`: one test per feature. Each arranges a world, acts as a user and checks what
  the bot did.
- `preview_example.py`: opens the panel in [Preview](https://simcord.readthedocs.io/en/latest/guides/preview/),
  clicks through to the modal, and takes a screenshot.
- `docs/`: the documentation's complete samples, as tests.

## Run them

```bash
python -m pip install "simcord[pytest]"
pytest examples
```

From a checkout, `uv run pytest examples`.

## Preview example

```bash
python -m pip install "simcord[screenshot]"
playwright install --with-deps chromium
python examples/preview_example.py
```

From a checkout: `uv sync --extra screenshot`, `uv run playwright install --with-deps chromium`,
then `uv run python examples/preview_example.py`.

It saves a PNG and prints the screenshot report as JSON. Check `complete` and `diagnostics`
in the report. With `--keep-open`, it keeps the page open for you to click around and prints
its URL to stderr. The URL gives access to the page, so don't share it.

## A gallery of every component

From a checkout:

```bash
uv sync --extra dev --extra screenshot
uv run python scripts/preview_dogfood.py --channel
uv run python scripts/preview_dogfood.py --dm   # the DM-only user select
```

Search **Messages** for `REF-` (one card per component family) or `DOG-` (stress cases).
`DOG-UI-01` walks through the text preview, image viewer and message box. The D01 to D12 and
U01 to U09 cards list their actions and expected results. **More → End preview session**
stops it.

More patterns are in the [recipes](https://simcord.readthedocs.io/en/latest/cookbook/).
