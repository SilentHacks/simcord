"""The Backend kernel: constructor, clock, event emitter, getters, permissions.

Split out from the historical monolithic ``Backend`` class. Every subsystem
mixin in this package inherits :class:`BackendBase`, so the genuinely
cross-cutting members defined here (the instance state, the virtual clock, the
gateway emitter, the universal getters and ``compute_permissions``) are
resolvable from all of them.
"""

from __future__ import annotations

import datetime
import heapq
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from itertools import islice
from typing import TYPE_CHECKING, Any

from sortedcontainers import SortedList

from ..._clock import Clock
from ..._payload import detach
from ...types import HttpLogEntry
from .. import errors, permissions, serializers
from .._deadlines import Deadlines, parse_deadline
from ..access import channel_accessible
from ..cdn import CdnStore
from ..models import (
    SKU,
    Channel,
    Entitlement,
    Guild,
    GuildEmoji,
    Interaction,
    Invite,
    Message,
    Role,
    StageInstance,
    Subscription,
    User,
    Webhook,
)

if TYPE_CHECKING:
    from discord.types.command import ApplicationCommandPermissions

# Snowflakes embed milliseconds since Discord's epoch; allocation never moves UTC.
_DISCORD_EPOCH = datetime.datetime(2015, 1, 1, tzinfo=datetime.UTC)
_MILLISECOND = datetime.timedelta(milliseconds=1)

EventListener = Callable[[str, Mapping[str, Any]], None]


