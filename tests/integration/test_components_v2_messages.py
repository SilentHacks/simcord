import io

import discord
import pytest

import simcord
from simcord.http import router


async def test_layout_view_round_trips_through_discord_models(env, channel):
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.TextDisplay("hello <@123>"))

    message = await env.bot.get_channel(channel.id).send(view=view)
    await env.settle()

    assert message.content == ""
    assert message.flags.components_v2
    assert message.components[0].content == "hello <@123>"
    assert message.components[0].id == 1


async def test_v2_flag_assigns_ids_to_action_row_only_layout(env, channel):
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.ActionRow(discord.ui.Button(label="Go", custom_id="go", id=0), id=0))

    message = await env.bot.get_channel(channel.id).send(view=view)

    assert message.components[0].id == 1
    assert message.components[0].children[0].id == 2


async def test_component_assertions_match_real_message(env, channel):
    view = discord.ui.LayoutView()
    row = discord.ui.ActionRow(discord.ui.Button(label="Go", custom_id="go"))
    view.add_item(discord.ui.Container(discord.ui.TextDisplay("status"), row))

    message = await env.bot.get_channel(channel.id).send(view=view)

    simcord.assert_message(message, component_text="status", component_custom_id="go")


def test_invalid_v2_edit_does_not_mutate_message(env, channel):
    message = env.backend.create_message(channel.id, env.backend.bot_user.id, "keep")

    with pytest.raises(simcord.BackendError) as caught:
        router.dispatch(
            env.backend,
            "PATCH",
            f"/channels/{channel.id}/messages/{message.id}",
            json={"content": "keep", "components": [{"type": 10, "content": "v2"}], "flags": 32768},
        )

    assert caught.value.status == 400
    assert env.backend.get_message(channel.id, message.id).content == "keep"
    assert env.backend.get_message(channel.id, message.id).components == []


def test_incoming_webhook_component_rules(env, channel):
    webhook = env.backend.create_webhook(channel.id, "hook", env.guild.owner.id)
    path = f"/webhooks/{webhook.id}/{webhook.token}"
    link = [
        {"type": 1, "components": [{"type": 2, "style": 5, "label": "Docs", "url": "https://example.com"}]}
    ]
    v2_link = [
        {
            "type": 9,
            "components": [{"type": 10, "content": "status"}],
            "accessory": {"type": 2, "style": 5, "label": "Docs", "url": "https://example.com"},
        }
    ]
    interactive = [{"type": 1, "components": [{"type": 2, "style": 1, "label": "Go", "custom_id": "go"}]}]

    # Non-application webhooks strip components when with_components is omitted.
    ignored = router.dispatch(
        env.backend, "POST", path, json={"content": "plain", "components": link}, params={"wait": True}
    )
    assert ignored["content"] == "plain"
    assert ignored["components"] == []

    # Non-application webhooks allow non-interactive Link buttons (V1 and V2) with with_components=true.
    posted_link = router.dispatch(
        env.backend,
        "POST",
        path,
        json={"content": "links", "components": link},
        params={"wait": True, "with_components": "true"},
    )
    assert posted_link["components"][0]["components"][0]["style"] == 5

    posted_v2_link = router.dispatch(
        env.backend,
        "POST",
        path,
        json={"flags": 32768, "components": v2_link},
        params={"wait": True, "with_components": "true"},
    )
    assert posted_v2_link["components"][0]["accessory"]["style"] == 5

    # Non-application webhooks reject interactive components even with with_components=true.
    with pytest.raises(simcord.BackendError, match="not owned by an application"):
        router.dispatch(
            env.backend,
            "POST",
            path,
            json={"components": interactive},
            params={"with_components": True},
        )

    static = router.dispatch(
        env.backend,
        "POST",
        path,
        json={"flags": 32768, "components": [{"type": 10, "content": "status"}]},
        params={"with_components": "true", "wait": True},
    )
    assert static["components"][0]["content"] == "status"
    edit_path = f"{path}/messages/{static['id']}"
    ignored_edit = router.dispatch(env.backend, "PATCH", edit_path, json={"components": interactive})
    assert "components" not in ignored_edit
    assert env.backend.get_message(channel.id, int(static["id"])).components[0]["content"] == "status"

    with pytest.raises(simcord.BackendError, match="not owned by an application"):
        router.dispatch(
            env.backend,
            "PATCH",
            edit_path,
            json={"components": interactive},
            params={"with_components": "true"},
        )

    edited = router.dispatch(
        env.backend,
        "PATCH",
        edit_path,
        json={"components": [{"type": 10, "content": "updated"}]},
        params={"with_components": "true"},
    )
    assert edited["components"][0]["content"] == "updated"


