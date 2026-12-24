"""Following an announcement channel, and what its followers get when a message is published."""

import datetime
import io

import discord
import pytest

from fixtures.sample_bot import create_bot
from simcord.http.router import UnsupportedField


@pytest.fixture
async def followed(env, channel):
    """An announcement channel in another server that ``channel`` follows."""
    other = env.create_guild("Bakery")
    news = other.create_news_channel("news")
    await env.settle()
    source = env.bot.get_channel(news.id)
    await source.follow(destination=env.bot.get_channel(channel.id))
    await env.settle()
    return source


async def _follower(env):
    (webhook,) = await env.bot.get_guild(env.guild.id).webhooks()
    return webhook


async def _refused(call, status, code):
    with pytest.raises(discord.HTTPException) as caught:
        await call
    assert (caught.value.status, caught.value.code) == (status, code)


async def test_following_installs_a_channel_follower_webhook(env, channel, followed):
    webhook = await _follower(env)
    assert webhook.type is discord.WebhookType.channel_follower
    assert (webhook.name, webhook.channel_id, webhook.user) == ("Bakery", channel.id, env.bot.user)
    assert (webhook.source_guild.id, webhook.source_guild.name) == (followed.guild.id, "Bakery")
    assert (webhook.source_channel.id, webhook.source_channel.name) == (followed.id, "news")
    # Only Discord posts through it.
    assert webhook.token is None


async def test_following_posts_a_notice(env, channel, followed):
    (notice,) = channel.history()
    assert notice.type is discord.MessageType.channel_follow_add
    assert "has added Bakery to this channel" in notice.system_content
    reference = notice.reference
    assert (reference.guild_id, reference.channel_id, reference.message_id) == (
        followed.guild.id,
        followed.id,
        None,
    )


async def test_publishing_reaches_the_followers(env, channel, followed):
    embed = discord.Embed(title="Opening hours")
    file = discord.File(io.BytesIO(b"menu"), "menu.txt")
    message = await followed.send("update", embed=embed, file=file)
    assert len(channel.history()) == 1  # nothing arrives before it is published
    await message.publish()
    await env.settle()

    copy = channel.last_message
    assert (copy.content, copy.embeds, copy.attachments[0].filename) == ("update", [embed], "menu.txt")
    assert copy.flags.is_crossposted
    assert not copy.flags.crossposted
    assert copy.type is discord.MessageType.default
    assert copy.webhook_id == copy.author.id == (await _follower(env)).id
    assert (copy.author.name, copy.author.bot) == ("Bakery", True)
    reference = copy.reference
    assert (reference.guild_id, reference.channel_id, reference.message_id) == (
        followed.guild.id,
        followed.id,
        message.id,
    )


async def test_every_follower_gets_one_copy_and_only_once(env, channel, followed):
    second = env.guild.create_text_channel("second")
    unrelated = env.guild.create_text_channel("unrelated")
    await env.settle()
    await followed.follow(destination=env.bot.get_channel(second.id))
    message = await followed.send("update")
    await message.publish()
    await _refused(message.publish(), 400, 40033)
    await env.settle()
    for follower in (channel, second):
        assert [m.content for m in follower.history() if m.flags.is_crossposted] == ["update"]
    assert unrelated.history() == []


async def test_a_published_mention_pings_nobody(env, channel, followed, alice):
    message = await followed.send(f"@everyone {alice.mention}")
    await message.publish()
    await env.settle()
    stored = env.backend.get_message(channel.id, channel.last_message.id)
    assert (stored.ping_user_ids, stored.mention_everyone) == ([], False)


async def test_a_copy_is_independent_of_the_original(env, channel, followed):
    message = await followed.send("update")
    await message.publish()
    await message.edit(content="corrected")
    await message.delete()
    await env.settle()
    assert channel.last_message.content == "update"


async def test_deleting_the_webhook_stops_the_copies(env, channel, followed):
    await (await _follower(env)).delete()
    await (await followed.send("update")).publish()
    await env.settle()
    assert len(channel.history()) == 1


