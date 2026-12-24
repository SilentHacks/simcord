"""Channels, threads and stage instances — one mutation cluster."""

from __future__ import annotations

import datetime
from collections.abc import Iterable, Mapping
from dataclasses import fields as dataclass_fields
from typing import TYPE_CHECKING, Any, cast

from ...components import ComponentValidationError, check_attachment_references, resolve_attachment_references
from ...enums import ChannelType, MessageType
from .. import errors, serializers
from ..models import (
    AUTO_ARCHIVE_DURATIONS,
    HAS_THREAD_FLAG,
    PINNED_FLAG,
    Channel,
    Message,
    Overwrite,
    StageInstance,
    ThreadMetadata,
)
from .base import BackendBase

if TYPE_CHECKING:
    from ..state import Backend

#: The kinds of thread each kind of channel can hold.
_THREADS_IN: dict[int, tuple[ChannelType, ...]] = {
    ChannelType.TEXT: (ChannelType.PUBLIC_THREAD, ChannelType.PRIVATE_THREAD),
    ChannelType.NEWS: (ChannelType.NEWS_THREAD,),
    ChannelType.FORUM: (ChannelType.PUBLIC_THREAD,),
}


class ChannelMixin(BackendBase):
    # -------------------------------------------------------------- channels

    def create_channel(
        self,
        guild_id: int | None,
        name: str | None,
        *,
        type: int = ChannelType.TEXT,
        overwrites: list[Overwrite] | None = None,
        announce: bool = True,
        **fields: Any,
    ) -> Channel:
        if type == ChannelType.FORUM:
            fields.setdefault("default_auto_archive_duration", 4320)  # as recorded
        channel = Channel(
            id=self.snowflake(),
            type=type,
            name=name,
            guild_id=guild_id,
            overwrites=overwrites or [],
            **fields,
        )
        self.channels[channel.id] = channel
        self._channel_order[channel.id] = self._registration_order()
        self.messages[channel.id] = {}
        if guild_id is not None:
            guild = self.get_guild(guild_id)
            # A caller may pin an explicit position (create_text_channel(position=));
            # otherwise the channel lands at the end of the existing ordering.
            if "position" not in fields:
                channel.position = len(guild.channel_ids)
            guild.channel_ids.append(channel.id)
            self.project_permissions(guild_id, channel_id=channel.id, announce=False)
            if announce:
                self.emit("CHANNEL_CREATE", serializers.channel_payload(self, channel))
        return channel

    def delete_channel(self, channel_id: int) -> None:
        channel = self.get_channel(channel_id)
        if channel.type == ChannelType.DM:
            # A DM is only closed: opening it again gives the same conversation back.
            self.emit("CHANNEL_DELETE", dict(serializers.channel_payload(self, channel)))
            return
        guild = self.get_guild(channel.guild_id) if channel.guild_id is not None else None
        # Deleting a category detaches its children first so listeners on both
        # CHANNEL_UPDATE and CHANNEL_DELETE observe consistent cache state.
        if guild is not None and channel.type == ChannelType.CATEGORY:
            for cid in list(guild.channel_ids):
                child = self.channels.get(cid)
                if child is not None and child.parent_id == channel_id:
                    child.parent_id = None
                    self.announce_channel_update(child.id)
        # Deleting a stage channel closes any live stage instance on it (firing
        # STAGE_INSTANCE_DELETE) so it does not outlive its channel.
        if channel_id in self.stage_instances:
            self.delete_stage_instance(channel_id)
        # Disconnect any voice occupants before removing the channel so
        # VOICE_STATE_UPDATE (channel_id=None) clears discord.py's cache first.
        backend = cast("Backend", self)
        if guild is not None:
            for user_id, state in list(guild.voice_states.items()):
                if state.channel_id == channel_id:
                    backend.set_voice_state(guild.id, user_id, None)
        payload = cast("dict[str, Any]", serializers.channel_payload(self, channel))
        if channel.is_thread:
            payload = {key: payload[key] for key in ("id", "guild_id", "parent_id", "type")}
            source = self.messages.get(channel.parent_id or 0, {}).get(channel_id)
            if source is not None:
                source.flags &= ~HAS_THREAD_FLAG
        removed_ids = {channel_id}
        if guild is not None and not channel.is_thread:
            # Drop child threads without emitting extra THREAD_DELETE events:
            # discord.py's parse_channel_delete already evicts them on CHANNEL_DELETE.
            for tid in list(guild.thread_ids):
                thread = self.channels.get(tid)
                if thread is not None and thread.parent_id == channel_id:
                    removed_ids.add(tid)
                    del self.channels[tid]
                    self._drop_channel_messages(tid)
                    guild.thread_ids.remove(tid)
            # Drop scheduled events bound to this channel (discord.py evicts them
            # on CHANNEL_DELETE for voice/stage channels).
            for event in list(guild.scheduled_events.values()):
                if event.channel_id == channel_id:
                    del guild.scheduled_events[event.id]
                    self._event_deadlines.set((guild.id, event.id), None, ())
                    self._event_order.pop(event.id, None)
        del self.channels[channel_id]
        self._drop_channel_messages(channel_id)
        # Drop webhooks and invites bound to the deleted channel (or its threads).
        # Keep webhook synthetic users in self.users so historical messages still serialize.
        for webhook in list(self.webhooks.values()):
            if webhook.channel_id in removed_ids:
                backend._drop_webhook(webhook)
        for code, invite in list(self.invites.items()):
            if invite.channel_id in removed_ids:
                backend._drop_invite(code, emit=False)
        if guild is not None:
            if channel.id in guild.channel_ids:
                guild.channel_ids.remove(channel.id)
            if channel.id in guild.thread_ids:
                guild.thread_ids.remove(channel.id)
            for attr in (
                "afk_channel_id",
                "system_channel_id",
                "rules_channel_id",
                "public_updates_channel_id",
            ):
                if getattr(guild, attr) == channel_id:
                    setattr(guild, attr, None)
            for rule in guild.auto_mod_rules.values():
                if any(cid in removed_ids for cid in rule.exempt_channels):
                    rule.exempt_channels = [cid for cid in rule.exempt_channels if cid not in removed_ids]
                if any(
                    int(action["metadata"]["channel_id"]) in removed_ids
                    for action in rule.actions
                    if (action.get("metadata") or {}).get("channel_id") is not None
                ):
                    rule.actions = [
                        action
                        for action in rule.actions
                        if (action.get("metadata") or {}).get("channel_id") is None
                        or int(action["metadata"]["channel_id"]) not in removed_ids
                    ]
            for key in [k for k in self.command_permissions if k[0] == guild.id]:
                entries = self.command_permissions[key]
                if not entries:
                    continue
                filtered = [
                    entry
                    for entry in entries
                    if not (int(entry["type"]) == 3 and int(entry["id"]) in removed_ids)
                ]
                if len(filtered) != len(entries):
                    if filtered:
                        self.command_permissions[key] = filtered
                    else:
                        del self.command_permissions[key]
        self.emit("THREAD_DELETE" if channel.is_thread else "CHANNEL_DELETE", dict(payload))

    def announce_channel_update(self, channel_id: int) -> None:
        channel = self.get_channel(channel_id)
        self.project_permissions(channel.guild_id, channel_id=channel_id)
        event = "THREAD_UPDATE" if channel.is_thread else "CHANNEL_UPDATE"
        self.emit(event, serializers.channel_payload(self, channel))

    def announce_typing(self, channel_id: int, user_id: int) -> None:
        channel = self.get_channel(channel_id)
        payload: dict[str, Any] = {
            "channel_id": str(channel_id),
            "user_id": str(user_id),
            "timestamp": int(self.clock.now().timestamp()),
        }
        if channel.guild_id is not None:
            guild = self.get_guild(channel.guild_id)
            payload["guild_id"] = str(guild.id)
            payload["member"] = serializers.member_payload(self, guild, guild.members[user_id])
        self.emit("TYPING_START", payload)

    def edit_channel(
        self,
        channel_id: int,
        changes: Mapping[str, Any],
        *,
        overwrites: list[Overwrite] | None = None,
        thread_metadata: Mapping[str, Any] | None = None,
    ) -> Channel:
        """Apply field/overwrite changes to a channel and announce the update."""
        channel = self.get_channel(channel_id)
        allowed = {field.name for field in dataclass_fields(Channel)}
        unsupported = sorted(set(changes) - allowed)
        if unsupported:
            raise ValueError(f"Unsupported channel field(s): {', '.join(unsupported)}")
        old_name = channel.name
        was_archived = channel.thread_metadata is not None and channel.thread_metadata.archived
        was_pinned = channel.flags & PINNED_FLAG
        for attr, value in changes.items():
            setattr(channel, attr, value)
        if overwrites is not None:
            channel.overwrites = overwrites
        if channel.thread_metadata is not None:
            meta = channel.thread_metadata
            old = (meta.archived, meta.auto_archive_duration)
            for attr, value in (thread_metadata or {}).items():
                setattr(meta, attr, value)
            if meta.archived:
                channel.flags &= ~PINNED_FLAG
            restamped = (meta.archived, meta.auto_archive_duration) != old
            if restamped or channel.flags & PINNED_FLAG != was_pinned:
                self.schedule_archive(channel)
            if restamped:
                siblings = self.archived_threads(channel.parent_id or 0, types=(channel.type,))
                meta.archive_timestamp = self.distinct_stamp(
                    thread.thread_metadata.archive_timestamp
                    for thread in siblings
                    if thread.thread_metadata is not None and thread is not channel
                )
        self.announce_channel_update(channel.id)
        bot_id = self.bot_user.id
        if (
            was_archived
            and channel.thread_metadata is not None
            and not channel.thread_metadata.archived
            and bot_id in channel.thread_members
        ):
            member = serializers.thread_member_payload(channel, bot_id)
            self.emit("THREAD_MEMBER_UPDATE", {**member, "guild_id": str(channel.guild_id)})
        if channel.is_thread and old_name != channel.name:
            cast("Backend", self).create_system_message(
                channel.id,
                MessageType.CHANNEL_NAME_CHANGE,
                self.bot_user.id,
            )
        return channel

    def schedule_archive(self, channel: Channel) -> None:
        """Restart the wait before a thread archives itself; a pinned post never does."""
        meta = channel.thread_metadata
        if meta is None:
            return
        waiting = not meta.archived and not channel.flags & PINNED_FLAG
        self._thread_deadlines.set(
            channel.id,
            self.clock.now() + datetime.timedelta(minutes=meta.auto_archive_duration) if waiting else None,
            (self._channel_order[channel.id],),
        )

    def next_archive_deadline(self) -> datetime.datetime | None:
        return self._thread_deadlines.next()

    def archive_idle_threads(self) -> None:
        """Archive the threads whose wait has passed on the virtual clock."""
        with self._thread_deadlines.due(self.clock.now()) as due:
            for thread_id in due:
                self.edit_channel(thread_id, {}, thread_metadata={"archived": True})

    def reorder_channels(self, guild_id: int, updates: Iterable[Mapping[str, Any]]) -> None:
        """Apply ``{id, position, parent_id?, lock_permissions?}`` updates from the bulk-move endpoint.

        discord.py routes any position-carrying channel move through
        ``PATCH /guilds/{id}/channels`` (sending the whole sibling ordering), and
        attaches ``parent_id``/``lock_permissions`` to the moved channel.
        When ``lock_permissions`` is true and the channel has a parent category,
        overwrites are synced to a copy of the parent category's overwrites.
        """
        changed: list[Channel] = []
        for item in updates:
            channel = self.channels.get(int(item["id"]))
            if channel is None or channel.guild_id != guild_id:
                continue
            moved = False
            if item.get("position") is not None and channel.position != int(item["position"]):
                channel.position = int(item["position"])
                moved = True
            if "parent_id" in item:
                new_parent = int(item["parent_id"]) if item["parent_id"] is not None else None
                if channel.parent_id != new_parent:
                    channel.parent_id = new_parent
                    moved = True
            if item.get("lock_permissions") is True and channel.parent_id is not None:
                parent = self.channels.get(channel.parent_id)
                if parent is not None and parent.guild_id == guild_id:
                    synced = [Overwrite(o.target_id, o.type, o.allow, o.deny) for o in parent.overwrites]
                    if channel.overwrites != synced:
                        channel.overwrites = synced
                        moved = True
            if moved:
                changed.append(channel)
        for channel in changed:
            self.announce_channel_update(channel.id)

    # ---------------------------------------------------------- thread members

    def get_thread(self, channel_id: int) -> Channel:
        """Fetch a channel that must be a thread, else fail like real Discord (50024)."""
        channel = self.get_channel(channel_id)
        if not channel.is_thread:
            raise errors.cannot_execute_on_channel_type()
        return channel

    def require_thread_mutable(
        self, channel_id: int, actor_id: int, *, sending: bool = False, editing: bool = False
    ) -> None:
        """Validate thread state without mutating it or affecting ordinary channels.

        An archived thread only takes new messages. A locked one takes new messages
        and edits from moderators alone, but anyone may still react and delete.
        """
        channel = self.get_channel(channel_id)
        meta = channel.thread_metadata
        if not channel.is_thread or meta is None:
            return
        if not sending and meta.archived:
            raise errors.BackendError(400, 50083, "Thread is archived")
        if (sending or editing) and meta.locked:
            self.require_permissions(
                channel.guild_id, actor_id, channel.id, "manage_threads", denied_code=50001
            )

    def add_thread_member(self, thread_id: int, user_id: int, *, actor_id: int | None = None) -> Channel:
        """Add a member; ``actor_id`` names whoever added them, if not themselves."""
        thread = self.get_thread(thread_id)
        if user_id in thread.thread_members:
            return thread
        guild = self.get_guild(thread.guild_id)  # type: ignore[arg-type]
        member = cast("Backend", self).get_member(guild.id, user_id)
        thread.thread_members[user_id] = self.now_iso()
        self._announce_thread_members(
            thread,
            added_members=[
                {
                    **serializers.thread_member_payload(thread, user_id),
                    "member": serializers.member_payload(self, guild, member),
                    "presence": None,
                }
            ],
        )
        if user_id == self.bot_user.id:
            self.emit("THREAD_CREATE", serializers.channel_payload(self, thread))
        self._announce_thread_recipient(thread, MessageType.RECIPIENT_ADD, user_id, actor_id)
        return thread

    def remove_thread_member(self, thread_id: int, user_id: int, *, actor_id: int | None = None) -> Channel:
        """Remove a member; ``actor_id`` names whoever removed them, if not themselves."""
        thread = self.get_thread(thread_id)
        if thread.thread_members.pop(user_id, None) is not None:
            self._announce_thread_members(thread, removed_member_ids=[str(user_id)])
            self._announce_thread_recipient(thread, MessageType.RECIPIENT_REMOVE, user_id, actor_id)
        return thread

    def _announce_thread_members(self, thread: Channel, **change: Any) -> None:
        self.emit(
            "THREAD_MEMBERS_UPDATE",
            {
                "id": str(thread.id),
                "guild_id": str(thread.guild_id),
                "member_count": min(len(thread.thread_members), 50),
                **change,
            },
        )

    def _announce_thread_recipient(
        self, thread: Channel, kind: MessageType, user_id: int, actor_id: int | None
    ) -> None:
        """Post the notice a thread shows when someone else adds or removes a member."""
        if actor_id is not None and actor_id != user_id:
            cast("Backend", self).create_system_message(thread.id, kind, actor_id, recipient_id=user_id)

    def active_threads(self, guild_id: int) -> list[Channel]:
        guild = self.get_guild(guild_id)
        return [
            t
            for tid in guild.thread_ids
            if (t := self.channels.get(tid)) is not None
            and t.thread_metadata is not None
            and not t.thread_metadata.archived
        ]

    def archived_threads(self, channel_id: int, *, types: Iterable[int]) -> list[Channel]:
        kinds = tuple(types)
        return [
            t
            for t in self.channels.values()
            if t.parent_id == channel_id
            and t.type in kinds
            and t.thread_metadata is not None
            and t.thread_metadata.archived
        ]

    def set_overwrite(self, channel_id: int, overwrite: Overwrite) -> None:
        """Add or replace a single permission overwrite and announce the update."""
        channel = self.get_channel(channel_id)
        channel.overwrites = [o for o in channel.overwrites if o.target_id != overwrite.target_id]
        channel.overwrites.append(overwrite)
        self.announce_channel_update(channel.id)

    def delete_overwrite(self, channel_id: int, target_id: int) -> None:
        """Remove a permission overwrite and announce the update."""
        channel = self.get_channel(channel_id)
        channel.overwrites = [o for o in channel.overwrites if o.target_id != target_id]
        self.announce_channel_update(channel.id)

    def get_dm_channel(self, user_id: int) -> Channel:
        self.get_user(user_id)
        if user_id in self.dm_channels:
            return self.channels[self.dm_channels[user_id]]
        channel = self.create_channel(None, None, type=ChannelType.DM)
        channel.recipient_ids = [user_id]
        self.dm_channels[user_id] = channel.id
        return channel

    def create_thread(
        self,
        parent_id: int,
        name: str,
        owner_id: int,
        *,
        type: int = ChannelType.PUBLIC_THREAD,
        auto_archive_duration: int | None = None,
        message_id: int | None = None,
        applied_tags: Iterable[int] = (),
        rate_limit_per_user: int | None = None,
        invitable: bool = True,
        broadcast: bool = True,
    ) -> Channel:
        """Start a thread; what the creator leaves out comes from the parent's defaults."""
        if type not in (ChannelType.NEWS_THREAD, ChannelType.PUBLIC_THREAD, ChannelType.PRIVATE_THREAD):
            raise errors.invalid_form_body("type must be a thread channel type")
        parent = self.get_channel(parent_id)
        if parent.type == ChannelType.NEWS and type == ChannelType.PUBLIC_THREAD:
            type = ChannelType.NEWS_THREAD
        if type not in _THREADS_IN.get(parent.type, ()):
            raise errors.cannot_execute_on_channel_type()
        if message_id in self.channels:
            raise errors.BackendError(400, 160004, "A thread has already been created for this message")
        guild = self.get_guild(parent.guild_id)  # type: ignore[arg-type]
        if auto_archive_duration is None:
            auto_archive_duration = parent.default_auto_archive_duration or 1440
        if rate_limit_per_user is None:
            rate_limit_per_user = parent.default_thread_rate_limit_per_user
        now = self.now_iso()
        thread = Channel(
            id=message_id or self.snowflake(),
            type=type,
            name=name,
            guild_id=parent.guild_id,
            parent_id=parent_id,
            owner_id=owner_id,
            applied_tags=list(applied_tags),
            rate_limit_per_user=rate_limit_per_user,
            thread_metadata=ThreadMetadata(
                auto_archive_duration=auto_archive_duration,
                archive_timestamp=now,
                create_timestamp=now,
                invitable=invitable,
            ),
        )
        if owner_id not in self.webhooks:  # a webhook can start a post but not join it
            thread.thread_members[owner_id] = now
        self.channels[thread.id] = thread
        self._channel_order[thread.id] = self._registration_order()
        self.messages.setdefault(thread.id, {})
        guild.thread_ids.append(thread.id)
        self.schedule_archive(thread)
        if not broadcast:
            return thread
        backend = cast("Backend", self)
        source = self.messages.get(parent_id, {}).get(thread.id)
        if source is not None:
            source.flags |= HAS_THREAD_FLAG
            # Discord lists only Thread Create and Message Update for this request,
            # so the starter arrives without a Message Create.
            backend.create_system_message(
                thread.id,
                MessageType.THREAD_STARTER_MESSAGE,
                owner_id,
                referenced_channel_id=parent_id,
                referenced_message_id=source.id,
                broadcast=False,
            )
        self.announce_thread_create(thread)
        if source is not None:
            self.emit("MESSAGE_UPDATE", dict(serializers.message_payload(self, source)))
        if type == ChannelType.PUBLIC_THREAD:
            backend.create_system_message(
                parent_id, MessageType.THREAD_CREATED, owner_id, target_channel_id=thread.id
            )
        return thread

    def create_forum_post(
        self,
        forum_id: int,
        name: str,
        starter: Message,
        *,
        uploads: Iterable[tuple[str, bytes, str | None]] = (),
        auto_archive_duration: int | None = None,
        rate_limit_per_user: int | None = None,
        applied_tags: Iterable[int] = (),
        broadcast: bool = True,
    ) -> tuple[Channel, Message]:
        """Prepare the mandatory starter and all forum state before publishing."""
        backend = cast("Backend", self)
        forum = self.get_channel(forum_id)
        if forum.type != ChannelType.FORUM or forum.guild_id is None:
            raise errors.cannot_execute_on_channel_type()
        self.get_guild(forum.guild_id)
        if not isinstance(name, str) or not 1 <= len(name) <= 100:
            raise errors.invalid_form_body("name must be between 1 and 100 characters")
        if auto_archive_duration not in (None, *AUTO_ARCHIVE_DURATIONS):
            raise errors.invalid_form_body("Invalid auto_archive_duration")
        tags = list(applied_tags)
        if forum.flags & 16 and not tags:
            raise errors.BackendError(400, 40067, "A tag is required to create a forum post in this channel")
        self.require_known_tags(forum, tags)
        if starter.channel_id != forum_id or starter.author_id not in (self.bot_user.id, starter.webhook_id):
            raise errors.invalid_form_body("Invalid forum starter")
        # A reply to a message in the parent forum cannot become a reply in a
        # newly created thread. Forward references retain their source channel.
        if starter.reference is not None and starter.reference["type"] == 0:
            raise errors.invalid_form_body("Forum starters cannot be replies")
        if starter.reference is not None and starter.reference["type"] == 1:
            self.require_permissions(forum.guild_id, starter.author_id, forum.id, "send_messages_in_threads")
        upload_list = list(uploads)
        if len(upload_list) != len(starter.attachments) or any(
            not isinstance(filename, str)
            or not isinstance(data, bytes)
            or (description is not None and not isinstance(description, str))
            for filename, data, description in upload_list
        ):
            raise errors.invalid_form_body("Invalid forum uploads")
        try:
            check_attachment_references(starter.components, starter.attachments)
        except (ComponentValidationError, TypeError, ValueError) as exc:
            raise errors.invalid_form_body(str(exc)) from exc

        thread_id = starter.id  # Discord gives a post and its first message one ID
        staged = [
            (self.cdn.prepare_attachment(self.snowflake(), thread_id, filename, data, description), data)
            for filename, data, description in upload_list
        ]
        attachments = [attachment for attachment, _ in staged]
        starter.components = resolve_attachment_references(starter.components, attachments, owned=True)
        thread = self.create_thread(
            forum_id,
            name,
            starter.author_id,
            auto_archive_duration=auto_archive_duration,
            applied_tags=tags,
            rate_limit_per_user=rate_limit_per_user,
            message_id=thread_id,
            broadcast=False,
        )
        starter.channel_id = thread.id
        starter.attachments = attachments
        self.cdn.install_attachments(staged)
        backend.commit_message(starter, broadcast=False)
        forum.last_message_id = thread.id
        self.announce_thread_create(thread)
        if broadcast:
            backend.announce_message_create(starter)
        return thread, starter

    @staticmethod
    def require_known_tags(forum: Channel, tags: list[int]) -> None:
        """Refuse tags a post in ``forum`` cannot have."""
        available = {int(tag["id"]) for tag in forum.available_tags if tag.get("id") is not None}
        if len(tags) > 5 or any(tag not in available for tag in tags):
            raise errors.invalid_form_body("applied_tags: Unknown or excessive tags")

    @staticmethod
    def moderated_tags(forum: Channel) -> set[int]:
        """The tags only a moderator may add to or remove from a post."""
        return {int(tag["id"]) for tag in forum.available_tags if tag.get("moderated")}

    def announce_thread_create(self, thread: Channel) -> None:
        payload = cast("dict[str, Any]", serializers.channel_payload(self, thread))
        payload["newly_created"] = True
        self.emit("THREAD_CREATE", payload)

    # ------------------------------------------------------- stage instances

    def create_stage_instance(
        self,
        channel_id: int,
        topic: str,
        *,
        privacy_level: int = 2,
        scheduled_event_id: int | None = None,
    ) -> StageInstance:
        channel = self.get_channel(channel_id)
        if channel.type != ChannelType.STAGE_VOICE:
            raise errors.cannot_execute_on_channel_type()
        if channel_id in self.stage_instances:
            # One live instance per stage channel; real Discord returns 400 / 150006.
            raise errors.BackendError(400, 150006, "The Stage is already open")
        instance = StageInstance(
            id=self.snowflake(),
            guild_id=channel.guild_id,  # type: ignore[arg-type]
            channel_id=channel_id,
            topic=topic,
            privacy_level=privacy_level,
            scheduled_event_id=scheduled_event_id,
        )
        self.stage_instances[channel_id] = instance
        self.emit("STAGE_INSTANCE_CREATE", serializers.stage_instance_payload(instance))
        return instance

    def get_stage_instance(self, channel_id: int) -> StageInstance:
        instance = self.stage_instances.get(channel_id)
        if instance is None:
            raise errors.BackendError(404, 10067, "Unknown Stage Instance")
        return instance

    def edit_stage_instance(self, channel_id: int, changes: Mapping[str, Any]) -> StageInstance:
        instance = self.get_stage_instance(channel_id)
        for attr, value in changes.items():
            setattr(instance, attr, value)
        self.emit("STAGE_INSTANCE_UPDATE", serializers.stage_instance_payload(instance))
        return instance

    def delete_stage_instance(self, channel_id: int) -> None:
        instance = self.get_stage_instance(channel_id)
        del self.stage_instances[channel_id]
        self.emit("STAGE_INSTANCE_DELETE", serializers.stage_instance_payload(instance))
