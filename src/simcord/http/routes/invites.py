"""Invite routes: create/list on a channel, list on a guild, fetch/delete by code."""

from __future__ import annotations

from functools import partial
from typing import Any

from ...backend import serializers
from ...enums import AuditLogAction
from .._inputs import boolean, integer
from .._limits import require_room
from ..router import RequestContext, route


@route("POST", "/channels/{channel_id}/invites")
def create_invite(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = ctx.require_channel_permissions(ctx.int_arg("channel_id"), "create_instant_invite")
    # discord.py always sends ``unique``; we always mint a unique code, so it is
    # accepted and discarded. target_type/target_*/flags are unmodelled and so
    # fail loudly rather than being silently dropped.
    body = ctx.fields(
        {
            "max_uses": partial(integer, minimum=0, maximum=100),
            "max_age": partial(integer, minimum=0, maximum=604800),
            "temporary": boolean,
        },
        ignore={"unique": boolean},
    )
    backend.expire_due_invites()
    require_room("invites", sum(i.guild_id == channel.guild_id for i in backend.invites.values()))
    invite = backend.create_invite(
        channel.id,
        backend.bot_user.id,
        max_uses=body.get("max_uses", 0),
        max_age=body.get("max_age", 86400),
        temporary=body.get("temporary", False),
    )
    # Discord leaves an invite entry's target null: its code is in the changes.
    ctx.audit(invite.guild_id, AuditLogAction.INVITE_CREATE, after=backend.audit_fields(invite))
    return serializers.invite_payload(backend, invite)


@route("GET", "/channels/{channel_id}/invites")
def channel_invites(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = ctx.require_channel_permissions(ctx.int_arg("channel_id"), "manage_channels")
    backend.expire_due_invites()
    return [
        serializers.invite_payload(backend, inv)
        for inv in backend.invites.values()
        if inv.channel_id == channel.id
    ]


@route("GET", "/guilds/{guild_id}/invites")
def guild_invites(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    ctx.require_guild_permissions(guild_id, "manage_guild", "view_audit_log", any_of=True)
    backend.expire_due_invites()
    with_metadata = backend.has_permission_flags(guild_id, backend.bot_user.id, None, "manage_guild")
    return [
        serializers.invite_payload(backend, inv, with_metadata=with_metadata)
        for inv in backend.invites.values()
        if inv.guild_id == guild_id
    ]


@route("GET", "/invites/{code}")
def get_invite(ctx: RequestContext) -> Any:
    return serializers.invite_payload(
        ctx.backend,
        ctx.backend.get_invite(ctx.args["code"]),
        with_counts=ctx.query.get("with_counts", False),
    )


@route("DELETE", "/invites/{code}")
def delete_invite(ctx: RequestContext) -> Any:
    backend = ctx.backend
    invite = backend.get_invite(ctx.args["code"])
    if not backend.has_permission_flags(invite.guild_id, backend.bot_user.id, None, "manage_guild"):
        ctx.require_channel_permissions(invite.channel_id, "manage_channels")
    backend.delete_invite(invite.code)
    ctx.audit(invite.guild_id, AuditLogAction.INVITE_DELETE, before=backend.audit_fields(invite))
    return serializers.invite_payload(backend, invite, with_inviter=False)