async def test_a_moved_webhook_delivers_to_its_new_channel(env, channel, followed):
    second = env.guild.create_text_channel("second")
    voice = env.guild.create_voice_channel("voice")
    await env.settle()
    webhook = await _follower(env)
    await _refused(webhook.edit(channel=env.bot.get_channel(voice.id)), 400, 50024)
    await webhook.edit(channel=env.bot.get_channel(second.id))
    await (await followed.send("update")).publish()
    await env.settle()
    assert [m.content for m in second.history()] == ["update"]
    assert len(channel.history()) == 1


async def test_the_webhook_outlives_the_channel_it_follows(env, channel, followed):
    await followed.delete()
    await env.settle()
    webhook = await _follower(env)
    assert webhook.type is discord.WebhookType.channel_follower
    assert (webhook.source_guild, webhook.source_channel) == (None, None)
    assert channel.history()[0].reference.channel_id == followed.id


async def test_the_webhook_hides_a_server_the_bot_has_left(env, channel, followed):
    await followed.guild.leave()
    await env.settle()
    webhook = await _follower(env)
    assert (webhook.source_guild, webhook.source_channel) == (None, None)


async def test_following_survives_a_restart(env, channel, followed):
    await env.restart_bot(create_bot())
    message = await env.bot.get_channel(followed.id).send("update")
    await message.publish()
    await env.settle()
    assert channel.last_message.content == "update"


async def test_only_text_and_announcement_channels_can_follow(env, followed):
    voice = env.guild.create_voice_channel("voice")
    await env.settle()
    before = len(env.backend.webhooks)
    await _refused(env.bot.http.follow_webhook(followed.id, voice.id), 400, 50024)
    assert len(env.backend.webhooks) == before


async def test_system_messages_cannot_be_published(env, followed):
    message = await followed.send("update")
    await message.pin()
    await env.settle()
    (notice,) = [m async for m in followed.history(limit=1)]
    assert notice.type is discord.MessageType.pins_add
    await _refused(notice.publish(), 403, 50021)


async def test_publishing_a_poll_to_followers_is_a_loud_gap(env, channel, followed):
    poll = discord.Poll("Lunch?", datetime.timedelta(hours=1))
    poll.add_answer(text="Soup")
    message = await followed.send(poll=poll)
    with pytest.raises(UnsupportedField, match="poll"):
        await message.publish()
    assert not env.backend.get_message(followed.id, message.id).flags & env.backend.CROSSPOSTED_FLAG
    assert len(channel.history()) == 1


async def test_using_a_button_on_a_copy_is_a_loud_gap(env, channel, followed, alice):
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="Join", custom_id="join"))
    await (await followed.send("update", view=view)).publish()
    await env.settle()
    with pytest.raises(NotImplementedError, match="published copy"):
        await alice.click(channel.last_message, custom_id="join")


async def test_following_needs_manage_webhooks_in_the_following_channel(env, followed):
    bot = env.bot.get_guild(env.guild.id).me
    private = env.guild.create_text_channel(
        "private", overwrites={bot: discord.PermissionOverwrite(manage_webhooks=False)}
    )
    await env.settle()
    for role in list(env.backend.guilds[env.guild.id].roles.values()):
        role.permissions &= ~discord.Permissions(administrator=True).value
    await _refused(env.bot.http.follow_webhook(followed.id, private.id), 403, 50013)
    assert len(env.backend.webhooks) == 1


async def test_the_preview_shows_neither_as_a_reply(env, channel, alice):
    source = env.bot.get_channel(env.guild.create_news_channel("news").id)
    await source.follow(destination=env.bot.get_channel(channel.id))
    await (await source.send("update")).publish()
    await env.settle()
    notice, copy = channel.history()
    async with env.preview(channel, layout="channel", viewers=[alice]) as preview:
        messages = preview._page_payload(preview._python)["messages"]
    for message in (notice, copy):
        assert messages[str(message.id)]["reply"] == {"state": "unavailable"}
    assert messages[str(notice.id)]["system"]["text"] == f"has added {env.guild.name} to this channel."
