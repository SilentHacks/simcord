"""Feeds raw gateway payloads into discord.py's real event parsers.

This mirrors what ``DiscordWebSocket.received_message`` does after the
transport layer (decompression, sequence tracking): look up the parser for the
event type on the connection state and call it. Everything downstream —
parsing, caching, dispatching to user handlers — is real discord.py code.

Like the real gateway, delivery is gated on the bot's declared intents
(:mod:`simcord.intents`): events the bot did not subscribe to are dropped
(and recorded in the transcript), message content is censored without the
``message_content`` intent, and GUILD_CREATE carries only the members the
real gateway would inline — the rest arrives via member chunking, served by
:class:`FakeWebSocket`.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

import discord

from . import _dpy_internals
from . import intents as _intents
from ._payload import detach
from .backend import serializers
from .backend.access import channel_viewable
from .backend.errors import UnavailableGuildRequest
from .backend.models import EPHEMERAL_FLAG

if TYPE_CHECKING:
    from .backend import Backend

_log = logging.getLogger(__name__)

#: Chunk size of GUILD_MEMBERS_CHUNK on the real gateway.
_CHUNK_SIZE = 1000


class FakeGateway:
    def __init__(self, backend: Backend, connection_state: Any) -> None:
        self._backend = backend
        self._state = connection_state
        self._intents_cache: discord.Intents | None = None
        self._visible_channels: dict[int, set[int]] = {}
        self._visible_threads: dict[int, set[int]] = {}
        self._visible_voice: dict[int, dict[int, dict[str, Any]]] = {}
        self._pending: deque[tuple[Callable[[dict[str, Any]], None], dict[str, Any]]] = deque()

    @property
    def intents(self) -> discord.Intents:
        # Intents are fixed at client construction; cache the copy the
        # ConnectionState property hands out.
        cached = self._intents_cache
        if cached is None:
            cached = self._intents_cache = self._state.intents
        return cached

    def feed(self, event: str, payload: Mapping[str, Any]) -> None:
        self._feed(event, payload)
        if event == "READY":
            self._visible_voice.clear()
        guild_id = payload.get("id") if event == "GUILD_UPDATE" else payload.get("guild_id")
        if event == "GUILD_DELETE":
            guild_id = int(payload["id"])
            self._visible_channels.pop(guild_id, None)
            self._visible_threads.pop(guild_id, None)
            self._visible_voice.pop(guild_id, None)
            return
        if guild_id is None:
            return
        bot_id = self._backend.bot_user.id
        permission_event = event in {
            "CHANNEL_CREATE",
            "CHANNEL_UPDATE",
            "CHANNEL_DELETE",
            "GUILD_ROLE_CREATE",
            "GUILD_ROLE_UPDATE",
            "GUILD_ROLE_DELETE",
            "THREAD_CREATE",
            "THREAD_UPDATE",
            "THREAD_DELETE",
            "THREAD_MEMBERS_UPDATE",
            "GUILD_UPDATE",
        }
        if event in {"GUILD_MEMBER_UPDATE", "GUILD_MEMBER_ADD", "GUILD_MEMBER_REMOVE"}:
            permission_event = int(payload["user"]["id"]) == bot_id
        if event == "VOICE_STATE_UPDATE":
            permission_event = int(payload["user_id"]) == bot_id
        if permission_event:
            self._refresh_visibility(int(guild_id), event, payload)

    def _flush_pending(self) -> None:
        while self._pending:
            parser, payload = self._pending.popleft()
            parser(payload)

    def _feed(self, event: str, payload: Mapping[str, Any]) -> None:
        bot_id = self._backend.bot_user.id
        gate = _intents.required_intent(event, payload, bot_id=bot_id)
        if gate is not None and not getattr(self.intents, gate):
            # Real Discord never sends events outside the declared intents.
            # Record the drop so a confused test can explain itself.
            self._backend.transcript.append(("DROPPED", event, f"requires the {gate} intent"))
            _log.debug("Dropping %s: bot lacks the %s intent", event, gate)
            return
        if (reason := _intents.missing_event_permission(self._backend, event, payload, bot_id)) is not None:
            self._backend.transcript.append(("DROPPED", event, reason))
            _log.debug("Dropping %s: %s", event, reason)
            return
        try:
            parser = self._state.parsers[event]
        except KeyError:
            _log.debug("Ignoring unknown gateway event %s", event)
            return
        # Deep copy: discord.py may mutate the payload, the original is
        # backend state shared with other subscribers — and the intent
        # shaping below must not leak back into the backend either.
        mutable: dict[str, Any] = detach(dict(payload))
        if event == "THREAD_MEMBERS_UPDATE" and not self.intents.members:
            if not _intents.filter_thread_members_update(mutable, bot_id):
                self._backend.transcript.append(("DROPPED", event, "requires the members intent"))
                _log.debug("Dropping %s: other-member update requires the members intent", event)
                return
        if not self._project(event, mutable):
            self._backend.transcript.append(("DROPPED", event, "channel not visible to bot"))
            return
        if not self.intents.message_content:
            censored = False
            if event in ("MESSAGE_CREATE", "MESSAGE_UPDATE"):
                censored = _intents.censor_message(mutable, bot_id, backend=self._backend)
            elif event == "AUTO_MODERATION_ACTION_EXECUTION":
                censored = _intents.censor_auto_mod_action(mutable)
            elif event == "INTERACTION_CREATE":
                data = mutable.get("data") or {}
                if mutable.get("type") in (3, 5) and isinstance(mutable.get("message"), dict):
                    censored = _intents.censor_message(
                        mutable["message"], bot_id, backend=self._backend, exempt_root=True
                    )
                messages = (data.get("resolved") or {}).get("messages") or {}
                for message_id, message in messages.items():
                    selected = (
                        mutable.get("type") == 2
                        and data.get("type") == 3
                        and str(data.get("target_id")) == str(message_id)
                    )
                    censored |= _intents.censor_message(
                        message, bot_id, backend=self._backend, exempt_root=selected
                    )
            if censored:
                self._backend.transcript.append(
                    ("CENSORED", event, "content hidden: requires the message_content intent")
                )
        if event == "GUILD_CREATE":
            _intents.prune_guild_create(mutable, self.intents, bot_id)
            self._visible_voice[int(mutable["id"])] = {
                int(voice["user_id"]): detach({**voice, "guild_id": mutable["id"]})
                for voice in mutable.get("voice_states", [])
                if voice.get("channel_id") is not None
            }
        elif event == "VOICE_STATE_UPDATE":
            occupants = self._visible_voice.setdefault(int(mutable["guild_id"]), {})
            user_id = int(mutable["user_id"])
            if mutable.get("channel_id") is None:
                occupants.pop(user_id, None)
            else:
                occupants[user_id] = detach(mutable)
        # Snapshot authorization, projection and intent shaping at emission time.
        # Guild.create_* installs its REST result in the SDK cache, so only parser
        # delivery waits until afterward. Keep subsequent parser calls FIFO.
        if self._pending or (event == "CHANNEL_CREATE" and self._backend._http_dispatch_depth):
            if not self._pending:
                asyncio.get_running_loop().call_soon(self._flush_pending)
            self._pending.append((parser, mutable))
        else:
            parser(mutable)

    def _visible(self, channel_id: int) -> bool:
        return channel_viewable(self._backend, channel_id, self._backend.bot_user.id)

    def _obfuscate(self, payload: dict[str, Any], guild_id: int) -> None:
        # Live captures retain structural, slowmode and voice-limit metadata.
        # Other sensitive fields are neutralized; unspecified reductions remain
        # simulator policy rather than a claim of complete wire parity.
        kept = {
            "id",
            "type",
            "position",
            "parent_id",
            "guild_id",
            "rate_limit_per_user",
            "bitrate",
            "user_limit",
        }
        for key, value in payload.items():
            if key not in kept:
                payload[key] = (
                    []
                    if isinstance(value, list)
                    else False
                    if isinstance(value, bool)
                    else 0
                    if isinstance(value, int)
                    else None
                )
        payload["name"] = "___hidden___"
        payload["flags"] = 1 << 17
        payload["permission_overwrites"] = [
            {"id": str(guild_id), "type": 0, "allow": "0", "deny": str(discord.Permissions.view_channel.flag)}
        ]

    def _project(self, event: str, payload: dict[str, Any]) -> bool:
        # Interactions use a separate, unobfuscated Discord path.
        if event == "INTERACTION_CREATE":
            return True
        if event in {"GUILD_CREATE", "GUILD_UPDATE"}:
            guild_id = int(payload["id"])
            channels = payload.get("channels", [])
            visible = {int(c["id"]) for c in channels if self._visible(int(c["id"]))}
            if event == "GUILD_CREATE":
                self._visible_channels[guild_id] = visible
            for channel in channels:
                if int(channel["id"]) not in visible:
                    self._obfuscate(channel, guild_id)
            payload["threads"] = [
                t
                for t in payload.get("threads", [])
                if self._visible(int(t["id"])) and not t.get("thread_metadata", {}).get("archived", False)
            ]
            if event == "GUILD_CREATE":
                self._visible_threads[guild_id] = self._threads_in_view(guild_id)
            payload["voice_states"] = [
                v
                for v in payload.get("voice_states", [])
                if v.get("channel_id") is None or self._visible(int(v["channel_id"]))
            ]
            return True
        if event in {"MESSAGE_CREATE", "MESSAGE_UPDATE"}:
            if int(payload.get("flags") or 0) & EPHEMERAL_FLAG:
                author = payload.get("author")
                if not isinstance(author, Mapping) or str(author.get("id")) != str(self._backend.bot_user.id):
                    return False
                payload.pop("guild_id", None)
                payload.pop("member", None)
                return True
            referenced = payload.get("referenced_message")
            if isinstance(referenced, Mapping) and int(referenced.get("flags") or 0) & EPHEMERAL_FLAG:
                payload.pop("referenced_message", None)
        if event == "MESSAGE_DELETE":
            channel_id_raw = payload.get("channel_id")
            message_id_raw = payload.get("id")
            if channel_id_raw is not None and message_id_raw is not None:
                stored = self._backend.messages.get(int(channel_id_raw), {}).get(int(message_id_raw))
                if stored is not None and stored.is_ephemeral:
                    return False
        if event == "MESSAGE_DELETE_BULK":
            channel_id_raw = payload.get("channel_id")
            if channel_id_raw is not None and isinstance(payload.get("ids"), list):
                store = self._backend.messages.get(int(channel_id_raw), {})
                kept = [
                    mid
                    for mid in payload["ids"]
                    if not ((msg := store.get(int(mid))) is not None and msg.is_ephemeral)
                ]
                if not kept:
                    return False
                payload["ids"] = kept
        guild_id = payload.get("guild_id")
        if guild_id is None:
            return True
        if event == "VOICE_STATE_UPDATE":
            channel_id = payload.get("channel_id")
            if channel_id is not None and self._visible(int(channel_id)):
                return True
            previous = self._visible_voice.get(int(guild_id), {}).get(int(payload["user_id"]))
            if previous is None:
                return False
            # Only previously authorized data may accompany a departure. Never
            # copy the hidden destination's session, flags or member snapshot.
            payload.clear()
            payload.update(detach(previous))
            payload["channel_id"] = None
            return True
        if event in {"CHANNEL_CREATE", "CHANNEL_UPDATE", "CHANNEL_DELETE"}:
            channel_id = int(payload["id"])
            visible = (
                channel_id in self._visible_channels.get(int(guild_id), set())
                if event == "CHANNEL_DELETE"
                else self._visible(channel_id)
            )
            if not visible:
                self._obfuscate(payload, int(guild_id))
            return True
        if event == "THREAD_LIST_SYNC":
            payload["threads"] = [t for t in payload.get("threads", []) if self._visible(int(t["id"]))]
            ids = {t["id"] for t in payload["threads"]}
            payload["members"] = [m for m in payload.get("members", []) if m["id"] in ids]
            return True
        if event.startswith("THREAD_"):
            channel_id = int(payload["id"])
            if event == "THREAD_MEMBERS_UPDATE" and str(self._backend.bot_user.id) in payload.get(
                "removed_member_ids", ()
            ):
                # Always sent, even though leaving a private thread hides it.
                return True
            if event == "THREAD_DELETE":
                return channel_id in self._visible_threads.get(int(guild_id), set())
            return self._visible(channel_id)
        if event in {"GUILD_SCHEDULED_EVENT_USER_ADD", "GUILD_SCHEDULED_EVENT_USER_REMOVE"}:
            event_id_raw = payload.get("guild_scheduled_event_id")
            if event_id_raw is not None:
                guild = self._backend.guilds.get(int(guild_id))
                sched = guild.scheduled_events.get(int(event_id_raw)) if guild is not None else None
                if sched is not None and sched.channel_id is not None:
                    return self._visible(sched.channel_id)
        if event == "WEBHOOKS_UPDATE":
            return True
        channel_id = payload.get("channel_id")
        return channel_id is None or self._visible(int(channel_id))

    def _threads_in_view(self, guild_id: int) -> set[int]:
        guild = self._backend.guilds.get(guild_id)
        return {tid for tid in guild.thread_ids if self._visible(tid)} if guild is not None else set()

    def _refresh_visibility(self, guild_id: int, event: str, payload: Mapping[str, Any]) -> None:
        guild = self._backend.guilds.get(guild_id)
        if guild is None:
            return
        previous = self._visible_channels.get(guild_id, set())
        visible = {cid for cid in guild.channel_ids if self._visible(cid)}
        self._visible_channels[guild_id] = visible
        original = int(payload["id"]) if event.startswith("CHANNEL_") else None
        for channel_id in sorted(previous ^ visible):
            if channel_id in self._backend.awaiting_channel_update:
                continue
            if channel_id != original and channel_id in self._backend.channels:
                self._feed(
                    "CHANNEL_UPDATE",
                    serializers.channel_payload(self._backend, self._backend.channels[channel_id]),
                )
        # Archived threads count as seen, so that deleting one reaches the bot, but
        # only active ones are synced.
        thread_ids = self._threads_in_view(guild_id)
        previous_threads = self._visible_threads.get(guild_id, set())
        self._visible_threads[guild_id] = thread_ids
        active = {thread.id: thread for thread in self._backend.active_threads(guild_id)}
        # A sync also evicts cached threads after revocation. The documented
        # reveal sync is certain; using the same envelope for revocation is a
        # cache-safety inference pending a live reference capture.
        # The thread this event is about, and any deleted with its channel, are not
        # access changes: discord.py learns of them from the event itself.
        gained_or_lost = {tid for tid in previous_threads ^ thread_ids if tid in active}
        if event.startswith("THREAD_"):
            gained_or_lost.discard(int(payload["id"]))
        if gained_or_lost:
            threads = [thread for tid, thread in active.items() if tid in thread_ids]
            data = serializers.thread_list_payload(self._backend, threads)
            data["guild_id"] = str(guild_id)
            self._feed("THREAD_LIST_SYNC", data)
        occupants = self._visible_voice.get(guild_id, {})
        for snapshot in list(occupants.values()):
            if not self._visible(int(snapshot["channel_id"])):
                self._feed("VOICE_STATE_UPDATE", snapshot)
        for user_id, state in guild.voice_states.items():
            if state.channel_id is not None and self._visible(state.channel_id) and user_id not in occupants:
                self._feed("VOICE_STATE_UPDATE", serializers.voice_state_payload(self._backend, state))

    def deliver(self, event: str, payload: Mapping[str, Any]) -> None:
        """Deliver a connection-targeted event (e.g. a chunk response) ungated.

        Unlike :meth:`Backend.emit`, this reaches only this client — matching
        the real gateway, where REQUEST_GUILD_MEMBERS responses go to the
        requesting shard alone — but is still recorded in the transcript.
        """
        self._backend.transcript.append(("GATEWAY", event, payload))
        parser = self._state.parsers.get(event)
        if parser is not None:
            parser(detach(dict(payload)))


class FakeWebSocket:
    """The upstream half of the gateway: commands the bot sends to Discord.

    Installed as ``client.ws`` so discord.py's chunking machinery
    (``Guild.chunk()``, ``Guild.query_members()``, startup chunking with the
    ``members`` intent) works against the backend instead of hanging.
    """

    def __init__(
        self,
        backend: Backend,
        gateway: FakeGateway,
        bot_scope: Callable[[], AbstractContextManager[None]],
        *,
        shard_id: int,
    ) -> None:
        self._backend = backend
        self._gateway = gateway
        self._bot_scope = bot_scope
        self.shard_id = shard_id
        self.open = True

    @property
    def latency(self) -> float:
        return 0.0

    def is_ratelimited(self) -> bool:
        return False

    async def close(self, code: int = 1000) -> None:
        self.open = False
        self._gateway._visible_voice.clear()

    async def change_presence(self, *, activity: Any = None, status: Any = None, since: float = 0.0) -> None:
        # Presence is cosmetic for an offline bot under test; accept and drop.
        return

    async def request_chunks(
        self,
        guild_id: int,
        query: str | None = None,
        *,
        limit: int,
        user_ids: list[int] | None = None,
        presences: bool = False,
        nonce: str | None = None,
    ) -> None:
        """Answer REQUEST_GUILD_MEMBERS with GUILD_MEMBERS_CHUNK events.

        Implements the documented matching rules: ``user_ids`` lookup (with
        ``not_found`` for unknown ids), case-insensitive username/nick prefix
        ``query``, ``limit`` (0 = no limit), 1000 members per chunk, and
        ``presences`` when requested. The nonce is echoed so discord.py can
        resolve the matching ChunkRequest future.
        """
        guild = self._backend.guilds.get(guild_id)
        if guild is None:
            # The guild was removed before its chunk could be served (created and
            # then immediately left/deleted, racing discord.py's startup chunk).
            # Real Discord just never answers; deliver nothing, but still wake the
            # parked request below so the bot's chunk wrapper doesn't hang.
            self._schedule_chunks([], guild_id, nonce)
            return
        if guild.unavailable:
            _dpy_internals.resolve_pending_chunk(self._gateway._state, guild_id, nonce)
            raise UnavailableGuildRequest(guild_id, "REQUEST_GUILD_MEMBERS")
        members = list(guild.members.values())
        not_found: list[str] = []
        if user_ids:
            wanted = {int(uid) for uid in user_ids}
            members = [m for m in members if m.user_id in wanted]
            not_found = [str(uid) for uid in sorted(wanted - {m.user_id for m in members})]
        elif query:
            prefix = query.lower()
            members = [
                m
                for m in members
                if self._backend.users[m.user_id].name.lower().startswith(prefix)
                or (m.nick or "").lower().startswith(prefix)
            ]
        if limit:
            members = members[:limit]
        chunks = [members[i : i + _CHUNK_SIZE] for i in range(0, len(members), _CHUNK_SIZE)] or [[]]
        payloads: list[dict[str, Any]] = []
        for index, chunk in enumerate(chunks):
            payload: dict[str, Any] = {
                "guild_id": str(guild_id),
                "members": [serializers.member_payload(self._backend, guild, m) for m in chunk],
                "chunk_index": index,
                "chunk_count": len(chunks),
            }
            if presences:
                # No presence model in the backend: everyone is offline, which
                # is also what discord.py assumes when no presence is known.
                payload["presences"] = [
                    {
                        "user": {"id": str(m.user_id)},
                        "guild_id": str(guild_id),
                        "status": "offline",
                        "activities": [],
                        "client_status": {},
                    }
                    for m in chunk
                ]
            if index == 0 and not_found:
                payload["not_found"] = not_found
            if nonce:
                payload["nonce"] = nonce
            payloads.append(payload)
        # Deliver asynchronously, like a real gateway round-trip. discord.py
        # registers its ChunkRequest waiter only *after* request_chunks returns
        # — and under asyncio.wait_for (used by query_members/chunk_guild) that
        # registration is itself deferred to a freshly scheduled task. A plain
        # call_soon can therefore fire *before* the waiter exists, resolving
        # into thin air and hanging the caller (observed on Python 3.11, whose
        # wait_for schedules the inner task one tick later than 3.12+). Yielding
        # one loop iteration before delivering guarantees the waiter is in place
        # regardless of interpreter version.
        self._schedule_chunks(payloads, guild_id, nonce)

    def _schedule_chunks(self, payloads: list[dict[str, Any]], guild_id: int, nonce: str | None) -> None:
        # The runtime retains the gateway reply even if the driver owns the query.
        with self._bot_scope():
            asyncio.create_task(self._deliver_chunks(payloads, guild_id, nonce))  # noqa: RUF006

    async def _deliver_chunks(self, payloads: list[dict[str, Any]], guild_id: int, nonce: str | None) -> None:
        # Let the caller's ChunkRequest waiter register before we answer.
        await asyncio.sleep(0)
        # The payloads were snapshotted when the request was answered; the
        # deferred delivery may run a tick later than a member's departure
        # (whether before or after is interpreter-dependent — see request_chunks).
        # Reconcile against live membership so a since-departed member isn't
        # resurrected in the bot's cache by a stale chunk, the way a startup
        # chunk would re-add a member the test removed before settle ran.
        guild = self._backend.guilds.get(guild_id)
        if guild is not None:
            self._drop_departed_members(payloads, guild.members.keys())
        for payload in payloads:
            self._gateway.deliver("GUILD_MEMBERS_CHUNK", payload)
        # If the guild was removed mid-flight, discord.py dropped the chunk we
        # just delivered (its cache no longer has the guild) and left the request
        # parked; resolve it directly. A no-op on the normal path, where
        # discord.py has already resolved and removed the request itself.
        _dpy_internals.resolve_pending_chunk(self._gateway._state, guild_id, nonce)

    @staticmethod
    def _drop_departed_members(payloads: list[dict[str, Any]], present: Any) -> None:
        """Strip members no longer in ``present`` (live user ids) from each chunk.

        Filtering never adds members, so a query/user_ids/limit snapshot stays
        a subset of itself; it only removes anyone who left between snapshot and
        delivery. Presences are kept in lockstep with the members they describe.
        """
        for payload in payloads:
            members = payload["members"]
            kept = [m for m in members if int(m["user"]["id"]) in present]
            if len(kept) == len(members):
                continue
            payload["members"] = kept
            if "presences" in payload:
                payload["presences"] = [p for p in payload["presences"] if int(p["user"]["id"]) in present]


class FakeShard:
    """The small interface consumed by discord.py's public ``ShardInfo``."""

    def __init__(
        self,
        websocket: FakeWebSocket,
        dispatch: Any,
        reconnect: Callable[[int], None],
        bot_scope: Callable[[], AbstractContextManager[None]],
    ) -> None:
        self.ws = websocket
        self._dispatch = dispatch
        self._reconnect = reconnect
        self._bot_scope = bot_scope

    @property
    def id(self) -> int:
        return self.ws.shard_id

    async def close(self) -> None:
        await self.ws.close()

    async def disconnect(self) -> None:
        if not self.ws.open:
            return
        await self.close()
        with self._bot_scope():
            self._dispatch("shard_disconnect", self.id)

    async def reconnect(self) -> None:
        if self.ws.open:
            return
        self.ws.open = True
        with self._bot_scope():
            self._reconnect(self.id)


