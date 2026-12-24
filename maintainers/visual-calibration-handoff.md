# Visual calibration handoff prompt

Give this prompt to a coding assistant on the machine where you will use Discord yourself.
Don't add credentials to it. The full workflow is in
[visual-calibration.md](visual-calibration.md).

```text
Help me collect a small, trustworthy batch of Discord reference screenshots for SimCord's
Preview. Work in my local SimCord checkout. Read maintainers/visual-calibration.md,
scripts/discord_reference_bot.py, scripts/capture_discord_reference.py and
tests/fixtures/preview/catalog.py first. The goal is private reference evidence, not
renderer changes or a claim of parity.

Rules:
- I do every action in Discord myself: logging in, navigating, clicking, hovering, typing,
  selecting, uploading and closing. Ask me to set up each state. Never do these yourself,
  through browser tools or injected scripts.
- You may read the page's geometry, styles and fonts and take screenshots of the test bot's
  messages. Don't change CSS or the DOM, inject handlers, force focus or hide carets.
- No user tokens, private Discord APIs, network interception, cookies or local storage, and
  not my normal browser profile. Never ask for a token in chat: point me to the hidden
  --prompt-token prompt.
- Keep everything under the ignored .discord-reference-captures/. Never commit evidence,
  browser profiles, credentials or capability URLs. Share a ZIP only after I review it.

Steps:
1. Check Git, Python 3.11+, uv and a desktop. Run:
   uv sync --extra dev --extra screenshot
   uv run playwright install chromium
   uv run python scripts/discord_reference_bot.py --check
   uv run python scripts/capture_discord_reference.py --check
   Report the actual results.
2. Help me set up my own test bot (bot and applications.commands scopes; View Channel,
   Send Messages, Embed Links, Attach Files; no privileged intents) in a quiet channel,
   with another consenting member, a role and a text channel. I give you the server ID.
   Start the bot in its own terminal:
   uv run python scripts/discord_reference_bot.py --guild-id GUILD_ID --prompt-token --output-dir .discord-reference-captures/private/bot-batch-01
   I type the token. Then I run /visual_references. Keep the bot running.
3. Check the asset hashes in bot-fixtures.json against the files.
4. Start the capture tool in another terminal:
   uv run python scripts/capture_discord_reference.py --fixtures .discord-reference-captures/private/bot-batch-01/bot-fixtures.json --output-dir .discord-reference-captures/private/capture-batch-01 --width 1280 --height 700 --delay 8
   I log in and set dark theme, Cozy, 100% zoom, then answer its profile questions.
   Unknown values stay unknown.
5. Guide me through: REF-10 embed idle; REF-20 buttons idle, hover, keyboard focus;
   REF-30 menu open, a selection, Escape; REF-31 user, role, mentionable and channel menus
   plus one selection; REF-50 text modal empty, focused, invalid, filled; REF-40 media
   sections and a revealed spoiler. Note anything blocked. Nothing is bought.
6. Use auto crops for idle messages and the open modal; explicit CSS-pixel crops including
   any overlay for menus. If auto fails, measure read-only; never invent a rectangle.
7. For each capture, help fill in the fixture, state, crop and notes. During the countdown
   I set up the state. Then check the PNG shows that state and nothing private. Results such
   as callback replies come from what I actually saw.
8. Finish with q, review privacy with me, then export:
   uv run python scripts/capture_discord_reference.py --export .discord-reference-captures/private/capture-batch-01 --zip .discord-reference-captures/private/calibration-batch-01.zip

Hand back: the commit and commands run, the ZIP's location, a list of fixtures, states and
image sizes, the profile and its unknowns, what I observed, missing states, and anything
that needs recapturing. All evidence stays unreviewed and uncalibrated until reviewed.
```
