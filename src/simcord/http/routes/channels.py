"""Channel routes: fetch/edit/delete, typing, overwrites, threads, webhooks."""

from __future__ import annotations

from collections.abc import Iterable
from functools import partial
from typing import Any

from ...backend import errors, serializers
from ...backend.access import channel_accessible
from ...backend.models import (
    AUTO_ARCHIVE_DURATIONS,
    PINNED_FLAG,
    Channel,
    Guild,
    Message,
    Overwrite,
    Webhook,
)
from ...backend.permissions import flag
from ...enums import VOICE_CHANNEL_TYPES, AuditLogAction, ChannelType, OverwriteType
from .._access import require_text_access
from .._helpers import message_response, prepare_bot_message
from .._inputs import array_of, boolean, int_choice, integer, length, nullable, object_value, snowflake, text
from .._limits import require_room
from .._paging import moment, page
from ..router import RequestContext, UnsupportedField, route


def _overwrite_type(value: Any, name: str) -> OverwriteType:
    return OverwriteType(integer(value, name, minimum=0, maximum=1))


_OVERWRITE_SCHEMA = {
    "id": snowflake,
    "type": _overwrite_type,
    "allow": snowflake,
    "deny": snowflake,
}

_FORUM_TAG_SCHEMA = {
    "id": nullable(snowflake),
    "name": text,
    "moderated": boolean,
    "emoji_id": nullable(snowflake),
    "emoji_name": nullable(text),
}


def _has_manage_roles_overwrite(guild: Guild, channel: Channel, user_id: int) -> bool:
    """Whether ``user_id`` is granted ``MANAGE_ROLES`` by an overwrite on ``channel``."""
    member = guild.members.get(user_id)
    if member is None:
        return False
    manage_roles = flag("manage_roles")
    by_target = {o.target_id: o for o in channel.overwrites}
    granted = False
    everyone = by_target.get(guild.id)
    if everyone is not None:
        if everyone.allow & manage_roles:
            granted = True
        elif everyone.deny & manage_roles:
            granted = False
    role_allow = role_deny = 0
    for role_id in member.role_ids:
        ov = by_target.get(role_id)
        if ov is not None and ov.type == OverwriteType.ROLE:
            role_allow |= ov.allow
            role_deny |= ov.deny
    if role_allow & manage_roles:
        granted = True
    elif role_deny & manage_roles:
        granted = False
    member_ov = by_target.get(user_id)
    if member_ov is not None and member_ov.type == OverwriteType.MEMBER:
        if member_ov.allow & manage_roles:
            granted = True
        elif member_ov.deny & manage_roles:
            granted = False
    return granted


def require_overwrite_authority(
    ctx: RequestContext,
    guild_id: int,
    *,
    channel: Channel | None = None,
    overwrites: Iterable[Overwrite] = (),
    replace_all: bool = False,
) -> None:
    """Shared Discord overwrite check for channel create, edit, put, and delete.

    - Editing/setting/deleting overwrites on an existing channel requires
      ``MANAGE_ROLES`` on that channel.
    - On an existing channel, a ``MANAGE_ROLES`` overwrite for the bot lifts the
      limits below.
    - Non-administrators cannot set ``MANAGE_ROLES`` inside channel overwrites.
    - Other bits must be held in the guild, or for an existing channel in its
      parent category.
    """
    backend = ctx.backend
    bot_id = backend.bot_user.id
    guild = backend.get_guild(guild_id)
    if channel is not None:
        ctx.require_channel_permissions(channel.id, "manage_roles")
    if guild.owner_id == bot_id:
        return
    guild_perms = backend.compute_permissions(guild_id, bot_id)
    if guild_perms & flag("administrator"):
        return
    if channel is None:
        requested = 0
        for ov in overwrites:
            requested |= ov.allow | ov.deny
    elif replace_all:
        old_map = {(o.target_id, o.type): o for o in channel.overwrites}
        new_map = {(o.target_id, o.type): o for o in overwrites}
        requested = 0
        for key in old_map.keys() | new_map.keys():
            old_ov = old_map.get(key)
            new_ov = new_map.get(key)
            old_allow = old_ov.allow if old_ov is not None else 0
            old_deny = old_ov.deny if old_ov is not None else 0
            new_allow = new_ov.allow if new_ov is not None else 0
            new_deny = new_ov.deny if new_ov is not None else 0
            requested |= (new_allow ^ old_allow) | (new_deny ^ old_deny)
    else:
        old_map = {(o.target_id, o.type): o for o in channel.overwrites}
        requested = 0
        for ov in overwrites:
            old_ov = old_map.get((ov.target_id, ov.type))
            old_allow = old_ov.allow if old_ov is not None else 0
            old_deny = old_ov.deny if old_ov is not None else 0
            requested |= (ov.allow ^ old_allow) | (ov.deny ^ old_deny)
    if not requested:
        return
    if channel is not None and _has_manage_roles_overwrite(guild, channel, bot_id):
        return
    if requested & flag("manage_roles"):
        raise errors.missing_permissions()
    held = guild_perms
    if channel is not None and channel.parent_id in backend.channels:
        held |= backend.compute_permissions(guild_id, bot_id, channel.parent_id)
    if requested & ~held:
        raise errors.missing_permissions()


