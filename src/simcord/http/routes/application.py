"""Application/user-level routes: identity, application info, DM channels."""

from __future__ import annotations

from typing import Any

from ...backend import serializers
from .._inputs import nullable, snowflake, text
from .._limits import require_room
from .._paging import page
from ..router import RequestContext, route


@route("GET", "/users/@me")
def me(ctx: RequestContext) -> Any:
    return dict(serializers.user_payload(ctx.backend.bot_user))


@route("GET", "/users/{user_id}")
def get_user(ctx: RequestContext) -> Any:
    return dict(serializers.user_payload(ctx.backend.get_user(ctx.int_arg("user_id"))))


@route("PATCH", "/users/@me")
def edit_profile(ctx: RequestContext) -> Any:
    # The bot editing its own account (``Client.user.edit``) — in practice the
    # username. avatar/banner are CDN images simcord does not model, so they fail
    # loudly via ctx.fields rather than being silently dropped.
    backend = ctx.backend
    body = ctx.fields({"username": text})
    if "username" in body:
        backend.edit_bot_profile(body["username"])
    return dict(serializers.user_payload(backend.bot_user))


@route("GET", "/users/@me/guilds")
def get_guilds(ctx: RequestContext) -> Any:
    # ``Client.fetch_guilds`` pages with ``before``/``after`` cursors over an
    # ascending-by-id list (its default after-strategy walks ``data[-1]`` upward,
    # the before-strategy walks ``data[0]`` downward — both consume ascending
    # order). simcord worlds are small, so one batch usually returns them all.
    backend = ctx.backend
    guilds, _ = page(
        backend.guilds.values(),
        ctx.query.get("limit", 200),
        key=lambda g: g.id,
        before=ctx.query.get("before"),
        after=ctx.query.get("after"),
    )
    with_counts = ctx.query.get("with_counts", False)
    return [dict(serializers.guild_payload(backend, g, with_counts=with_counts)) for g in guilds]


@route("DELETE", "/users/@me/guilds/{guild_id}")
def leave_guild(ctx: RequestContext) -> Any:
    ctx.backend.remove_guild(ctx.int_arg("guild_id"))


@route("GET", "/oauth2/applications/@me")
def application_info(ctx: RequestContext) -> Any:
    backend = ctx.backend
    bot = dict(serializers.user_payload(backend.bot_user))
    return {
        "id": str(backend.application_id),
        "name": backend.bot_user.name,
        "icon": None,
        "description": "",
        "summary": "",
        "bot_public": True,
        "bot_require_code_grant": False,
        "verify_key": "0" * 64,
        "owner": bot,
        "flags": 0,
        "team": None,
        "bot": bot,
    }


@route("GET", "/applications/{application_id}/emojis")
def list_application_emojis(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    backend = ctx.backend
    return {
        "items": [serializers.guild_emoji_payload(backend, e) for e in backend.application_emojis.values()]
    }


@route("POST", "/applications/{application_id}/emojis")
def create_application_emoji(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    backend = ctx.backend
    # image (CDN bytes) is accepted and discarded.
    body = ctx.fields({"name": text}, required=("name",), ignore={"image": nullable(text)})
    require_room("application emojis", len(backend.application_emojis))
    emoji = backend.create_application_emoji(body["name"])
    return serializers.guild_emoji_payload(backend, emoji)


@route("GET", "/applications/{application_id}/emojis/{emoji_id}")
def get_application_emoji(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    backend = ctx.backend
    return serializers.guild_emoji_payload(backend, backend.get_application_emoji(ctx.int_arg("emoji_id")))


@route("PATCH", "/applications/{application_id}/emojis/{emoji_id}")
def edit_application_emoji(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    backend = ctx.backend
    emoji = backend.edit_application_emoji(ctx.int_arg("emoji_id"), ctx.fields({"name": text}).get("name"))
    return serializers.guild_emoji_payload(backend, emoji)


@route("DELETE", "/applications/{application_id}/emojis/{emoji_id}")
def delete_application_emoji(ctx: RequestContext) -> Any:
    ctx.require_own_application()
    ctx.backend.delete_application_emoji(ctx.int_arg("emoji_id"))


@route("POST", "/users/@me/channels")
def create_dm(ctx: RequestContext) -> Any:
    # Real Discord happily opens the DM channel even for a bot recipient; the
    # 50007 only surfaces when a message is actually sent (see send_message).
    recipient_id = ctx.fields({"recipient_id": snowflake}, required=("recipient_id",))["recipient_id"]
    ctx.backend.get_user(recipient_id)
    channel = ctx.backend.get_dm_channel(recipient_id)
    return dict(serializers.channel_payload(ctx.backend, channel))
