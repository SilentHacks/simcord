---
title: "Installation"
description: "Install SimCord, the discord.py testing framework, with optional pytest, local preview, and screenshot extras."
---

# Installation

SimCord needs Python 3.11 or newer and discord.py 2.7.1 or a later 2.x release. Most
projects want the `pytest` extra, which adds pytest, pytest-asyncio and the SimCord
fixtures:

=== "uv"

    ```bash
    uv add --dev "simcord[pytest]"
    ```

=== "Poetry"

    ```bash
    poetry add --group dev "simcord[pytest]"
    ```

=== "pip"

    ```bash
    pip install "simcord[pytest]"
    ```

The fixtures register themselves; you don't need to enable a plugin. Your async tests do
need pytest-asyncio's auto mode, so add this to `pyproject.toml`:

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
```

Without it, each `async def` test needs `@pytest.mark.asyncio`, and recent pytest
versions fail any async test that lacks it.

## Extras

| Extra | Adds | Use it for |
| --- | --- | --- |
| none | discord.py and Sorted Containers | Driving SimCord yourself with [`simcord.run`](guides/fixtures.md#without-pytest), under any test runner |
| `pytest` | pytest, pytest-asyncio, jsonschema | The `simcord_env` fixture |
| `preview` | aiohttp, Pillow and the Markdown renderer | Seeing your bot's messages in a local browser ([Preview](guides/preview.md)) |
| `screenshot` | everything in `preview`, plus Playwright | Saving PNG screenshots of those messages |

For screenshots, also download the browser once:

```bash
playwright install --with-deps chromium
```

`--with-deps` installs the system libraries Chromium needs; leave it out if they are
already installed. If a preview or screenshot dependency is missing, SimCord tells you
what to install when you use the feature. `import simcord` never loads them.

## Check the install

```bash
python -c "import simcord; print(simcord.__version__)"
```

On import, SimCord checks that every part of discord.py it relies on is present. If a
discord.py release has changed one of them, the import fails with a message naming it,
instead of tests misbehaving later. The discord.py versions each SimCord release supports
are listed in [Versioning and support](stability.md#supported-discordpy-versions).

Next: [write your first test](quickstart.md).