class ShardRouter:
    """Own fake shard connections and route each gateway event exactly once."""

    def __init__(
        self,
        backend: Backend,
        state: Any,
        dispatch: Any,
        shard_count: int,
        shard_ids: tuple[int, ...],
        bot_scope: Callable[[], AbstractContextManager[None]],
    ):
        self.shard_count = shard_count
        self.shard_ids = shard_ids
        self._backend = backend
        self._state = state
        self._pending_reconnects: set[int] = set()
        self._reconnect_work: asyncio.Handle | asyncio.Task[None] | None = None
        self.gateways = {shard_id: FakeGateway(backend, state) for shard_id in shard_ids}
        self.websockets = {
            shard_id: FakeWebSocket(backend, self.gateways[shard_id], bot_scope, shard_id=shard_id)
            for shard_id in shard_ids
        }
        self.shards = {
            shard_id: FakeShard(self.websockets[shard_id], dispatch, self._reconnect, bot_scope)
            for shard_id in shard_ids
        }

    def identify(self, shard_ids: tuple[int, ...], *, reconnecting: bool = False) -> None:
        guilds: dict[int, list[int]] = {shard_id: [] for shard_id in shard_ids}
        for guild in self._backend.guilds.values():
            shard_id = (guild.id >> 22) % self.shard_count
            if shard_id in guilds:
                guilds[shard_id].append(guild.id)

        with _dpy_internals.ready_backfill(self._state, shard_ids):
            for shard_id, current in guilds.items():
                gateway = self.gateways[shard_id]
                # READY and its backfill must reach the parsers in this batch,
                # even if a REST-driven CHANNEL_CREATE was deferred earlier.
                gateway._flush_pending()
                if reconnecting:
                    current_ids = set(current)
                    for cached in self._state.guilds:
                        if cached.shard_id == shard_id and cached.id not in current_ids:
                            gateway.feed("GUILD_DELETE", {"id": str(cached.id)})
                gateway.feed(
                    "READY",
                    {
                        "v": 10,
                        "user": dict(serializers.user_payload(self._backend.bot_user)),
                        "guilds": [
                            {"id": str(guild_id), "unavailable": True}
                            for guild_id in current
                            if guild_id in self._backend.guilds
                        ]
                        if gateway.intents.guilds
                        else [],
                        "session_id": f"simcord-session-{shard_id}",
                        "resume_gateway_url": "wss://simcord.invalid",
                        "shard": [shard_id, self.shard_count],
                        "application": {"id": str(self._backend.application_id), "flags": 0},
                    },
                )
            for shard_id, current in guilds.items():
                for guild_id in current:
                    guild = self._backend.guilds.get(guild_id)
                    if guild is not None:
                        self._backend.emit_guild_availability(guild)
                self.gateways[shard_id]._flush_pending()

    def _reconnect(self, shard_id: int) -> None:
        self._pending_reconnects.add(shard_id)
        if self._reconnect_work is None:
            # A connect handler can re-enter here before the READY parser has
            # installed its tasks, including under an eager task factory.
            self._reconnect_work = asyncio.get_running_loop().call_soon(self._start_reconnects)

    def _start_reconnects(self) -> None:
        task = asyncio.create_task(self._drain_reconnects())
        if not task.done():
            self._reconnect_work = task

    async def _drain_reconnects(self) -> None:
        try:
            while self._pending_reconnects:
                await _dpy_internals.wait_for_shard_backfill(self._state)
                shard_ids = tuple(
                    shard_id
                    for shard_id in self.shard_ids
                    if shard_id in self._pending_reconnects and self.websockets[shard_id].open
                )
                self._pending_reconnects.clear()
                if shard_ids:
                    self.identify(shard_ids, reconnecting=True)
        finally:
            self._reconnect_work = None

    def feed(self, event: str, payload: Mapping[str, Any]) -> None:
        shard_id = self._event_shard_id(event, payload)
        gateway = self.gateways.get(shard_id)
        if (
            gateway is not None
            and shard_id not in self._pending_reconnects
            and self.websockets[shard_id].open
        ):
            gateway.feed(event, payload)

    def _event_shard_id(self, event: str, payload: Mapping[str, Any]) -> int:
        guild_id = self._backend.event_guild_id(event, payload)
        return (guild_id >> 22) % self.shard_count if guild_id is not None else 0
