---
title: "How to test discord.py buttons, select menus and modals"
description: "Test discord.py buttons, select menus, modals, view timeouts, persistent views and Components V2 layouts with SimCord."
---

# Buttons, selects and modals

To test a discord.py button, select menu or modal, have a simulated member `click`,
`select` or `submit_modal` on the bot's message. Your bot's `View` and `Modal` callbacks run
through discord.py's own dispatch, and each method returns an
[`InteractionResult`](interactions.md#what-the-bot-sent) with the bot's answer.

## Click a button

`click(message, label=...)` or `click(message, custom_id=...)` presses a button. Here the
bot asks for confirmation and disables both buttons once one is pressed:

??? example "The view"

    ```python
    --8<-- "examples/docs/test_components.py:confirm-bot"
    ```

```python
--8<-- "examples/docs/test_components.py:confirm"
```

A user can only press what they could press in the Discord app. These raise `SetupError`:

- no button has that label or `custom_id`;
- the button is disabled;
- the message is ephemeral and belongs to someone else;
- the button is a link or premium button, which opens something instead of calling the bot.

## Pick from a select menu

`select(message, values, custom_id=...)` picks values. For a string select, pass option
values. For a user, role, channel or mentionable select, pass handles, and the bot gets
real `discord.Member`, `discord.Role` or channel objects:

```python
--8<-- "examples/docs/test_components.py:select"
```

Picking an option that doesn't exist, the wrong kind of handle, or more values than
`max_values` raises `SetupError`.

## Modals

When the bot opens a modal, `result.modal` holds it. `submit_modal(shown, values)` fills
it in and submits it, with values keyed by each input's `custom_id`:

```python
--8<-- "examples/docs/test_components.py:modal"
```

| Input | Value to pass |
| --- | --- |
| Text input, radio group | `str` |
| String select, checkbox group | a list of `str` |
| User, role, channel or mentionable select | a list of handles |
| Checkbox | `bool` |
| File upload | a `(filename, bytes)` tuple, or a list of them |

Required inputs, valid options and selection limits are checked before the bot sees the
submission. When a button opened the modal, the submit handler still has
`interaction.message`, and `interaction.response.edit_message()` updates that message.

## View timeouts

A `View(timeout=...)` calls `on_timeout` once the time passes. Move SimCord's clock
forward instead of waiting:

```python
--8<-- "examples/docs/test_components.py:timeout"
```

See [Time, cooldowns and tasks](time-control.md) for more on the clock.

## Persistent views and restarts

A persistent view has `timeout=None`, fixed `custom_id`s, and is registered with
`bot.add_view` in `setup_hook`. It should keep working after the bot restarts.
`env.restart_bot(new_bot)` disconnects the bot and connects a newly built one to the same
simulated Discord, with all its guilds and messages:

??? example "The view"

    ```python
    --8<-- "examples/docs/test_components.py:persistent-bot"
    ```

```python
--8<-- "examples/docs/test_components.py:restart"
```

Pass a newly built bot. Reusing the old one would run `setup_hook` a second time on the
same object. The clock carries on from where it was.

## Components V2 layouts

`discord.ui.LayoutView` works anywhere a view does: sending, editing, interaction replies
and webhooks. Text in a `TextDisplay` isn't message content, so check it with
`component_text=`:

```python
--8<-- "examples/docs/test_components.py:layout"
```

`assert_sent`, `assert_responded` and `assert_message` also accept `component_custom_id=`.
Discord's layout rules are enforced, and breaking one fails with 400 code 50035:

- at most 40 components, nested in the allowed ways;
- unique `custom_id`s of 1 to 100 characters;
- no `content`, embeds, polls or stickers on a V2 message, which must set the
  `components_v2` flag (discord.py does this for you);
- once set, the flag can't be removed by an edit.

Media gallery and file components keep remote URLs as given; SimCord doesn't download
them. `attachment://name` refers to a file uploaded in the same request.

A webhook the bot created accepts any component. Any other webhook ignores components
unless the request sets `with_components=true`, and even then accepts only non-interactive
ones, such as link buttons.

## Components in DMs

In a DM with the bot, act through the `UserHandle`. For a guild member, that is
`member.user`:

```python
opened = await alice.user.click(dm_message, custom_id="feedback:open")
submitted = await alice.user.submit_modal(opened, {"comment": "Great bot"})
```

The bot's callback gets `interaction.guild is None`. A `UserHandle` can't act on guild
messages, and a member can't act in the DM.

To see your components rendered in a browser, see [Preview](preview.md).
