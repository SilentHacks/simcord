<div align="center">

<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/simcord-transparent.webp" width="48" height="48" alt="" style="vertical-align: middle;"> <h1 style="display: inline-block; margin: 0; vertical-align: middle;">SimCord</h1>

**Test your discord.py bot against a simulated Discord. No network, no token, no test server.**

[![CI](https://github.com/SilentHacks/simcord/actions/workflows/ci.yml/badge.svg)](https://github.com/SilentHacks/simcord/actions/workflows/ci.yml)
[![Docs](https://app.readthedocs.org/projects/simcord/badge/?version=latest)](https://simcord.readthedocs.io/en/latest/)
[![PyPI](https://img.shields.io/pypi/v/simcord)](https://pypi.org/project/simcord/)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://pypi.org/project/simcord/)
[![discord.py](https://img.shields.io/badge/discord.py-2.7%2B-5865F2)](https://github.com/Rapptz/discord.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/SilentHacks/simcord/blob/master/LICENSE)

[Documentation](https://simcord.readthedocs.io/en/latest/) | [Quickstart](https://simcord.readthedocs.io/en/latest/quickstart/) | [Discord coverage](https://simcord.readthedocs.io/en/latest/parity-matrix/) | [Upgrading](https://simcord.readthedocs.io/en/latest/upgrading/) | [Contributing](https://github.com/SilentHacks/simcord/blob/master/CONTRIBUTING.md)

</div>

---

SimCord runs your real, unchanged bot against an in-memory Discord. Simulated users send
messages, run slash commands, click buttons and fill in modals, and your test checks what the
bot did. Everything runs in your test process.

```python
async def test_ping(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!ping")

    assert channel.last_message.content == "Pong!"
```

discord.py's own parsers, cache, command handling and views run as in production. Only the
connection to Discord is replaced. So the test also catches what breaks bots in practice:
a missing permission, a command that was never synced, an interaction answered twice, an
embed over Discord's limits.

## Install

```bash
python -m pip install "simcord[pytest]"
```

SimCord needs Python 3.11 or later and discord.py 2.7.1 or a later 2.x release. Set
`asyncio_mode = "auto"` in your pytest configuration.

## Get started

Build your bot in a function, then tell the pytest plugin how to build it:

```python
import pytest
from mybot import create_bot


@pytest.fixture
def simcord_bot():
    return create_bot()
```

Each test that asks for `simcord_env` gets the bot started and logged in, and shut down
afterwards. A test arranges the world with builders, acts as a user, and checks the result:

```python
async def test_wave_button(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    bob = guild.add_member(simcord_env.create_user("bob"))

    greeting = await alice.slash(channel, "hello", name="Bob")
    clicked = await bob.click(greeting.response.message, label="Wave back")

    assert clicked.response.content == "bob waves back!"
```

The [quickstart](https://simcord.readthedocs.io/en/latest/quickstart/) walks through this
bot and what a failing test shows you.

## What you can test

| Area | Simulated users can |
| --- | --- |
| Messages and prefix commands | `send`, `edit`, `delete`, `typing` |
| Slash and context-menu commands | `slash`, `autocomplete`, `context_menu` |
| Buttons, selects and modals | `click`, `select`, `submit_modal` |
| Reactions and polls | `react`, `unreact`, `vote`, `remove_vote` |
| Voice and events | `join_voice`, `leave_voice`, `set_voice`, `subscribe_event` |
| DMs | `send_dm` |

Permissions, role hierarchy, threads, intents, moderation, audit logs, premium features and
sharded bots are simulated too. Move the simulated clock with `env.advance_time(...)` to fire
cooldowns, view timeouts and loops without waiting. When a test fails, its report includes a
transcript of every event and request. When the bot uses something SimCord doesn't simulate,
it gets `RouteNotImplemented` instead of a fake answer. The
[coverage page](https://simcord.readthedocs.io/en/latest/parity-matrix/) lists what's simulated.

## Preview

[![SimCord Preview showing Components V2, embeds, buttons, a modal and a poll](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/simcord-showcase-poll-refresh.gif)](https://simcord.readthedocs.io/en/latest/guides/preview/)

Install `simcord[preview]` to open the bot's messages in a local browser page and click
through them with the bot's real callbacks, offline. `simcord[screenshot]` adds PNG
screenshots. See the [Preview guide](https://simcord.readthedocs.io/en/latest/guides/preview/).

| Shows | Screenshot |
| --- | --- |
| Buttons: styles, links, emoji and disabled states | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/buttons.png" width="420" alt="Primary, secondary, success, danger, link, disabled and emoji buttons">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/buttons.png) |
| Embeds: author, fields, thumbnail, image and footer | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/embeds.png" width="420" alt="Rich embed with Markdown, inline fields, thumbnail, image and timestamped footer">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/embeds.png) |
| Select menus: options, descriptions, emoji and multiple choice | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/selects.png" width="420" alt="Open destination select with emoji, descriptions and a selected option">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/selects.png) |
| User, role, mentionable and channel selects | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/entities.png" width="420" alt="User, role, mentionable and text-channel select controls">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/entities.png) |
| The slash command picker | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/slash-commands.png" width="420" alt="Open slash-command picker showing available commands, descriptions and the channel composer">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/slash-commands.png) |
| Modals with short and paragraph inputs | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/modals.png" width="420" alt="Feedback modal with populated name and comment inputs, Cancel and Submit buttons">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/modals.png) |
| Markdown, mentions, spoilers and code | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/markdown.png" width="420" alt="Formatted message with mention, link, concealed spoiler, quote and highlighted Python code">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/markdown.png) |
| Images and files | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/attachments.png" width="420" alt="Inline image and text attachment with preview and download controls">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/attachments.png) |
| Components V2: containers, sections and separators | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/layouts.png" width="420" alt="Accented component container with heading, separator, section and accessory buttons">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/layouts.png) |
| Polls: answers, votes and results | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/polls.png" width="420" alt="Three-answer poll with emoji, vote counts, percentages and result bars">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/polls.png) |
| Replies and reactions | [<img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/replies.png" width="420" alt="Reply to a bot message with checkmark and celebration reactions">](https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/replies.png) |

## AI coding agents

Ask a coding agent to test the bot with SimCord instead of inventing mocks: drive the real
bot as a user, keep the test offline and never use a token. The
[AI coding agents guide](https://simcord.readthedocs.io/en/latest/guides/ai-coding-agents/)
has instructions to paste into your project.

## Documentation

- [Quickstart](https://simcord.readthedocs.io/en/latest/quickstart/) and
  [how SimCord works](https://simcord.readthedocs.io/en/latest/concepts/)
- [Guides](https://simcord.readthedocs.io/en/latest/guides/testing-slash-commands/) for each
  feature, and [recipes](https://simcord.readthedocs.io/en/latest/cookbook/)
- [Why a test failed](https://simcord.readthedocs.io/en/latest/guides/diagnostics/)
- [API reference](https://simcord.readthedocs.io/en/latest/api/)
- [Upgrading](https://simcord.readthedocs.io/en/latest/upgrading/) and the
  [changelog](https://github.com/SilentHacks/simcord/blob/master/CHANGELOG.md)
- [An example bot](https://github.com/SilentHacks/simcord/tree/master/examples) with its tests

## Contributing

See [CONTRIBUTING.md](https://github.com/SilentHacks/simcord/blob/master/CONTRIBUTING.md). A
failing test is the best bug report. If your bot needs something SimCord doesn't simulate yet,
open a [parity gap issue](https://github.com/SilentHacks/simcord/issues/new?template=parity-gap.md).

## License

[MIT](https://github.com/SilentHacks/simcord/blob/master/LICENSE). Unofficial; not affiliated
with Discord Inc. or the discord.py project.