def parse_overwrites(ctx: RequestContext, items: list[dict[str, Any]]) -> list[Overwrite]:
    result: list[Overwrite] = []
    for item in items:
        entry = ctx.fields(_OVERWRITE_SCHEMA, required=("id", "type"), body=item)
        result.append(
            Overwrite(
                target_id=entry["id"],
                type=entry["type"],
                allow=entry.get("allow", 0),
                deny=entry.get("deny", 0),
            )
        )
    return result


_archive_duration = int_choice(*AUTO_ARCHIVE_DURATIONS)

CHANNEL_VALIDATORS = {
    "name": text,
    "topic": nullable(text),
    "parent_id": nullable(snowflake),
    "available_tags": array_of(object_value),
    "permission_overwrites": array_of(object_value),
    "position": nullable(integer),
    "rate_limit_per_user": nullable(integer),
    "flags": integer,
    "type": integer,
    "bitrate": nullable(partial(integer, minimum=8000)),
    "user_limit": nullable(partial(integer, minimum=0)),
    "rtc_region": nullable(text),
}


def _reaction_emoji(value: Any, name: str) -> dict[str, Any]:
    value = object_value(value, name)
    if value.keys() - {"emoji_id", "emoji_name"} or sum(v is not None for v in value.values()) != 1:
        raise errors.invalid_form_body(f"{name} must hold either emoji_id or emoji_name")
    if value.get("emoji_id") is not None:
        return {"emoji_id": str(snowflake(value["emoji_id"], f"{name}.emoji_id")), "emoji_name": None}
    return {"emoji_id": None, "emoji_name": text(value["emoji_name"], f"{name}.emoji_name")}


_THREAD_DEFAULTS = {
    "default_auto_archive_duration": nullable(_archive_duration),
    "default_thread_rate_limit_per_user": partial(integer, minimum=0, maximum=21600),
}
_FORUM_DEFAULTS = {
    **_THREAD_DEFAULTS,
    "default_reaction_emoji": nullable(_reaction_emoji),
    "default_sort_order": nullable(int_choice(0, 1)),
    "default_forum_layout": int_choice(0, 1, 2),
}


def type_settings(channel_type: int) -> dict[str, Any]:
    """The settings only some kinds of channel have."""
    if channel_type == ChannelType.FORUM:
        return _FORUM_DEFAULTS
    if channel_type in (ChannelType.TEXT, ChannelType.NEWS):
        return _THREAD_DEFAULTS
    if channel_type in VOICE_CHANNEL_TYPES:
        return {"video_quality_mode": int_choice(1, 2)}
    return {}


