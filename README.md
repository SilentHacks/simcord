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

<a href="https://simcord.readthedocs.io/en/latest/guides/preview/"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/simcord-showcase-poll-refresh.gif" width="600" alt="SimCord Preview in a browser: a bot's trip-planner message with images and buttons. A user picks a destination from a select menu, fills in a modal, gets a booking confirmation and votes in a poll."></a>

<sub>Preview runs the bot's real button, select and modal callbacks, offline. [How it works](https://simcord.readthedocs.io/en/latest/guides/preview/).</sub>

</div>

SimCord is a testing framework for [discord.py](https://github.com/Rapptz/discord.py) bots. It
runs your real, unchanged bot against an in-memory Discord inside your test process. Your
tests play the users: they type commands, run slash commands, click buttons and fill in
modals, then check what the bot did. With Preview, shown above, you can also
open the bot's messages in a local browser page and click through them yourself.

## Why SimCord?

Unit tests with mocks check your own logic, but the bugs that break bots are often in the
Discord layer: a permission the bot doesn't have, a slash command that was never synced, an interaction
answered twice, an embed over Discord's limits, a missing `message_content` intent. A mock
returns whatever you told it to, so it can't catch these. Testing by hand in a server
catches them, but it's slow, needs a token, and isn't repeatable.

SimCord replaces only discord.py's connection to Discord. discord.py's own parsers, cache,
command handling and views run as in production, and the simulated Discord answers the way
Discord does. So your tests fail for the reasons production would:

| Your bot | What happens in the test |
| --- | --- |
| Makes a request it lacks the permission for | discord.py raises `Forbidden` with Discord's code, `50013 Missing Permissions`. Roles, channel overwrites, role hierarchy and timeouts all count. |
| Never synced a slash command | Running it fails, as it would for a real user |
| Answers an interaction twice, or after 3 seconds | Discord's errors: `40060` and `10062` |
| Sends an embed or message over Discord's limits | `HTTPException` with code `50035` |
| Forgot the `message_content` intent | Prefix commands see empty messages and never run |
| Raises in a command or listener | The test fails, even if your error handler logged it |
| Uses something SimCord doesn't simulate | `RouteNotImplemented` naming the route, never a fake success |

Time is simulated as well: `await env.advance_time(180)` fires cooldowns, view timeouts and
task loops at once instead of waiting. When a test fails, its report includes a transcript of
every gateway event and REST call in order.

SimCord's permission and validation behaviour is checked against 184 scenarios recorded on
real Discord, and CI replays every one.

## A test takes a few lines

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

Alice runs `/hello`, Bob clicks the button on the bot's reply, and the test checks the
bot's answer. Each action returns once the bot has finished reacting, so there is no
`asyncio.sleep` anywhere.

## Install

```bash
python -m pip install "simcord[pytest]"
```

SimCord needs Python 3.11 or later and discord.py 2.7.1 or a later 2.x release. Set
`asyncio_mode = "auto"` in your pytest configuration.

## Get started

Build your bot in a function, then tell the pytest plugin how to build it in `conftest.py`:

```python
import pytest
from mybot import create_bot


@pytest.fixture
def simcord_bot():
    return create_bot()
```

Every test that asks for `simcord_env` gets a fresh bot, started and logged in against an
empty simulated Discord, and shut down afterwards. The
[quickstart](https://simcord.readthedocs.io/en/latest/quickstart/) builds the bot above and
shows what a failing test tells you.

## What you can test

| Area | Simulated users can |
| --- | --- |
| Messages and prefix commands | `send`, `edit`, `delete`, `typing` |
| Slash and context-menu commands | `slash`, `autocomplete`, `context_menu` |
| Buttons, selects and modals | `click`, `select`, `submit_modal` |
| Reactions and polls | `react`, `unreact`, `vote`, `remove_vote` |
| Voice and events | `join_voice`, `leave_voice`, `set_voice`, `subscribe_event` |
| DMs | `send_dm` |

Threads, intents, moderation, audit logs, AutoMod, premium features and sharded bots are
simulated too: 145 REST routes in all. The
[coverage page](https://simcord.readthedocs.io/en/latest/parity-matrix/) lists them.

To find permission bugs across a whole suite, `pytest --simcord-sweep` reruns each passing
test with each permission it used taken away from the bot, and reports every place the bot
then raises an error or hangs.

## Preview

Install `simcord[preview]` to open the bot's messages in a local page that looks like
Discord, and click them with the bot's real callbacks. `simcord[screenshot]` adds PNG
screenshots. Nothing connects to Discord. See the
[Preview guide](https://simcord.readthedocs.io/en/latest/guides/preview/).

<table>
<tr>
<td align="center" width="33%"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/embeds.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/embeds.png" width="260" alt="Rich embed with Markdown, inline fields, thumbnail, image and timestamped footer"></a><br><sub>Embeds</sub></td>
<td align="center" width="33%"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/buttons.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/buttons.png" width="260" alt="Primary, secondary, success, danger, link, disabled and emoji buttons"></a><br><sub>Buttons</sub></td>
<td align="center" width="33%"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/selects.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/selects.png" width="260" alt="Open select menu with emoji, descriptions and a selected option"></a><br><sub>Select menus</sub></td>
</tr>
<tr>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/modals.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/modals.png" width="260" alt="Feedback modal with filled-in name and comment inputs, Cancel and Submit buttons"></a><br><sub>Modals</sub></td>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/slash-commands.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/slash-commands.png" width="260" alt="Slash-command picker listing the bot's commands and descriptions above the message box"></a><br><sub>The slash command picker</sub></td>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/layouts.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/layouts.png" width="260" alt="Components V2 container with an accent colour, heading, separator, section and accessory buttons"></a><br><sub>Components V2 layouts</sub></td>
</tr>
<tr>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/polls.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/polls.png" width="260" alt="Three-answer poll with emoji, vote counts, percentages and result bars"></a><br><sub>Polls</sub></td>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/markdown.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/markdown.png" width="260" alt="Formatted message with a mention, a link, a hidden spoiler, a quote and highlighted Python code"></a><br><sub>Markdown, mentions and code</sub></td>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/entities.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/entities.png" width="260" alt="User, role, mentionable and text-channel select menus"></a><br><sub>User, role and channel selects</sub></td>
</tr>
<tr>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/attachments.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/attachments.png" width="260" alt="Inline image and a text attachment with preview and download controls"></a><br><sub>Images and files</sub></td>
<td align="center"><a href="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/replies.png"><img src="https://raw.githubusercontent.com/SilentHacks/simcord/master/docs/assets/preview/replies.png" width="260" alt="A reply to a bot message, with checkmark and celebration reactions"></a><br><sub>Replies and reactions</sub></td>
<td></td>
</tr>
</table>

## AI coding agents

A coding agent that changes your bot can check its work with SimCord: it drives the real
bot as a user, offline, instead of writing mocks that agree with whatever it assumed, and
it never needs a token. The
[AI coding agents guide](https://simcord.readthedocs.io/en/latest/guides/ai-coding-agents/)
has instructions to paste into `AGENTS.md` or `CLAUDE.md`.

## Documentation

- [Quickstart](https://simcord.readthedocs.io/en/latest/quickstart/) and
  [how SimCord works](https://simcord.readthedocs.io/en/latest/concepts/)
- [Guides](https://simcord.readthedocs.io/en/latest/guides/testing-slash-commands/) for each
  feature, and [recipes](https://simcord.readthedocs.io/en/latest/cookbook/)
- [Mocks or simulation](https://simcord.readthedocs.io/en/latest/guides/mocks-vs-simulation/):
  when each kind of test is the right one
- [Why a test failed](https://simcord.readthedocs.io/en/latest/guides/diagnostics/)
- [API reference](https://simcord.readthedocs.io/en/latest/api/) and
  [FAQ](https://simcord.readthedocs.io/en/latest/faq/)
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