async def test_application_owned_webhook_components_and_click(env, channel, alice):
    cached = env.bot.get_channel(channel.id)
    app_hook = await cached.create_webhook(name="AppHook")
    raw_hook = router.dispatch(env.backend, "GET", f"/webhooks/{app_hook.id}")
    assert raw_hook["application_id"] == str(env.bot.application_id)
    path = f"/webhooks/{app_hook.id}/{app_hook.token}"
    interactive = [
        {"type": 1, "components": [{"type": 2, "style": 1, "label": "Click", "custom_id": "wh_btn"}]}
    ]
    v2_interactive = [
        {
            "type": 9,
            "components": [{"type": 10, "content": "v2"}],
            "accessory": {"type": 2, "style": 1, "label": "Click V2", "custom_id": "wh_v2_btn"},
        }
    ]

    # Application-owned webhooks keep V1/V2 interactive components with or without with_components=true.
    posted = router.dispatch(
        env.backend, "POST", path, json={"content": "hello", "components": interactive}, params={"wait": True}
    )
    assert posted["components"][0]["components"][0]["custom_id"] == "wh_btn"
    patched = router.dispatch(
        env.backend,
        "PATCH",
        f"{path}/messages/{posted['id']}",
        json={"content": "edited", "components": interactive},
        params={"with_components": "true"},
    )
    assert patched["content"] == "edited"
    assert patched["components"][0]["components"][0]["custom_id"] == "wh_btn"
    # Editing keeps them without the flag too (policy: only sends were recorded that way).
    repatched = router.dispatch(
        env.backend, "PATCH", f"{path}/messages/{posted['id']}", json={"components": interactive}
    )
    assert repatched["components"][0]["components"][0]["custom_id"] == "wh_btn"
    assert {row["application_id"] for row in (posted, patched, repatched)} == {str(env.bot.application_id)}
    posted_v2 = router.dispatch(
        env.backend,
        "POST",
        path,
        json={"flags": 32768, "components": v2_interactive},
        params={"wait": True, "with_components": "true"},
    )
    assert posted_v2["components"][0]["accessory"]["custom_id"] == "wh_v2_btn"

    clicked: list[tuple[str, int | None]] = []

    @env.bot.event
    async def on_interaction(interaction: discord.Interaction) -> None:
        if interaction.type is discord.InteractionType.component and interaction.data:
            clicked.append((interaction.data["custom_id"], interaction.message.webhook_id))
            await interaction.response.send_message("acked", ephemeral=True)

    msg = await cached.fetch_message(int(posted["id"]))
    res = await alice.click(msg, custom_id="wh_btn")
    assert res.acknowledged
    assert clicked == [("wh_btn", app_hook.id)]
    assert msg.application_id == env.bot.application_id
    await app_hook.delete()
    assert (await cached.fetch_message(msg.id)).application_id == env.bot.application_id


async def test_test_created_and_follower_webhooks_have_no_application(env, channel):
    seen: list[discord.Message] = []

    @env.bot.listen()
    async def on_message(message: discord.Message) -> None:
        seen.append(message)

    handle = env.guild.create_webhook(channel, "CI")
    news = env.guild.create_news_channel("news")
    await env.bot.get_channel(news.id).follow(destination=env.bot.get_channel(channel.id))
    raw = await env.bot.http.channel_webhooks(channel.id)
    assert [row["application_id"] for row in raw] == [None, None]
    fetched = await env.bot.fetch_webhook(handle.id)
    assert fetched.user is not None and fetched.user.id == env.guild.owner.id

    await handle.send("built")
    notice, built = seen
    assert notice.type is discord.MessageType.channel_follow_add
    raw_message = await env.bot.http.get_message(channel.id, built.id)
    assert "application_id" not in raw_message
    assert built.application_id is None and built.webhook_id == handle.id


