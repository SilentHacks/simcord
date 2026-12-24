"""Server-side gateway intent simulation.

Real Discord only delivers events whose intent the bot declared at IDENTIFY,
blanks message content without the ``message_content`` privileged intent, and
ships guild member lists via chunking rather than inline. discord.py handles
the client half of intents (cache policy, flag validation) on its own; this
module supplies the server half so a bot that would miss events in production
also misses them in tests.

Everything here operates on raw wire payloads at the gateway seam
(:class:`simcord.gateway.FakeGateway`), per attached client — the backend
itself stays intent-agnostic, exactly like the real API.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, MutableMapping
from typing import TYPE_CHECKING, Any

import discord

from .backend.models import EPHEMERAL_FLAG
from .components import component_mentions

if TYPE_CHECKING:
    from .backend.ops.base import BackendBase

#: The intents that require approval in the Discord developer portal.
PRIVILEGED_INTENTS = ("members", "presences", "message_content")

#: Gateway event -> (guild-context intent, DM-context intent). ``None`` as the
#: DM intent means the event only occurs in guilds; the guild intent applies
#: regardless. Events absent from this table (READY, INTERACTION_CREATE,
#: GUILD_MEMBERS_CHUNK, ...) are always delivered, as on real Discord.
#: Mirrors https://discord.com/developers/docs/events/gateway#list-of-intents.
EVENT_INTENTS: dict[str, tuple[str, str | None]] = {
    # GUILDS
    "GUILD_CREATE": ("guilds", None),
    "GUILD_UPDATE": ("guilds", None),
    "GUILD_DELETE": ("guilds", None),
    "GUILD_ROLE_CREATE": ("guilds", None),
    "GUILD_ROLE_UPDATE": ("guilds", None),
    "GUILD_ROLE_DELETE": ("guilds", None),
    "CHANNEL_CREATE": ("guilds", None),
    "CHANNEL_UPDATE": ("guilds", None),
    "CHANNEL_DELETE": ("guilds", None),
    "CHANNEL_PINS_UPDATE": ("guilds", "dm_messages"),
    "THREAD_CREATE": ("guilds", None),
    "THREAD_UPDATE": ("guilds", None),
    "THREAD_DELETE": ("guilds", None),
    "THREAD_LIST_SYNC": ("guilds", None),
    "THREAD_MEMBER_UPDATE": ("guilds", None),
    "THREAD_MEMBERS_UPDATE": ("guilds", None),
    "STAGE_INSTANCE_CREATE": ("guilds", None),
    "STAGE_INSTANCE_UPDATE": ("guilds", None),
    "STAGE_INSTANCE_DELETE": ("guilds", None),
    # GUILD_MEMBERS (privileged)
    "GUILD_MEMBER_ADD": ("members", None),
    "GUILD_MEMBER_UPDATE": ("members", None),
    "GUILD_MEMBER_REMOVE": ("members", None),
    # GUILD_MODERATION
    "GUILD_AUDIT_LOG_ENTRY_CREATE": ("moderation", None),
    "GUILD_BAN_ADD": ("moderation", None),
    "GUILD_BAN_REMOVE": ("moderation", None),
    # GUILD_EXPRESSIONS
    "GUILD_EMOJIS_UPDATE": ("emojis_and_stickers", None),
    "GUILD_STICKERS_UPDATE": ("emojis_and_stickers", None),
    "GUILD_SOUNDBOARD_SOUND_CREATE": ("emojis_and_stickers", None),
    "GUILD_SOUNDBOARD_SOUND_UPDATE": ("emojis_and_stickers", None),
    "GUILD_SOUNDBOARD_SOUND_DELETE": ("emojis_and_stickers", None),
    "GUILD_SOUNDBOARD_SOUNDS_UPDATE": ("emojis_and_stickers", None),
    # GUILD_INTEGRATIONS
    "GUILD_INTEGRATIONS_UPDATE": ("integrations", None),
    "INTEGRATION_CREATE": ("integrations", None),
    "INTEGRATION_UPDATE": ("integrations", None),
    "INTEGRATION_DELETE": ("integrations", None),
    # GUILD_WEBHOOKS
    "WEBHOOKS_UPDATE": ("webhooks", None),
    # GUILD_INVITES
    "INVITE_CREATE": ("invites", None),
    "INVITE_DELETE": ("invites", None),
    # GUILD_VOICE_STATES
    "VOICE_STATE_UPDATE": ("voice_states", None),
    "VOICE_CHANNEL_EFFECT_SEND": ("voice_states", None),
    # GUILD_PRESENCES (privileged)
    "PRESENCE_UPDATE": ("presences", None),
    # GUILD_MESSAGES / DIRECT_MESSAGES
    "MESSAGE_CREATE": ("guild_messages", "dm_messages"),
    "MESSAGE_UPDATE": ("guild_messages", "dm_messages"),
    "MESSAGE_DELETE": ("guild_messages", "dm_messages"),
    "MESSAGE_DELETE_BULK": ("guild_messages", "dm_messages"),
    # GUILD_MESSAGE_REACTIONS / DIRECT_MESSAGE_REACTIONS
    "MESSAGE_REACTION_ADD": ("guild_reactions", "dm_reactions"),
    "MESSAGE_REACTION_REMOVE": ("guild_reactions", "dm_reactions"),
    "MESSAGE_REACTION_REMOVE_ALL": ("guild_reactions", "dm_reactions"),
    "MESSAGE_REACTION_REMOVE_EMOJI": ("guild_reactions", "dm_reactions"),
    # GUILD_MESSAGE_TYPING / DIRECT_MESSAGE_TYPING
    "TYPING_START": ("guild_typing", "dm_typing"),
    # GUILD_SCHEDULED_EVENTS
    "GUILD_SCHEDULED_EVENT_CREATE": ("guild_scheduled_events", None),
    "GUILD_SCHEDULED_EVENT_UPDATE": ("guild_scheduled_events", None),
    "GUILD_SCHEDULED_EVENT_DELETE": ("guild_scheduled_events", None),
    "GUILD_SCHEDULED_EVENT_USER_ADD": ("guild_scheduled_events", None),
    "GUILD_SCHEDULED_EVENT_USER_REMOVE": ("guild_scheduled_events", None),
    # AUTO_MODERATION_CONFIGURATION / AUTO_MODERATION_EXECUTION
    "AUTO_MODERATION_RULE_CREATE": ("auto_moderation_configuration", None),
    "AUTO_MODERATION_RULE_UPDATE": ("auto_moderation_configuration", None),
    "AUTO_MODERATION_RULE_DELETE": ("auto_moderation_configuration", None),
    "AUTO_MODERATION_ACTION_EXECUTION": ("auto_moderation_execution", None),
    # GUILD_MESSAGE_POLLS / DIRECT_MESSAGE_POLLS
    "MESSAGE_POLL_VOTE_ADD": ("guild_polls", "dm_polls"),
    "MESSAGE_POLL_VOTE_REMOVE": ("guild_polls", "dm_polls"),
}


#: Gateway event -> (scope, permission_alternatives).
#: Scope is ``"guild"`` or ``"channel"``; holding any single permission in the
#: tuple authorizes delivery (owner and administrator pass automatically via
#: ``Backend.compute_permissions``).
#: Mirrors https://discord.com/developers/docs/events/gateway-events.
EVENT_PERMISSIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "GUILD_AUDIT_LOG_ENTRY_CREATE": ("guild", ("view_audit_log",)),
    "GUILD_BAN_ADD": ("guild", ("ban_members", "view_audit_log")),
    "GUILD_BAN_REMOVE": ("guild", ("ban_members", "view_audit_log")),
    "INVITE_CREATE": ("channel", ("manage_channels",)),
    "INVITE_DELETE": ("channel", ("manage_channels",)),
    "AUTO_MODERATION_RULE_CREATE": ("guild", ("manage_guild",)),
    "AUTO_MODERATION_RULE_UPDATE": ("guild", ("manage_guild",)),
    "AUTO_MODERATION_RULE_DELETE": ("guild", ("manage_guild",)),
    "AUTO_MODERATION_ACTION_EXECUTION": ("guild", ("manage_guild",)),
}


def required_intent(event: str, payload: Mapping[str, Any], *, bot_id: int | None = None) -> str | None:
    """The :class:`discord.Intents` flag name gating delivery of ``event``.

    Returns ``None`` for events that are always delivered. Context (guild vs
    DM) is decided by the presence of ``guild_id`` in the payload, as on the
    real gateway. Current-user ``GUILD_MEMBER_UPDATE`` bypasses ``members``,
    and ephemeral message events are tied to ``dm_messages``.
    """
    if event == "GUILD_MEMBER_UPDATE" and bot_id is not None:
        user = payload.get("user")
        if isinstance(user, Mapping) and str(user.get("id")) == str(bot_id):
            return None
    if event in ("MESSAGE_CREATE", "MESSAGE_UPDATE") and int(payload.get("flags") or 0) & EPHEMERAL_FLAG:
        return "dm_messages"
    spec = EVENT_INTENTS.get(event)
    if spec is None:
        return None
    guild_intent, dm_intent = spec
    if dm_intent is not None and payload.get("guild_id") is None:
        return dm_intent
    return guild_intent


def missing_event_permission(
    backend: BackendBase, event: str, payload: Mapping[str, Any], bot_id: int
) -> str | None:
    """Return a drop reason if ``bot_id`` lacks permission for ``event``, else ``None``."""
    spec = EVENT_PERMISSIONS.get(event)
    if spec is None:
        return None
    guild_id_raw = payload.get("guild_id")
    if guild_id_raw is None:
        return None
    guild_id = int(guild_id_raw)
    if guild_id not in backend.guilds:
        return f"requires {' or '.join(spec[1])}"
    scope, alternatives = spec
    channel_id: int | None = None
    if scope == "channel" and payload.get("channel_id") is not None:
        candidate = int(payload["channel_id"])
        if candidate in backend.channels:
            channel_id = candidate
    effective = backend.compute_permissions(guild_id, bot_id, channel_id)
    mask = 0
    for name in alternatives:
        mask |= getattr(discord.Permissions, name).flag
    if effective & mask:
        return None
    return "requires " + " or ".join(alternatives)


def filter_thread_members_update(payload: MutableMapping[str, Any], bot_id: int) -> bool:
    """Without ``members`` intent, only report the current bot's own join/leave.

    Returns whether any membership change remains for delivery.
    """
    bot_snowflake = str(bot_id)
    if "added_members" in payload:
        kept = [
            member
            for member in payload["added_members"] or ()
            if isinstance(member, Mapping) and str(member.get("user_id")) == bot_snowflake
        ]
        if kept:
            payload["added_members"] = kept
        else:
            payload.pop("added_members")
    if "removed_member_ids" in payload:
        kept_ids = [uid for uid in payload["removed_member_ids"] or () if str(uid) == bot_snowflake]
        if kept_ids:
            payload["removed_member_ids"] = kept_ids
        else:
            payload.pop("removed_member_ids")
    return bool(payload.get("added_members") or payload.get("removed_member_ids"))


def censor_auto_mod_action(payload: MutableMapping[str, Any]) -> bool:
    """Strip user-text fields from ``AUTO_MODERATION_ACTION_EXECUTION`` without ``message_content``."""
    censored = False
    if payload.get("content"):
        payload["content"] = ""
        censored = True
    if payload.get("matched_content") is not None:
        payload["matched_content"] = None
        censored = True
    return censored


def missing_privileged_intents(declared: discord.Intents, approved: discord.Intents) -> list[str]:
    """Privileged intents the bot declared but the (simulated) portal has not approved."""
    return [name for name in PRIVILEGED_INTENTS if getattr(declared, name) and not getattr(approved, name)]


def censor_message(
    payload: MutableMapping[str, Any],
    bot_id: int,
    *,
    backend: BackendBase | None = None,
    exempt_root: bool = False,
) -> bool:
    """Project content access in place, independently assessing every reference.

    ``exempt_root`` grants contextual access to this message only. Backend
    facts disambiguate reply mentions and omitted guild/partial-update fields.
    Returns whether any content was removed; absent fields stay absent.
    Snapshot content inherits its containing forward's access; structural
    metadata is retained.
    """
    censored = False
    referenced = payload.get("referenced_message")
    if isinstance(referenced, MutableMapping):
        censored = censor_message(referenced, bot_id, backend=backend)
    if exempt_root or _content_exempt(payload, bot_id, backend):
        return censored
    censored = _censor_content(payload) or censored
    for snapshot in payload.get("message_snapshots") or ():
        message = snapshot.get("message")
        if isinstance(message, MutableMapping):
            censored = _censor_content(message) or censored
    return censored


def _censor_content(payload: MutableMapping[str, Any]) -> bool:
    censored = False
    if payload.get("content"):
        payload["content"] = ""
        censored = True
    for key in ("embeds", "attachments", "components"):
        if payload.get(key):
            payload[key] = []
            censored = True
    if payload.pop("poll", None) is not None:
        censored = True
    return censored


def _content_exempt(payload: Mapping[str, Any], bot_id: int, backend: BackendBase | None) -> bool:
    channel = message = None
    if backend is not None:
        try:
            channel_id = int(payload["channel_id"])
            channel = backend.channels.get(channel_id)
            message = backend.messages.get(channel_id, {}).get(int(payload.get("id", 0)))
        except (KeyError, TypeError, ValueError):
            pass
    if channel is not None:
        if channel.guild_id is None:
            return True
    elif "guild_id" in payload and payload["guild_id"] is None:
        return True
    bot_snowflake = str(bot_id)
    author = payload.get("author")
    if message is not None and message.author_id == bot_id:
        return True
    if isinstance(author, Mapping) and str(author.get("id")) == bot_snowflake:
        return True
    content = payload.get("content", message.content if message is not None else "") or ""
    components = payload.get("components", message.components if message is not None else []) or []
    text = f"{content}\n{component_mentions(components)}"
    if any(match == bot_snowflake for match in re.findall(r"<@!?(\d+)>", text)):
        return True
    if message is not None:
        return (
            message.reply_author_id == bot_id
            and not message.reply_author_interaction
            and message.allowed_mentions.replied_user
        )
    reference = payload.get("referenced_message")
    return (
        isinstance(reference, Mapping)
        and str((reference.get("author") or {}).get("id")) == bot_snowflake
        and reference.get("interaction_metadata") is None
        and any(
            isinstance(user, Mapping) and str(user.get("id")) == bot_snowflake
            for user in payload.get("mentions") or ()
        )
    )


def prune_guild_create(payload: MutableMapping[str, Any], intents: discord.Intents, bot_id: int) -> None:
    """Reduce GUILD_CREATE ``members`` to what the real gateway would inline.

    Discord sends only the connecting bot's own member in GUILD_CREATE; the
    rest arrives via member chunking (``members`` intent) — except that with
    the ``presences`` intent, small (non-large) guilds get the full member
    list inline (lazy-guild behaviour, which discord.py also relies on in
    ``_guild_needs_chunking``).
    """
    if intents.presences and not payload.get("large"):
        return
    bot_snowflake = str(bot_id)
    payload["members"] = [
        member
        for member in payload.get("members") or ()
        if str((member.get("user") or {}).get("id")) == bot_snowflake
    ]