def forum_tags(ctx: RequestContext, tags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    require_room("forum tags", 0, len(tags))
    parsed: list[dict[str, Any]] = []
    for raw in tags:
        tag = {"moderated": False, "emoji_id": None, "emoji_name": None}
        tag |= ctx.fields(_FORUM_TAG_SCHEMA, required=("name",), body=raw)
        if tag.get("emoji_id") is not None:
            tag["emoji_id"] = str(tag["emoji_id"])
        tag["id"] = str(tag.get("id") or ctx.backend.snowflake())
        parsed.append(tag)
    return parsed


def require_category(
    ctx: RequestContext,
    guild_id: int | None,
    channel_type: int,
    parent_id: Any,
    *,
    moving: Channel | None = None,
) -> None:
    """Only a category holds channels, no category holds another, and each has limited room."""
    if parent_id is None:
        return
    parent = ctx.backend.channels.get(parent_id)
    if (
        channel_type == ChannelType.CATEGORY
        or parent is None
        or parent.guild_id != guild_id
        or parent.type != ChannelType.CATEGORY
    ):
        raise errors.invalid_form_body("parent_id must refer to a category in this guild")
    if moving is None or moving.parent_id != parent_id:
        channels = ctx.backend.channels.values()
        require_room("channels in a category", sum(child.parent_id == parent_id for child in channels))


_THREAD_VALIDATORS = {
    **CHANNEL_VALIDATORS,
    "auto_archive_duration": _archive_duration,
    "applied_tags": array_of(snowflake),
    "message": object_value,
    "archived": boolean,
    "locked": boolean,
    "invitable": boolean,
}


def _pick(schema: dict[str, Any], *names: str) -> dict[str, Any]:
    return {name: schema[name] for name in names}


def _reject_nsfw(ctx: RequestContext) -> None:
    body = ctx.body()
    if body.get("nsfw") is False:
        ctx.json = {key: value for key, value in body.items() if key != "nsfw"}
        return
    if "nsfw" in body and body["nsfw"] is not False:
        raise UnsupportedField(ctx.method, ctx.path, ["nsfw"], note="NSFW channels are not supported.")


def post_name(name: Any) -> str:
    """Validate the ``thread_name`` a webhook gives a new post."""
    validate_channel_fields({"name": text(name, "thread_name")}, ChannelType.PUBLIC_THREAD)
    return name


_THREAD_TYPES = (ChannelType.NEWS_THREAD, ChannelType.PUBLIC_THREAD, ChannelType.PRIVATE_THREAD)


def validate_channel_fields(
    body: dict[str, Any], channel_type: int, *, allow_empty_name: bool = False
) -> None:
    """Validate captured channel limits before allocating or mutating state."""
    failures: dict[str, Any] = {}
    name = body.get("name")
    if isinstance(name, str):
        if not name and not allow_empty_name:
            failures["name"] = {
                "_errors": [
                    {"code": "BASE_TYPE_BAD_LENGTH", "message": "Must be between 1 and 100 in length."}
                ]
            }
        elif len(name) > 100:
            failures["name"] = {
                "_errors": [{"code": "BASE_TYPE_MAX_LENGTH", "message": "Must be 100 or fewer in length."}]
            }
    topic_max = 4096 if channel_type == ChannelType.FORUM else 1024
    topic = body.get("topic")
    if isinstance(topic, str) and len(topic) > topic_max:
        failures["topic"] = {
            "_errors": [
                {"code": "BASE_TYPE_MAX_LENGTH", "message": f"Must be {topic_max} or fewer in length."}
            ]
        }
    slowmode = body.get("rate_limit_per_user")
    if slowmode is not None:
        slowmode = integer(slowmode, "rate_limit_per_user")
        if slowmode < 0:
            failures["rate_limit_per_user"] = {
                "_errors": [
                    {
                        "code": "NUMBER_TYPE_MIN",
                        "message": "int value should be greater than or equal to 0.",
                    }
                ]
            }
        elif slowmode > 21600:
            failures["rate_limit_per_user"] = {
                "_errors": [
                    {
                        "code": "NUMBER_TYPE_MAX",
                        "message": "int value should be less than or equal to 21600.",
                    }
                ]
            }
    if failures:
        raise errors.invalid_form_body(errors=failures)


def _require_channel_management(ctx: RequestContext, *, editing: bool = False) -> Any:
    channel = ctx.require_channel_permissions(ctx.int_arg("channel_id"))
    if not channel.is_thread:
        ctx.require_channel_permissions(channel.id, "manage_channels")
        return channel
    if not editing:
        ctx.require_channel_permissions(channel.id, "manage_threads")
        return channel
    backend = ctx.backend
    body = ctx.body() if editing else {}
    if editing:
        ctx.require_channel_permissions(channel.id, "send_messages_in_threads", denied_code=50001)
        meta = channel.thread_metadata
        assert channel.guild_id is not None
        permissions = backend.compute_permissions(channel.guild_id, backend.bot_user.id, channel.id)
        moderator = bool(permissions & flag("manage_threads"))
        if meta and meta.locked and body.get("archived") is False and not moderator:
            raise errors.BackendError(403, 160005, "A locked thread can only be unarchived by a moderator")
        # The creator may do the rest, except in a locked thread. Discord documents
        # locking as moderators' alone too, but was recorded letting the creator do it.
        if not moderator and ((meta and meta.locked) or "rate_limit_per_user" in body):
            raise errors.missing_access()
    # Unarchiving an unlocked thread is available to members who can send.
    unarchiving = editing and set(body) <= {"archived"} and body.get("archived") is False
    if channel.owner_id != backend.bot_user.id and not unarchiving:
        ctx.require_channel_permissions(channel.id, "manage_threads", denied_code=50001)
    return channel


@route("GET", "/channels/{channel_id}")
def get_channel(ctx: RequestContext) -> Any:
    channel = ctx.require_channel_permissions(ctx.int_arg("channel_id"))
    return dict(serializers.channel_payload(ctx.backend, channel))


@route("PATCH", "/channels/{channel_id}")
def edit_channel(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = _require_channel_management(ctx, editing=True)
    body = ctx.body()
    if body.keys() - {"archived"} and body.get("archived") is not False:
        backend.require_thread_mutable(channel.id, backend.bot_user.id)
    _reject_nsfw(ctx)
    if "flags" in body and channel.is_thread:
        changed = integer(body["flags"], "flags") ^ channel.flags
        if changed & ~PINNED_FLAG:
            raise UnsupportedField(
                ctx.method, ctx.path, ["flags"], note="Only forum thread pinning is supported."
            )
        parent = backend.channels.get(channel.parent_id)
        if parent is None or parent.type != ChannelType.FORUM:
            raise UnsupportedField(
                ctx.method, ctx.path, ["flags"], note="Pinning is only supported on forum threads."
            )
        ctx.require_channel_permissions(channel.id, "manage_threads")
    validate_channel_fields(body, channel.type, allow_empty_name=channel.is_thread)
    # Scalar fields mapped 1:1 onto the Channel model. Voice fields only reach
    # this handler for voice/stage channels (discord.py omits them otherwise).
    # parent_id arrives only when position is absent: discord.py routes any edit
    # carrying a position through the bulk-move endpoint instead (an honest
    # route-level gap), so position never reaches this per-channel handler.
    editable = (
        "name",
        "topic",
        "rate_limit_per_user",
        "available_tags",
        "bitrate",
        "user_limit",
        "rtc_region",
        "flags",
    )
    extra = (
        ("archived", "locked", "auto_archive_duration", "invitable", "applied_tags")
        if channel.is_thread
        else ("parent_id",)
    )
    changes = ctx.fields(
        {
            **_pick(_THREAD_VALIDATORS, *editable, *extra, "permission_overwrites"),
            **type_settings(channel.type),
        },
        reject={"nsfw": "NSFW channels are not supported."},
    )
    # Discord treats an empty thread rename as retaining the current name.
    if channel.is_thread and changes.get("name") == "":
        changes.pop("name")
    require_category(ctx, channel.guild_id, channel.type, changes.get("parent_id"), moving=channel)
    if "applied_tags" in changes:
        forum = backend.get_channel(channel.parent_id or 0)
        backend.require_known_tags(forum, changes["applied_tags"])
        if backend.moderated_tags(forum) & (set(changes["applied_tags"]) ^ set(channel.applied_tags)):
            ctx.require_channel_permissions(channel.id, "manage_threads", denied_code=50001)
    thread_metadata = (
        {
            key: changes.pop(key)
            for key in ("archived", "locked", "auto_archive_duration", "invitable")
            if key in changes
        }
        if channel.is_thread
        else None
    )
    if "available_tags" in changes:
        # Discord assigns an id to each newly created forum tag. discord.py's
        # ForumTag.to_dict omits ``id`` for unsaved tags, so a missing/falsy id
        # means "new" — mint a snowflake. Ids are normalised to str like every
        # other snowflake in the payloads.
        changes["available_tags"] = forum_tags(ctx, changes["available_tags"])
    overwrites = (
        parse_overwrites(ctx, changes.pop("permission_overwrites"))
        if "permission_overwrites" in changes
        else None
    )
    if overwrites is not None and channel.guild_id is not None:
        require_overwrite_authority(
            ctx,
            channel.guild_id,
            channel=channel,
            overwrites=overwrites,
            replace_all=True,
        )
        require_room("permission overwrites", 0, len(overwrites))
    before = backend.audit_fields(channel)
    channel = backend.edit_channel(
        channel.id, changes, overwrites=overwrites, thread_metadata=thread_metadata
    )
    ctx.audit(
        channel.guild_id,
        AuditLogAction.THREAD_UPDATE if channel.is_thread else AuditLogAction.CHANNEL_UPDATE,
        target_id=channel.id,
        before=before,
        after=backend.audit_fields(channel),
    )
    return dict(serializers.channel_payload(backend, channel))


@route("PATCH", "/guilds/{guild_id}/channels")
def bulk_update_channels(ctx: RequestContext) -> Any:
    # discord.py's bulk-move endpoint: the body is a JSON list of
    # {id, position, parent_id?, lock_permissions?} updates.
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    backend.get_guild(guild_id)
    updates = ctx.list_fields(
        {
            "id": snowflake,
            "position": nullable(integer),
            "parent_id": nullable(snowflake),
            "lock_permissions": nullable(boolean),
        },
        required=("id",),
    )
    if not updates:
        ctx.require_guild_permissions(guild_id, "manage_channels")
        return
    bot_id = backend.bot_user.id
    guild_perms = backend.compute_permissions(guild_id, bot_id)
    manage_channels = flag("manage_channels")
    view_channel = flag("view_channel")
    manage_roles = flag("manage_roles")

    # Validate the complete batch before changing any channel.
    parent_changes = 0
    for item in updates:
        channel = backend.channels.get(item["id"])
        if channel is None or channel.guild_id != guild_id:
            continue
        if "parent_id" in item and item["parent_id"] != channel.parent_id:
            parent_changes += 1
            if parent_changes > 1:
                raise errors.BackendError(
                    400, 40009, "Only one channel can have a parent_id modified at a time"
                )

    for item in updates:
        channel = backend.channels.get(item["id"])
        if channel is None or channel.guild_id != guild_id:
            ctx.require_guild_permissions(guild_id, "manage_channels")
            continue
        changing_parent = "parent_id" in item and item["parent_id"] != channel.parent_id
        if changing_parent:
            new_parent_id = item["parent_id"]
            require_category(ctx, guild_id, channel.type, new_parent_id)
            ch_perms = backend.compute_permissions(guild_id, bot_id, channel.id)
            if not (ch_perms & view_channel and ch_perms & manage_channels):
                raise errors.missing_access()
            dest_perms = (
                backend.compute_permissions(guild_id, bot_id, new_parent_id)
                if new_parent_id is not None
                else guild_perms
            )
            if not (dest_perms & manage_channels):
                raise errors.missing_access()
            if item.get("lock_permissions") is True and not (ch_perms & manage_roles):
                raise errors.missing_permissions()
        else:
            can_reorder = bool(guild_perms & manage_channels)
            if not can_reorder and channel.parent_id is not None and channel.parent_id in backend.channels:
                can_reorder = bool(
                    backend.compute_permissions(guild_id, bot_id, channel.parent_id) & manage_channels
                )
            if not can_reorder:
                raise errors.missing_permissions()
            if item.get("lock_permissions") is True:
                ch_perms = backend.compute_permissions(guild_id, bot_id, channel.id)
                if not (ch_perms & manage_roles):
                    raise errors.missing_permissions()

    channels = [backend.channels[cid] for cid in backend.get_guild(guild_id).channel_ids]
    before = [(channel, channel.position, backend.audit_fields(channel)) for channel in channels]
    backend.reorder_channels(guild_id, updates)
    for channel, _, fields in before:
        # A new parent (with any permissions synced from it) is a channel update;
        # position is not among the audited fields.
        ctx.audit(
            guild_id,
            AuditLogAction.CHANNEL_UPDATE,
            target_id=channel.id,
            before=fields,
            after=backend.audit_fields(channel),
        )
    if moved := sum(channel.position != position for channel, position, _ in before):
        ctx.audit(guild_id, AuditLogAction.CHANNEL_POSITION_UPDATE, options={"count": str(moved)})


@route("DELETE", "/channels/{channel_id}")
def delete_channel(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = _require_channel_management(ctx)
    payload = dict(serializers.channel_payload(backend, channel))
    before = backend.audit_fields(channel)
    backend.delete_channel(channel.id)
    ctx.audit(
        channel.guild_id,
        AuditLogAction.THREAD_DELETE if channel.is_thread else AuditLogAction.CHANNEL_DELETE,
        target_id=channel.id,
        before=before,
    )
    return payload


def _audit_overwrite(
    ctx: RequestContext, channel: Channel, old: Overwrite | None, new: Overwrite | None
) -> None:
    overwrite = new or old
    if overwrite is None:
        return
    options = {"id": str(overwrite.target_id), "type": str(int(overwrite.type))}
    if overwrite.type == OverwriteType.ROLE:
        assert channel.guild_id is not None
        role = ctx.backend.get_guild(channel.guild_id).roles.get(overwrite.target_id)
        if role is not None:
            options["role_name"] = role.name
    ctx.audit(
        channel.guild_id,
        AuditLogAction.CHANNEL_OVERWRITE_CREATE
        if old is None
        else AuditLogAction.CHANNEL_OVERWRITE_DELETE
        if new is None
        else AuditLogAction.CHANNEL_OVERWRITE_UPDATE,
        target_id=channel.id,
        before=ctx.backend.audit_fields(old) if old is not None else None,
        after=ctx.backend.audit_fields(new) if new is not None else None,
        options=options,
    )


def _overwrite_for(channel: Channel, target_id: int) -> Overwrite | None:
    return next((o for o in channel.overwrites if o.target_id == target_id), None)


@route("PUT", "/channels/{channel_id}/permissions/{target_id}")
def edit_overwrite(ctx: RequestContext) -> Any:
    channel = ctx.backend.get_channel(ctx.int_arg("channel_id"))
    if channel.guild_id is None:
        raise errors.cannot_execute_on_channel_type()
    body = ctx.fields(
        {"id": snowflake, "type": _overwrite_type, "allow": snowflake, "deny": snowflake},
        required=("type",),
    )
    target_id = ctx.int_arg("target_id")
    if body.get("id", target_id) != target_id:
        raise errors.invalid_form_body("id must match the overwrite target")
    overwrite = Overwrite(
        target_id=target_id,
        type=body["type"],
        allow=body.get("allow", 0),
        deny=body.get("deny", 0),
    )
    require_overwrite_authority(ctx, channel.guild_id, channel=channel, overwrites=[overwrite])
    old = _overwrite_for(channel, target_id)
    if old is None:
        require_room("permission overwrites", len(channel.overwrites))
    ctx.backend.set_overwrite(channel.id, overwrite)
    _audit_overwrite(ctx, channel, old, overwrite)


@route("DELETE", "/channels/{channel_id}/permissions/{target_id}")
def delete_overwrite(ctx: RequestContext) -> Any:
    channel = ctx.backend.get_channel(ctx.int_arg("channel_id"))
    if channel.guild_id is None:
        raise errors.cannot_execute_on_channel_type()
    require_overwrite_authority(ctx, channel.guild_id, channel=channel)
    old = _overwrite_for(channel, ctx.int_arg("target_id"))
    ctx.backend.delete_overwrite(channel.id, ctx.int_arg("target_id"))
    _audit_overwrite(ctx, channel, old, None)


@route("POST", "/channels/{channel_id}/typing")
def typing(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = require_text_access(ctx, ctx.int_arg("channel_id"))
    ctx.require_channel_permissions(
        channel.id, "send_messages_in_threads" if channel.is_thread else "send_messages"
    )
    ctx.fields()
    backend.announce_typing(channel.id, backend.bot_user.id)


@route("POST", "/channels/{channel_id}/threads")
def create_thread(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = require_text_access(ctx, ctx.int_arg("channel_id"))
    _reject_nsfw(ctx)
    validate_channel_fields(ctx.body(), ChannelType.PUBLIC_THREAD)
    if channel.type == ChannelType.FORUM:
        # A forum post is gated on send_messages in its parent.
        ctx.require_channel_permissions(channel.id, "send_messages", denied_code=50001)
        body = ctx.fields(
            _pick(
                _THREAD_VALIDATORS,
                "name",
                "message",
                "applied_tags",
                "auto_archive_duration",
                "rate_limit_per_user",
                "type",
            ),
            required=("name", "message"),
            reject={"nsfw": "NSFW channels are not supported."},
        )
        if body.get("type", ChannelType.PUBLIC_THREAD) != ChannelType.PUBLIC_THREAD:
            raise errors.invalid_form_body("Forum posts must be public threads")
        return _create_forum_post(ctx, channel.id, body)
    # Discord documents a private thread as the default until a later API version.
    thread_type = integer(ctx.body().get("type", ChannelType.PRIVATE_THREAD), "type")
    ctx.require_channel_permissions(
        channel.id,
        "create_private_threads" if thread_type == ChannelType.PRIVATE_THREAD else "create_public_threads",
    )
    body = ctx.fields(
        _pick(
            _THREAD_VALIDATORS, "name", "type", "auto_archive_duration", "rate_limit_per_user", "invitable"
        ),
        required=("name",),
        reject={"nsfw": "NSFW channels are not supported."},
    )
    thread_type = body.get("type", thread_type)
    if thread_type not in _THREAD_TYPES:
        raise errors.invalid_form_body("type must be a thread channel type")
    thread = backend.create_thread(
        channel.id,
        body["name"],
        backend.bot_user.id,
        type=thread_type,
        auto_archive_duration=body.get("auto_archive_duration"),
        rate_limit_per_user=body.get("rate_limit_per_user"),
        invitable=body.get("invitable", True),
    )
    return _created_thread(ctx, thread)


def _created_thread(ctx: RequestContext, thread: Channel) -> dict[str, Any]:
    ctx.audit(
        thread.guild_id,
        AuditLogAction.THREAD_CREATE,
        target_id=thread.id,
        after=ctx.backend.audit_fields(thread),
        anonymous="token" in ctx.args,
    )
    return dict(serializers.thread_payload(ctx.backend, thread))


def _create_forum_post(ctx: RequestContext, forum_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Post with the message nested under ``message``, as ``ForumChannel.create_thread`` does.

    The response carries the thread fields with the starter ``message`` embedded.
    """
    if ctx.backend.moderated_tags(ctx.backend.get_channel(forum_id)) & set(body.get("applied_tags", ())):
        ctx.require_channel_permissions(forum_id, "manage_threads", denied_code=50001)
    prepared = prepare_bot_message(ctx, forum_id, body=body["message"])
    message = commit_forum_post(
        ctx,
        forum_id,
        body["name"],
        prepared,
        auto_archive_duration=body.get("auto_archive_duration"),
        applied_tags=body.get("applied_tags", ()),
        rate_limit_per_user=body.get("rate_limit_per_user"),
    )
    payload = dict(serializers.thread_payload(ctx.backend, ctx.backend.get_channel(message.channel_id)))
    payload["message"] = message_response(ctx, message)
    return payload


def commit_forum_post(
    ctx: RequestContext,
    forum_id: int,
    name: str,
    prepared: tuple[Message, list[bytes]],
    *,
    applied_tags: Iterable[int] = (),
    auto_archive_duration: int | None = None,
    rate_limit_per_user: int | None = None,
) -> Message:
    """Create and log a post: a public thread plus its mandatory starter message."""
    starter, upload_data = prepared
    if ctx.backend.is_sent(starter):
        return starter
    thread, message = ctx.backend.create_forum_post(
        forum_id,
        name,
        starter,
        uploads=[
            (file.filename, data, file.description) for file, data in zip(ctx.files, upload_data, strict=True)
        ],
        broadcast=not starter.is_ephemeral,
        applied_tags=applied_tags,
        auto_archive_duration=auto_archive_duration,
        rate_limit_per_user=rate_limit_per_user,
    )
    _created_thread(ctx, thread)
    return message


@route("POST", "/channels/{channel_id}/messages/{message_id}/threads")
def create_thread_from_message(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = require_text_access(ctx, ctx.int_arg("channel_id"))
    _reject_nsfw(ctx)
    ctx.require_channel_permissions(channel.id, "create_public_threads")
    validate_channel_fields(ctx.body(), ChannelType.PUBLIC_THREAD)
    message = ctx.require_message(channel.id, ctx.int_arg("message_id"), "read_message_history")
    body = ctx.fields(
        _pick(_THREAD_VALIDATORS, "name", "auto_archive_duration", "rate_limit_per_user"),
        required=("name",),
        reject={"nsfw": "NSFW channels are not supported."},
    )
    thread = backend.create_thread(
        channel.id,
        body["name"],
        backend.bot_user.id,
        message_id=message.id,
        auto_archive_duration=body.get("auto_archive_duration"),
        rate_limit_per_user=body.get("rate_limit_per_user"),
    )
    return _created_thread(ctx, thread)


@route("PUT", "/channels/{channel_id}/thread-members/@me")
def join_thread(ctx: RequestContext) -> Any:
    backend = ctx.backend
    thread = ctx.require_channel_permissions(ctx.int_arg("channel_id"))
    ctx.fields()
    _require_member_room(thread, backend.bot_user.id)
    backend.add_thread_member(thread.id, backend.bot_user.id)


def _require_member_room(thread: Channel, user_id: int) -> None:
    if user_id not in thread.thread_members:
        require_room("thread members", len(thread.thread_members))


@route("DELETE", "/channels/{channel_id}/thread-members/@me")
def leave_thread(ctx: RequestContext) -> Any:
    backend = ctx.backend
    backend.remove_thread_member(ctx.int_arg("channel_id"), backend.bot_user.id)


@route("PUT", "/channels/{channel_id}/thread-members/{user_id}")
def add_thread_member(ctx: RequestContext) -> Any:
    backend = ctx.backend
    thread = ctx.require_channel_permissions(ctx.int_arg("channel_id"), "send_messages_in_threads")
    ctx.fields()
    user_id = ctx.int_arg("user_id")
    meta = thread.thread_metadata
    if thread.type == ChannelType.PRIVATE_THREAD and meta and thread.guild_id and not meta.invitable:
        # Only moderators may bring in people who are not moderators.
        backend.get_member(thread.guild_id, user_id)
        if not backend.has_permission_flags(thread.guild_id, user_id, thread.id, "manage_threads"):
            ctx.require_channel_permissions(thread.id, "manage_threads")
    _require_member_room(thread, user_id)
    backend.add_thread_member(thread.id, user_id, actor_id=backend.bot_user.id)


@route("DELETE", "/channels/{channel_id}/thread-members/{user_id}")
def remove_thread_member(ctx: RequestContext) -> Any:
    bot_id = ctx.backend.bot_user.id
    thread = ctx.require_channel_permissions(ctx.int_arg("channel_id"))
    # Whoever created a private thread may remove people from it.
    if thread.type != ChannelType.PRIVATE_THREAD or thread.owner_id != bot_id:
        ctx.require_channel_permissions(thread.id, "manage_threads")
    ctx.backend.remove_thread_member(thread.id, ctx.int_arg("user_id"), actor_id=bot_id)


@route("GET", "/channels/{channel_id}/thread-members")
def list_thread_members(ctx: RequestContext) -> Any:
    ctx.require_channel_permissions(ctx.int_arg("channel_id"))
    thread = ctx.backend.get_thread(ctx.int_arg("channel_id"))
    if not ctx.members_access:
        raise errors.missing_access()
    limit = ctx.query.get("limit", 100)
    after = ctx.query.get("after")
    # Before API v11 this list is paged only when the server members are asked for.
    if not ctx.query.get("with_member", False):
        return [serializers.thread_member_payload(thread, uid) for uid in thread.thread_members]
    user_ids, _ = page(thread.thread_members, limit, key=int, after=after)
    return [serializers.thread_member_payload(thread, uid, backend=ctx.backend) for uid in user_ids]


@route("GET", "/channels/{channel_id}/thread-members/{user_id}")
def get_thread_member(ctx: RequestContext) -> Any:
    ctx.require_channel_permissions(ctx.int_arg("channel_id"))
    thread = ctx.backend.get_thread(ctx.int_arg("channel_id"))
    user_id = ctx.int_arg("user_id")
    if user_id not in thread.thread_members:
        raise errors.unknown_member()
    with_member = ctx.query.get("with_member", False)
    return serializers.thread_member_payload(thread, user_id, backend=ctx.backend if with_member else None)


def _archived_threads(ctx: RequestContext, *types: ChannelType, joined: bool = False) -> dict[str, Any]:
    """One page of archived threads.

    The threads the bot joined page by thread ID; the other two lists page by
    archive time. All are newest first.
    """
    backend = ctx.backend
    parent = ctx.require_channel_permissions(ctx.int_arg("channel_id"), "read_message_history")
    if ChannelType.PRIVATE_THREAD in types and not joined:
        ctx.require_channel_permissions(parent.id, "manage_threads")
    bot_id = backend.bot_user.id
    before = ctx.query.get("before")

    def archived_at(thread: Channel) -> Any:
        return moment(thread.thread_metadata.archive_timestamp) if thread.thread_metadata else None

    threads, has_more = page(
        (
            thread
            for thread in backend.archived_threads(parent.id, types=types)
            if channel_accessible(backend, thread.id, bot_id)
            and (not joined or bot_id in thread.thread_members)
        ),
        ctx.query.get("limit", 50),
        key=(lambda thread: thread.id) if joined else archived_at,
        before=before if joined else moment(before),
        newest_first=True,
    )
    return serializers.thread_list_payload(backend, threads, has_more=has_more)


@route("GET", "/channels/{channel_id}/threads/archived/public")
def archived_public_threads(ctx: RequestContext) -> Any:
    return _archived_threads(ctx, ChannelType.PUBLIC_THREAD, ChannelType.NEWS_THREAD)


@route("GET", "/channels/{channel_id}/threads/archived/private")
def archived_private_threads(ctx: RequestContext) -> Any:
    return _archived_threads(ctx, ChannelType.PRIVATE_THREAD)


@route("GET", "/channels/{channel_id}/users/@me/threads/archived/private")
def joined_archived_private_threads(ctx: RequestContext) -> Any:
    return _archived_threads(ctx, ChannelType.PRIVATE_THREAD, joined=True)


@route("POST", "/channels/{channel_id}/followers")
def follow_channel(ctx: RequestContext) -> Any:
    backend = ctx.backend
    source = ctx.require_channel_permissions(ctx.int_arg("channel_id"))
    if source.type != ChannelType.NEWS:
        raise errors.cannot_execute_on_channel_type()
    body = ctx.fields({"webhook_channel_id": snowflake}, required=("webhook_channel_id",))
    destination = ctx.require_channel_permissions(body["webhook_channel_id"], "manage_webhooks")
    _require_follower_channel(destination)
    _require_webhook_room(ctx, destination)
    webhook = backend.follow_channel(source.id, destination.id, backend.bot_user.id)
    _audit_webhook(ctx, webhook, after=backend.audit_fields(webhook))
    return {"channel_id": str(source.id), "webhook_id": str(webhook.id)}


def _require_follower_channel(channel: Channel) -> None:
    if channel.type not in (ChannelType.TEXT, ChannelType.NEWS):
        raise errors.cannot_execute_on_channel_type()


def _audit_webhook(
    ctx: RequestContext,
    webhook: Webhook,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    ctx.audit(
        webhook.guild_id,
        AuditLogAction.WEBHOOK_CREATE
        if before is None
        else AuditLogAction.WEBHOOK_DELETE
        if after is None
        else AuditLogAction.WEBHOOK_UPDATE,
        target_id=webhook.id,
        before=before,
        after=after,
        anonymous="token" in ctx.args,
    )


def _webhook_name(value: Any, name: str) -> str:
    parsed = length(1, 80, text)(text(value, name).strip(), name)
    if any(reserved in parsed.lower() for reserved in ("clyde", "discord")):
        raise errors.invalid_form_body(f"{name} cannot contain 'clyde' or 'discord'")
    return parsed


def _require_webhook_room(ctx: RequestContext, channel: Channel, *, new: bool = True) -> None:
    webhooks = ctx.backend.webhooks.values()
    require_room("channel webhooks", sum(w.channel_id == channel.id for w in webhooks))
    if new:
        require_room("guild webhooks", sum(w.guild_id == channel.guild_id for w in webhooks))


@route("POST", "/channels/{channel_id}/webhooks")
def create_webhook(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel = ctx.require_channel_permissions(ctx.int_arg("channel_id"), "manage_webhooks")
    # avatar (CDN image) is accepted and discarded.
    body = ctx.fields({"name": _webhook_name}, required=("name",), ignore={"avatar": nullable(text)})
    _require_webhook_room(ctx, channel)
    webhook = backend.create_webhook(
        channel.id,
        body["name"],
        backend.bot_user.id,
        application_id=backend.application_id,
    )
    _audit_webhook(ctx, webhook, after=backend.audit_fields(webhook))
    return serializers.webhook_payload(backend, webhook)


@route("GET", "/channels/{channel_id}/webhooks")
def get_channel_webhooks(ctx: RequestContext) -> Any:
    backend = ctx.backend
    channel_id = ctx.int_arg("channel_id")
    ctx.require_channel_permissions(channel_id, "manage_webhooks", require_view=False)
    return [
        serializers.webhook_payload(backend, w)
        for w in backend.webhooks.values()
        if w.channel_id == channel_id
    ]


@route("GET", "/guilds/{guild_id}/webhooks")
def get_guild_webhooks(ctx: RequestContext) -> Any:
    backend = ctx.backend
    guild_id = ctx.int_arg("guild_id")
    backend.get_guild(guild_id)
    ctx.require_guild_permissions(guild_id, "manage_webhooks")
    return [
        serializers.webhook_payload(backend, w) for w in backend.webhooks.values() if w.guild_id == guild_id
    ]


def _require_token(webhook: Webhook, token: str) -> None:
    """Token-scoped webhook ops authenticate by token, not bot permissions."""
    if webhook.token != token:
        raise errors.unknown_webhook()


@route("GET", "/webhooks/{webhook_id}")
def get_webhook(ctx: RequestContext) -> Any:
    backend = ctx.backend
    webhook = backend.get_webhook(ctx.int_arg("webhook_id"))
    if webhook.application_id != backend.application_id:
        ctx.require_channel_permissions(webhook.channel_id, "manage_webhooks", require_view=False)
    return serializers.webhook_payload(backend, webhook)


@route("GET", "/webhooks/{webhook_id}/{token}")
def get_webhook_with_token(ctx: RequestContext) -> Any:
    backend = ctx.backend
    webhook = backend.get_webhook(ctx.int_arg("webhook_id"))
    _require_token(webhook, ctx.args["token"])
    return serializers.webhook_payload(backend, webhook, include_token=False, include_user=False)


@route("PATCH", "/webhooks/{webhook_id}")
def edit_webhook(ctx: RequestContext) -> Any:
    backend = ctx.backend
    webhook = backend.get_webhook(ctx.int_arg("webhook_id"))
    ctx.require_channel_permissions(webhook.channel_id, "manage_webhooks")
    changes = ctx.fields({"name": _webhook_name, "channel_id": snowflake})
    if "channel_id" in changes:
        destination = ctx.require_channel_permissions(changes["channel_id"], "manage_webhooks")
        if destination.guild_id != webhook.guild_id:
            raise errors.missing_access()
        if webhook.source_channel_id is not None:
            _require_follower_channel(destination)
        if destination.id != webhook.channel_id:
            _require_webhook_room(ctx, destination, new=False)
    return serializers.webhook_payload(backend, _edit_webhook(ctx, webhook, changes))


def _edit_webhook(ctx: RequestContext, webhook: Webhook, changes: dict[str, Any]) -> Webhook:
    before = ctx.backend.audit_fields(webhook)
    ctx.backend.edit_webhook(webhook.id, changes)
    _audit_webhook(ctx, webhook, before=before, after=ctx.backend.audit_fields(webhook))
    return webhook


def _delete_webhook(ctx: RequestContext, webhook: Webhook) -> None:
    before = ctx.backend.audit_fields(webhook)
    ctx.backend.delete_webhook(webhook.id)
    _audit_webhook(ctx, webhook, before=before)


@route("PATCH", "/webhooks/{webhook_id}/{token}")
def edit_webhook_with_token(ctx: RequestContext) -> Any:
    backend = ctx.backend
    webhook = backend.get_webhook(ctx.int_arg("webhook_id"))
    _require_token(webhook, ctx.args["token"])
    changes = ctx.fields(
        {"name": _webhook_name}, reject={"channel_id": "Moving a webhook requires bot authentication."}
    )
    return serializers.webhook_payload(
        backend, _edit_webhook(ctx, webhook, changes), include_token=False, include_user=False
    )


@route("DELETE", "/webhooks/{webhook_id}")
def delete_webhook(ctx: RequestContext) -> Any:
    backend = ctx.backend
    webhook = backend.get_webhook(ctx.int_arg("webhook_id"))
    ctx.require_channel_permissions(webhook.channel_id, "manage_webhooks")
    _delete_webhook(ctx, webhook)


@route("DELETE", "/webhooks/{webhook_id}/{token}")
def delete_webhook_with_token(ctx: RequestContext) -> Any:
    backend = ctx.backend
    webhook = backend.get_webhook(ctx.int_arg("webhook_id"))
    _require_token(webhook, ctx.args["token"])
    _delete_webhook(ctx, webhook)