async def test_layout_media_attachment_resolves_and_reads(env, channel):
    view = discord.ui.LayoutView()
    view.add_item(
        discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://photo.png", description="photo"))
    )
    message = await env.bot.get_channel(channel.id).send(
        view=view, file=discord.File(io.BytesIO(b"png-bytes"), filename="photo.png")
    )
    await env.settle()

    item = message.components[0].items[0]
    assert item.media.url.startswith("https://cdn.simcord.invalid/")
    assert item.media.attachment_id == message.attachments[0].id
    assert await message.attachments[0].read() == b"png-bytes"


async def test_message_attachment_edits_retain_replace_and_validate_files(env, channel):
    message = await env.bot.get_channel(channel.id).send(
        file=discord.File(io.BytesIO(b"old"), filename="old.bin")
    )
    path = f"/channels/{channel.id}/messages/{message.id}"
    attachment_id = str(message.attachments[0].id)

    retained = router.dispatch(
        env.backend,
        "PATCH",
        path,
        json={"attachments": [{"id": attachment_id, "filename": "renamed.bin"}]},
    )
    assert retained["attachments"][0]["filename"] == "renamed.bin"

    for attachments, error in [
        ([None], "entries must be objects"),
        ([{"id": attachment_id}, {"id": attachment_id}], "duplicate id"),
        ([{"id": "missing"}], "unknown attachment id"),
        (None, None),
    ]:
        if error is None:
            cleared = router.dispatch(env.backend, "PATCH", path, json={"attachments": attachments})
            assert cleared["attachments"] == []
        else:
            with pytest.raises(simcord.BackendError, match=error):
                router.dispatch(env.backend, "PATCH", path, json={"attachments": attachments})

    upload = discord.File(io.BytesIO(b"new"), filename="new.bin")
    replaced = router.dispatch(
        env.backend,
        "PATCH",
        path,
        json={
            "attachments": [{"id": "0"}],
            "flags": 32768,
            "components": [{"type": 13, "file": {"url": "attachment://new.bin"}}],
        },
        files=[upload],
    )
    assert replaced["attachments"][0]["filename"] == "new.bin"
    assert replaced["components"][0]["file"]["attachment_id"] == replaced["attachments"][0]["id"]


def test_message_attachment_references_require_matching_uploads(env, channel):
    with pytest.raises(simcord.BackendError, match="has no uploaded file"):
        router.dispatch(
            env.backend,
            "POST",
            f"/channels/{channel.id}/messages",
            json={
                "flags": 32768,
                "components": [{"type": 13, "file": {"url": "attachment://missing.bin"}}],
            },
        )


def test_stickers_validate_count_availability_and_v2(env, channel):
    sticker = env.guild.create_sticker("wave")
    path = f"/channels/{channel.id}/messages"

    with pytest.raises(simcord.BackendError, match="3 or fewer"):
        router.dispatch(env.backend, "POST", path, json={"sticker_ids": [str(sticker.id)] * 4})

    sticker.available = False
    with pytest.raises(simcord.BackendError, match="unavailable"):
        router.dispatch(env.backend, "POST", path, json={"sticker_ids": [str(sticker.id)]})
    sticker.available = True

    before = len(env.backend.messages[channel.id])
    with pytest.raises(simcord.BackendError, match="cannot contain content, embeds, polls, or stickers"):
        router.dispatch(
            env.backend,
            "POST",
            path,
            json={
                "sticker_ids": [str(sticker.id)],
                "flags": 32768,
                "components": [{"type": 10, "content": "v2"}],
            },
        )
    assert len(env.backend.messages[channel.id]) == before