class BackendBase:
    def __init__(self, *, clock: Clock | None = None) -> None:
        self.clock = clock if clock is not None else Clock()
        self._reserved_ids: set[int] = set()
        self._sequences: dict[int, int] = {}
        self.skus: dict[int, SKU] = {}
        self.entitlements: dict[int, Entitlement] = {}
        self.subscriptions: dict[int, Subscription] = {}
        self.users: dict[int, User] = {}
        self.guilds: dict[int, Guild] = {}
        self.channels: dict[int, Channel] = {}
        self.messages: dict[int, dict[int, Message]] = {}
        # Canonical mutation methods own these indexes; raw model/dict writes
        # to membership and scheduling fields are unsupported.
        self._message_ids: dict[tuple[int, int | None, bool], SortedList] = {}
        self._entitlement_users: dict[int, dict[int, Entitlement]] = {}
        self._entitlement_guilds: dict[int, dict[int, Entitlement]] = {}
        self._entitlement_ids: SortedList = SortedList()
        self._subscription_users: dict[int, SortedList] = {}
        self._poll_deadlines = Deadlines()
        self._event_deadlines = Deadlines()
        self._entitlement_deadlines = Deadlines()
        self._invite_deadlines = Deadlines()
        self._thread_deadlines = Deadlines()
        self._channel_order: dict[int, int] = {}
        self._guild_order: dict[int, int] = {}
        self._message_order: dict[int, int] = {}
        self._event_order: dict[int, int] = {}
        self._entitlement_order: dict[int, int] = {}
        self._invite_order: dict[str, int] = {}
        self._order_serial = 0
        #: (author, nonce) -> the latest message sent with it, oldest first.
        self._nonces: dict[tuple[int, str], Message] = {}
        self.webhooks: dict[int, Webhook] = {}
        self.webhook_tokens: dict[str, int] = {}
        self.dm_channels: dict[int, int] = {}  # user id -> channel id
        self.invites: dict[str, Invite] = {}  # code -> invite
        self.application_emojis: dict[int, GuildEmoji] = {}  # app-owned emojis (no guild)
        self.stage_instances: dict[int, StageInstance] = {}  # keyed by stage channel id
        self.commands: dict[
            int | None, dict[tuple[str, int], dict[str, Any]]
        ] = {}  # scope -> (name, type) -> command
        self.interactions: dict[int, Interaction] = {}
        self.interaction_tokens: dict[str, int] = {}
        # Per-(guild, command) application-command permission overrides.
        self.command_permissions: dict[tuple[int, int], list[ApplicationCommandPermissions]] = {}
        self.cdn = CdnStore()
        self.subscribers: list[EventListener] = []
        self.http_requests: list[HttpLogEntry] = []
        self._http_dispatch_depth = 0
        #: Interleaved record of everything that crossed either seam, in order:
        #: ("HTTP", "METHOD /path", body) and ("GATEWAY", event, payload).
        self.transcript: list[tuple[str, str, Any]] = []
        self.faults: list[dict[str, Any]] = []
        # JSON-friendly diagnostic records, independent of authorization decisions.
        self.permission_checks: list[dict[str, Any]] = []
        self.degradations: list[dict[str, Any]] = []
        self.permission_projection: Callable[..., None] | None = None
        #: Channels whose own CHANNEL_UPDATE is about to follow, so a change in what
        #: the bot can see must not announce them as well.
        self.awaiting_channel_update: set[int] = set()
        self.application_id: int = self.snowflake()
        self.bot_user: User = self.make_user("TestBot", bot=True)

    # ------------------------------------------------------------------ core

    def reserve_id(self, value: int) -> int:
        """Reserve an explicit identifier before any fixture mutation."""
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 1 << 64:
            raise errors.SetupError("id must be a positive 64-bit snowflake")
        if value in self._reserved_ids:
            raise errors.SetupError(f"id {value} is already reserved")
        self._reserved_ids.add(value)
        return value

    def _allocate_at(self, milliseconds: int) -> int:
        if not 0 <= milliseconds < 1 << 42:
            raise errors.SetupError("generated snowflake timestamp is outside the 64-bit range")
        sequence = self._sequences.get(milliseconds, 1 if milliseconds == 0 else 0)
        while sequence < 1 << 22:
            value = (milliseconds << 22) | sequence
            sequence += 1
            if value not in self._reserved_ids:
                self._sequences[milliseconds] = sequence
                self._reserved_ids.add(value)
                return value
        raise errors.SetupError("snowflake sequence exhausted at the current millisecond")

    def _timestamp_ms(self, at: datetime.datetime | None) -> int:
        if at is None:
            moment = self.clock.now()
        else:
            if not isinstance(at, datetime.datetime) or at.tzinfo is None or at.utcoffset() is None:
                raise errors.SetupError("created_at must be a timezone-aware datetime")
            moment = at.astimezone(datetime.UTC)
        return (moment - _DISCORD_EPOCH) // _MILLISECOND

    def snowflake(self, *, at: datetime.datetime | None = None) -> int:
        """Allocate at ``at`` (or current UTC), using all 22 low bits without advancing time."""
        return self._allocate_at(self._timestamp_ms(at))

    def snowflake_for_shard(
        self, shard_id: int, shard_count: int, *, at: datetime.datetime | None = None
    ) -> int:
        """Allocate at the latest millisecond <= ``at`` (or current UTC) belonging to this shard."""
        milliseconds = self._timestamp_ms(at)
        milliseconds -= (milliseconds - shard_id) % shard_count
        return self._allocate_at(milliseconds)

    def snowflake_age(self, value: int) -> datetime.timedelta:
        """How long ago an ID was made, from the creation time it holds."""
        return (self._timestamp_ms(None) - (value >> 22)) * _MILLISECOND

    def now_iso(self) -> str:
        return self.clock.now().isoformat()

    def iso_after(self, seconds: float) -> str:
        return (self.clock.now() + datetime.timedelta(seconds=seconds)).isoformat()

    def distinct_stamp(self, used: Iterable[str]) -> str:
        """The current time, moved a microsecond past the latest of ``used`` if they meet.

        Virtual time stands still between calls. Two rows with one stamp would let
        a list that pages by time skip the second.
        """
        now = self.clock.now()
        latest = max((datetime.datetime.fromisoformat(stamp) for stamp in used), default=None)
        if latest is not None and latest >= now:
            now = latest + datetime.timedelta(microseconds=1)
        return now.isoformat()

    def advance_clock(self, seconds: float) -> None:
        self.clock.advance(seconds)

    def project_permissions(self, guild_id: int | None, **scope: Any) -> None:
        """Project a committed permission mutation before exposing its state."""
        if self.permission_projection is not None and guild_id is not None:
            self.permission_projection(self, guild_id, **scope)

    def event_guild_id(self, event: str, payload: Mapping[str, Any]) -> int | None:
        # Application monetization events are shard-zero global, even for a guild owner.
        if event.startswith(("ENTITLEMENT_", "SUBSCRIPTION_")):
            return None
        guild_id = payload.get("guild_id")
        if guild_id is None and event in {"GUILD_CREATE", "GUILD_UPDATE", "GUILD_DELETE"}:
            guild_id = payload.get("id")
        if guild_id is not None:
            return int(guild_id)
        channel_id = payload.get("channel_id")
        if channel_id is not None and (channel := self.channels.get(int(channel_id))) is not None:
            return channel.guild_id
        return None

    def emit(self, event: str, payload: Mapping[str, Any]) -> None:
        if event not in {"GUILD_CREATE", "GUILD_DELETE"}:
            guild_id = self.event_guild_id(event, payload)
            if (
                guild_id is not None
                and (guild := self.guilds.get(guild_id)) is not None
                and guild.unavailable
            ):
                self.transcript.append(("DROPPED", event, f"guild {guild_id} is unavailable"))
                return
        envelope = detach(payload)
        # Without live consumers the first detached graph is already history.
        history = detach(envelope) if self.subscribers else envelope
        self.transcript.append(("GATEWAY", event, history))
        for listener in self.subscribers:
            listener(event, envelope)

    # ----------------------------------------------------------------- users

    def make_user(
        self,
        name: str,
        *,
        id: int | None = None,
        created_at: datetime.datetime | None = None,
        **fields: Any,
    ) -> User:
        """Create and register a user. ``fields`` are :class:`User` attributes
        (``bot``, ``system``, ``global_name``, ``discriminator``,
        ``public_flags``, ``avatar``); their defaults live on the model, not here."""
        if id is not None and created_at is not None:
            raise errors.SetupError("pass id or created_at, not both")
        user_id = self.reserve_id(id) if id is not None else self.snowflake(at=created_at)
        user = User(id=user_id, name=name, **fields)
        self.users[user.id] = user
        return user

    def edit_bot_profile(self, username: str) -> User:
        """Update the bot account and publish its new identity."""
        self.bot_user.name = username
        self.emit("USER_UPDATE", dict(serializers.user_payload(self.bot_user)))
        return self.bot_user

    def store_attachments(
        self, channel_id: int, attachments: Sequence[tuple[str, bytes]]
    ) -> list[dict[str, Any]]:
        """Store one fully staged batch; message sends defer installation until validation."""
        uploads = self.stage_attachments(channel_id, attachments)
        self.cdn.install_attachments(uploads)
        return [attachment for attachment, _ in uploads]

    def stage_attachments(
        self, channel_id: int, attachments: Sequence[tuple[str, bytes]]
    ) -> list[tuple[dict[str, Any], bytes]]:
        return [
            (self.cdn.prepare_attachment(self.snowflake(), channel_id, filename, data, None), data)
            for filename, data in attachments
        ]

    def get_user(self, user_id: int) -> User:
        try:
            return self.users[user_id]
        except KeyError:
            raise errors.unknown_user() from None

    # --------------------------------------------------------------- getters

    def get_guild(self, guild_id: int) -> Guild:
        try:
            return self.guilds[guild_id]
        except KeyError:
            raise errors.unknown_guild() from None

    def get_channel(self, channel_id: int) -> Channel:
        try:
            return self.channels[channel_id]
        except KeyError:
            raise errors.unknown_channel() from None

    def get_message(self, channel_id: int, message_id: int) -> Message:
        message = self.messages.get(channel_id, {}).get(message_id)
        if message is None:
            raise errors.unknown_message()
        return message

    def _schedule_poll(self, message: Message) -> None:
        poll = message.poll
        self._poll_deadlines.set(
            (message.channel_id, message.id),
            parse_deadline(poll.expiry) if poll is not None and not poll.finalized else None,
            (self._channel_order[message.channel_id], self._message_order[message.id]),
        )

    def _registration_order(self) -> int:
        self._order_serial += 1
        return self._order_serial

    @staticmethod
    def _message_owner(message: Message) -> int | None:
        if not message.is_ephemeral:
            return None
        value = ((message.interaction_metadata or {}).get("user") or {}).get("id")
        if value is None:
            return -1
        try:
            return int(value) if str(int(value)) == str(value) else -1
        except (TypeError, ValueError):
            return -1

    def _message_index_keys(self, message: Message) -> tuple[tuple[int, int | None, bool], ...]:
        owner = self._message_owner(message)
        return tuple(
            (message.channel_id, owner, pinned) for pinned in ((False, True) if message.pinned else (False,))
        )

    def _remove_message_index(self, message_id: int, keys: tuple[tuple[int, int | None, bool], ...]) -> None:
        for key in keys:
            values = self._message_ids.get(key)
            if values is not None:
                values.discard(message_id)
                if not values:
                    del self._message_ids[key]

    def _index_message(self, message: Message, *, remove: bool = False) -> None:
        keys = self._message_index_keys(message)
        if remove:
            self._remove_message_index(message.id, keys)
            return
        for key in keys:
            values = self._message_ids.get(key)
            if values is None:
                values = self._message_ids[key] = SortedList()
            values.add(message.id)

    def _message_buckets(self, channel_id: int, viewer_id: int | None, pinned: bool) -> list[SortedList]:
        owners = (None,) if viewer_id is None else (None, viewer_id)
        return [
            bucket
            for owner in owners
            if (bucket := self._message_ids.get((channel_id, owner, pinned))) is not None
        ]

    def iter_messages(
        self,
        channel_id: int,
        *,
        viewer_id: int | None = None,
        before: int | None = None,
        after: int | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        pinned: bool = False,
    ) -> Iterator[Message]:
        """Select live numeric order; callers retain live channel authorization."""
        streams = [
            bucket.irange(after, before, inclusive=(False, False), reverse=newest_first)
            for bucket in self._message_buckets(channel_id, viewer_id, pinned)
        ]
        ids = heapq.merge(*streams, reverse=newest_first)
        selected = ids if limit is None else islice(ids, max(0, limit))
        messages = self.messages.get(channel_id, {})
        return (messages[message_id] for message_id in selected)

    def select_messages(
        self,
        channel_id: int,
        *,
        viewer_id: int | None = None,
        before: int | None = None,
        after: int | None = None,
        limit: int | None = None,
        newest_first: bool = False,
        pinned: bool = False,
    ) -> list[Message]:
        return list(
            self.iter_messages(
                channel_id,
                viewer_id=viewer_id,
                before=before,
                after=after,
                limit=limit,
                newest_first=newest_first,
                pinned=pinned,
            )
        )

    def message_count(self, channel_id: int, *, viewer_id: int | None = None, pinned: bool = False) -> int:
        return sum(len(bucket) for bucket in self._message_buckets(channel_id, viewer_id, pinned))

    def message_position(
        self, channel_id: int, message_id: int, *, viewer_id: int | None = None, pinned: bool = False
    ) -> int:
        return sum(
            bucket.bisect_left(message_id) for bucket in self._message_buckets(channel_id, viewer_id, pinned)
        )

    def _drop_channel_messages(self, channel_id: int) -> None:
        keys: set[tuple[int, int | None, bool]] = set()
        for message in self.messages.pop(channel_id, {}).values():
            keys.update(self._message_index_keys(message))
            self._poll_deadlines.set((channel_id, message.id), None, ())
            self._message_order.pop(message.id, None)
        for key in keys:
            self._message_ids.pop(key, None)
        self._thread_deadlines.set(channel_id, None, ())
        self._channel_order.pop(channel_id, None)

    def get_role(self, guild_id: int, role_id: int) -> Role:
        role = self.get_guild(guild_id).roles.get(role_id)
        if role is None:
            raise errors.unknown_role()
        return role

    # ------------------------------------------------------------ permissions

    def compute_permissions(self, guild_id: int, user_id: int, channel_id: int | None = None) -> int:
        guild = self.get_guild(guild_id)
        channel = None
        if channel_id is not None:
            channel = self.get_channel(channel_id)
            if channel.guild_id != guild_id:
                raise errors.missing_access()
            # Threads inherit their parent channel's overwrites; resolve to it.
            parent_id = channel.permission_channel_id()
            if parent_id != channel_id:
                channel = self.get_channel(parent_id)
        return permissions.compute(guild, user_id, channel, now=self.clock.now())

    def has_permission_flags(
        self, guild_id: int | None, user_id: int, channel_id: int | None, *names: str
    ) -> bool:
        """Observe a nonthrowing bit check; callers must authorize channel access first."""
        perms = self.compute_permissions(guild_id, user_id, channel_id) if guild_id is not None else 0
        required = list(names) if guild_id is not None else []
        missing = [name for name in required if not perms & permissions.flag(name)]
        if user_id == self.bot_user.id:
            self.permission_checks.append(
                {
                    "actor_id": user_id,
                    "guild_id": guild_id,
                    "channel_id": channel_id,
                    "required": required,
                    "effective": perms,
                    "allowed": not missing,
                    "reason": "missing_permissions" if missing else None,
                    "missing": missing,
                }
            )
        return not missing

    def record_degradation(self, kind: str, **detail: Any) -> None:
        """Record a fidelity fallback; only Env.assert_no_degradations fails on it."""
        self.degradations.append({"kind": kind, **detail})

    def record_denial(self, reason: str, *, actor_id: int, **detail: Any) -> dict[str, Any] | None:
        """Record a bot-only non-permission authorization refusal."""
        if actor_id != self.bot_user.id:
            return None
        record = {"actor_id": actor_id, "reason": reason, **detail}
        self.transcript.append(("DENIAL", reason, record))
        return record

    def require_permissions(
        self,
        guild_id: int | None,
        user_id: int,
        channel_id: int | None,
        *names: str,
        denied_code: int = 50013,
        any_of: bool = False,
        require_view: bool = True,
    ) -> None:
        """Authorize normally, recording bot checks without changing Discord errors."""
        if denied_code not in (50013, 50001, 160002):
            raise ValueError("denied_code must be 50013, 50001 or 160002")
        bot = user_id == self.bot_user.id
        required = list(names) if guild_id is not None else []
        if (
            require_view
            and guild_id is not None
            and channel_id is not None
            and "view_channel" not in required
        ):
            required.insert(0, "view_channel")
        record: dict[str, Any] = {
            "actor_id": user_id,
            "guild_id": guild_id,
            "channel_id": channel_id,
            "required": required,
            "effective": None,
            "allowed": False,
            "reason": None,
            "missing": [],
        }
        try:
            if channel_id is not None and self.get_channel(channel_id).guild_id != guild_id:
                record["reason"] = "missing_access"
                raise errors.missing_access()
            perms = self.compute_permissions(guild_id, user_id, channel_id) if guild_id is not None else 0
            record["effective"] = perms
            if (
                require_view
                and channel_id is not None
                and not channel_accessible(self, channel_id, user_id, permissions_value=perms)
            ):
                record["reason"] = "missing_access"
                if not perms & permissions.flag("view_channel"):
                    record["missing"] = ["view_channel"]
                raise errors.missing_access()
            if guild_id is None:  # DMs: no guild permissions apply
                record["allowed"] = True
                return
            if user_id not in self.get_guild(guild_id).members:
                record["reason"] = "missing_access"
                raise errors.missing_access()
            missing = [name for name in names if not perms & permissions.flag(name)]
            failed = (bool(names) and len(missing) == len(names)) if any_of else bool(missing)
            record["missing"] = missing if failed else []
            if failed:
                record["reason"] = "missing_permissions"
                if denied_code == 160002:
                    raise errors.BackendError(
                        403, 160002, "Cannot reply without permission to read message history"
                    )
                raise errors.missing_access() if denied_code == 50001 else errors.missing_permissions()
            record["allowed"] = True
        except errors.BackendError as error:
            if bot:
                record["code"] = error.code
                record["reason"] = record["reason"] or (
                    "missing_access" if error.code == 50001 else "resource_unavailable"
                )
                if error.code in (50001, 50013, 160002):
                    error.__dict__["denial"] = record
                    self.transcript.append(("DENIAL", str(record["reason"]), record))
            raise
        finally:
            if bot:
                self.permission_checks.append(record)
