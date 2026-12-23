"""Guilds, members and roles — one tightly-coupled mutation cluster."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import discord

from ...enums import MessageType, OverwriteType
from .. import errors, serializers
from ..models import Guild, Member, Role
from .base import BackendBase

if TYPE_CHECKING:
    from ..state import Backend

#: Default permissions for a fresh guild's @everyone role.
DEFAULT_EVERYONE_PERMISSIONS = discord.Permissions(
    view_channel=True,
    send_messages=True,
    send_messages_in_threads=True,
    read_message_history=True,
    add_reactions=True,
    embed_links=True,
    attach_files=True,
    external_emojis=True,
    change_nickname=True,
    connect=True,
    speak=True,
    use_application_commands=True,
    create_public_threads=True,
).value


class GuildMixin(BackendBase):
    # ---------------------------------------------------------------- guilds

    def create_guild(
        self,
        name: str,
        *,
        id: int | None = None,
        created_at: datetime | None = None,
        owner_id: int | None = None,
        shard_id: int | None = None,
        shard_count: int = 1,
        **settings: Any,
    ) -> Guild:
        if id is not None and created_at is not None:
            raise errors.SetupError("pass id or created_at, not both")
        guild_id = (
            self.reserve_id(id)
            if id is not None
            else self.snowflake_for_shard(shard_id, shard_count, at=created_at)
            if shard_id is not None
            else self.snowflake(at=created_at)
        )
        if owner_id is None:
            # A synthetic owner: the bot must never own guilds by default,
            # since owners bypass every permission check.
            owner_id = self.make_user(f"{name} Owner").id
        guild = Guild(id=guild_id, name=name, owner_id=owner_id, **settings)
        guild.roles[guild_id] = Role(
            id=guild_id, name="@everyone", permissions=DEFAULT_EVERYONE_PERMISSIONS, position=0
        )
        self.guilds[guild_id] = guild
        self._guild_order[guild_id] = self._registration_order()
        # The owner is always a member of their own guild on real Discord; without
        # the membership discord.py's ``Guild.owner`` (resolved via get_member)
        # would be None and the owner would be absent from ``guild.members``.
        self.add_member(guild_id, owner_id)
        # The bot is always a member of guilds it can see. It gets a managed
        # integration role with broad permissions — like a typical bot invite —
        # but not administrator, so channel overwrites still apply to it.
        bot_permissions = discord.Permissions.all()
        bot_permissions.administrator = False
        bot_role = Role(
            id=self.snowflake(),
            name=self.bot_user.name,
            permissions=bot_permissions.value,
            position=1,
            managed=True,
            bot_id=self.bot_user.id,
        )
        guild.roles[bot_role.id] = bot_role
        self.add_member(guild_id, self.bot_user.id, roles=[bot_role.id])
        if not guild.unavailable:
            self.emit("GUILD_CREATE", serializers.guild_create_payload(self, guild, joining=True))
        return guild

    def set_guild_unavailable(self, guild: Guild, unavailable: bool) -> str:
        guild.unavailable = unavailable
        return self.emit_guild_availability(guild)

    def emit_guild_availability(self, guild: Guild) -> str:
        """Publish the current outcome of startup backfill or a live transition."""
        if guild.unavailable:
            self.emit("GUILD_DELETE", {"id": str(guild.id), "unavailable": True})
            return "GUILD_DELETE"
        self.emit("GUILD_CREATE", serializers.guild_create_payload(self, guild))
        return "GUILD_CREATE"

    def edit_guild(self, guild_id: int, changes: Mapping[str, Any]) -> Guild:
        """Apply validated field changes to a guild and announce the update."""
        guild = self.get_guild(guild_id)
        for attr, value in changes.items():
            setattr(guild, attr, value)
        self.project_permissions(guild_id)
        self.emit("GUILD_UPDATE", serializers.guild_payload(self, guild))
        return guild

    def remove_guild(self, guild_id: int) -> None:
        """Drop a guild the bot has left (and its channels) and announce GUILD_DELETE.

        Mirrors a real removal: the gateway projection fires GUILD_DELETE so the
        bot's cache evicts the guild, exactly as when it is kicked or leaves.
        """
        guild = self.get_guild(guild_id)
        backend = cast("Backend", self)
        for event in guild.scheduled_events.values():
            self._event_deadlines.set((guild.id, event.id), None, ())
            self._event_order.pop(event.id, None)
        dropped_channels = set(guild.channel_ids) | set(guild.thread_ids)
        for channel_id in list(dropped_channels):
            self.channels.pop(channel_id, None)
            self._drop_channel_messages(channel_id)
        for stage_channel_id, instance in list(self.stage_instances.items()):
            if instance.guild_id == guild_id or stage_channel_id in dropped_channels:
                del self.stage_instances[stage_channel_id]
        for webhook_id, webhook in list(self.webhooks.items()):
            if webhook.guild_id == guild_id or webhook.channel_id in dropped_channels:
                del self.webhooks[webhook_id]
                self.webhook_tokens.pop(webhook.token, None)
        for code, invite in list(self.invites.items()):
            if invite.guild_id == guild_id or invite.channel_id in dropped_channels:
                backend._drop_invite(code, emit=False)
        guild.voice_states.clear()
        self.commands.pop(guild_id, None)
        for key in [k for k in self.command_permissions if k[0] == guild_id]:
            del self.command_permissions[key]
        del self.guilds[guild_id]
        self._guild_order.pop(guild_id, None)
        self.emit("GUILD_DELETE", {"id": str(guild_id)})

    # --------------------------------------------------------------- members

    def get_member(self, guild_id: int, user_id: int) -> Member:
        member = self.get_guild(guild_id).members.get(user_id)
        if member is None:
            raise errors.unknown_member()
        return member

    def add_member(
        self,
        guild_id: int,
        user_id: int,
        *,
        roles: Iterable[int] = (),
        nick: str | None = None,
        avatar: str | None = None,
        announce: bool = False,
    ) -> Member:
        guild = self.get_guild(guild_id)
        member = Member(
            user_id=user_id,
            role_ids=list(roles),
            nick=nick,
            avatar=avatar,
            joined_at=self.now_iso(),
        )
        guild.members[user_id] = member
        self.project_permissions(guild_id, channels=user_id == self.bot_user.id, announce=announce)
        if announce:
            payload = dict(serializers.member_payload(self, guild, member))
            payload["guild_id"] = str(guild_id)
            self.emit("GUILD_MEMBER_ADD", payload)
            channel = self.channels.get(guild.system_channel_id) if guild.system_channel_id else None
            if channel is not None and channel.guild_id == guild_id and not channel.is_thread:
                cast("Backend", self).create_system_message(channel.id, MessageType.NEW_MEMBER, user_id)
        return member

    def remove_member(self, guild_id: int, user_id: int) -> None:
        guild = self.get_guild(guild_id)
        if user_id not in guild.members:
            raise errors.unknown_member()
        # Disconnect from voice before removing the member so VOICE_STATE_UPDATE
        # fires while the member is still in discord.py's guild cache.
        if user_id in guild.voice_states:
            cast("Backend", self).set_voice_state(guild_id, user_id, None)
        del guild.members[user_id]
        self.project_permissions(guild_id)
        # Leaving the guild leaves every thread in it, so thread member_count and
        # the thread-member listings stay correct after kick/ban/prune/leave.
        for thread_id in guild.thread_ids:
            thread = self.channels.get(thread_id)
            if thread is not None:
                thread.thread_members.pop(user_id, None)
        self.emit(
            "GUILD_MEMBER_REMOVE",
            {"guild_id": str(guild_id), "user": serializers.user_payload(self.get_user(user_id))},
        )

    def apply_ban(
        self, guild_id: int, user_id: int, reason: str | None, *, delete_message_seconds: int = 0
    ) -> None:
        """Record a ban, evict the member if present, and announce GUILD_BAN_ADD.

        The single source of truth for the ban mutation, shared by the single and
        bulk ban routes. Audit logging stays in the route layer (the API-call
        path), like every other moderation action. SimCord policy: the member's
        recent messages go last, since Discord documents no order.
        """
        guild = self.get_guild(guild_id)
        guild.bans[user_id] = reason
        if user_id in guild.members:
            self.remove_member(guild_id, user_id)
        self.emit(
            "GUILD_BAN_ADD",
            {"guild_id": str(guild_id), "user": serializers.user_payload(self.get_user(user_id))},
        )
        if delete_message_seconds:
            cast("Backend", self).delete_recent_messages(guild_id, user_id, delete_message_seconds)

    def remove_ban(self, guild_id: int, user_id: int) -> None:
        """Remove an existing ban, then announce the unbanned user."""
        guild = self.get_guild(guild_id)
        if user_id not in guild.bans:
            raise errors.unknown_ban()
        user = self.get_user(user_id)
        del guild.bans[user_id]
        self.emit(
            "GUILD_BAN_REMOVE",
            {"guild_id": str(guild_id), "user": serializers.user_payload(user)},
        )

    def announce_member_update(self, guild_id: int, user_id: int) -> None:
        guild = self.get_guild(guild_id)
        self.project_permissions(guild_id, channels=user_id == self.bot_user.id)
        payload = dict(serializers.member_payload(self, guild, guild.members[user_id]))
        payload["guild_id"] = str(guild_id)
        self.emit("GUILD_MEMBER_UPDATE", payload)

    def edit_member(
        self,
        guild_id: int,
        user_id: int,
        changes: Mapping[str, Any],
        *,
        move_voice: bool = False,
        channel_id: int | None = None,
    ) -> Member:
        """Prepare the complete REST member edit, commit, then member/voice emit.

        API permissions, hierarchy and audit context remain with the caller.
        ``move_voice`` distinguishes an omitted channel from a disconnect.
        """
        backend = cast("Backend", self)
        guild = self.get_guild(guild_id)
        member = self.get_member(guild_id, user_id)
        if changes.keys() - {"nick", "role_ids", "timed_out_until", "mute", "deaf"}:
            raise errors.invalid_form_body("Unknown member field")
        nick = changes.get("nick")
        if nick is not None and len(nick) > 32:
            raise errors.invalid_form_body(
                errors={
                    "nick": {
                        "_errors": [
                            {"code": "BASE_TYPE_MAX_LENGTH", "message": "Must be 32 or fewer in length."}
                        ]
                    }
                }
            )
        until = changes.get("timed_out_until")
        if until is not None:
            try:
                deadline = datetime.fromisoformat(until)
            except (TypeError, ValueError):
                raise errors.invalid_form_body() from None
            if deadline.tzinfo is None:
                raise errors.invalid_form_body()
            if deadline > self.clock.now() + timedelta(days=28):
                raise errors.invalid_form_body(
                    errors={
                        "communication_disabled_until": {
                            "_errors": [
                                {
                                    "code": "INVALID_COMMUNICATION_DISABLED_TIMESTAMP",
                                    "message": "Invalid communication disabled timestamp",
                                }
                            ]
                        }
                    }
                )
            if user_id == guild.owner_id or any(
                discord.Permissions(guild.roles[role_id].permissions).administrator
                for role_id in [guild.id, *member.role_ids]
                if role_id in guild.roles
            ):
                raise errors.missing_permissions()
        prepared = replace(member, **changes)
        state = guild.voice_states.get(user_id)
        voice_changed = move_voice or "mute" in changes or "deaf" in changes
        next_state = None
        if voice_changed:
            if state is None:
                raise errors.target_not_connected_to_voice()
            destination = channel_id if move_voice else state.channel_id
            next_state = backend.prepare_voice_state(
                guild_id, user_id, destination, mute=prepared.mute, deaf=prepared.deaf
            )
        # discord.py clears a nickname by sending an empty one.
        member.nick = prepared.nick or None
        member.role_ids = prepared.role_ids
        member.timed_out_until = prepared.timed_out_until
        member.mute = prepared.mute
        member.deaf = prepared.deaf
        if next_state is not None:
            backend.commit_voice_state(next_state, broadcast=False)
        self.announce_member_update(guild_id, user_id)
        if next_state is not None:
            self.emit("VOICE_STATE_UPDATE", serializers.voice_state_payload(self, next_state))
        return member

    def add_member_role(self, guild_id: int, user_id: int, role_id: int) -> None:
        """Give a member a role (if absent) and announce the update."""
        member = self.get_member(guild_id, user_id)
        if role_id not in member.role_ids:
            member.role_ids.append(role_id)
        self.announce_member_update(guild_id, user_id)

    def remove_member_role(self, guild_id: int, user_id: int, role_id: int) -> None:
        """Take a role from a member (if present) and announce the update."""
        member = self.get_member(guild_id, user_id)
        if role_id in member.role_ids:
            member.role_ids.remove(role_id)
        self.announce_member_update(guild_id, user_id)

    # ----------------------------------------------------------------- roles

    def announce_role_updates(self, guild_id: int, roles: Iterable[Role]) -> None:
        """Announce each role's current state with GUILD_ROLE_UPDATE.

        Real Discord emits an update for every role whose position changed as a
        side effect of another operation; without them a client's cache keeps
        stale positions, so position-driven mutations must announce their shifts.
        """
        for role in list(roles):
            self.emit(
                "GUILD_ROLE_UPDATE",
                {"guild_id": str(guild_id), "role": serializers.role_payload(role)},
            )

    def create_role(self, guild_id: int, name: str, *, permissions: int = 0, **fields: Any) -> Role:
        guild = self.get_guild(guild_id)
        position = fields.pop("position", None)
        shifted: list[Role] = []
        if position is None:
            # New roles insert just above @everyone, pushing existing roles up
            # (so the bot's integration role stays on top), as on real Discord.
            position = 1
            for existing in guild.roles.values():
                if existing.position >= 1:
                    existing.position += 1
                    shifted.append(existing)
        role = Role(
            id=self.snowflake(),
            name=name,
            permissions=permissions,
            position=position,
            **fields,
        )
        guild.roles[role.id] = role
        self.project_permissions(guild_id, role_id=role.id)
        self.emit(
            "GUILD_ROLE_CREATE",
            {"guild_id": str(guild_id), "role": serializers.role_payload(role)},
        )
        self.announce_role_updates(guild_id, shifted)
        return role

    def edit_role(self, guild_id: int, role_id: int, changes: Mapping[str, Any]) -> Role:
        """Apply validated field changes to a role and announce the update."""
        role = self.get_role(guild_id, role_id)
        for attr, value in changes.items():
            setattr(role, attr, value)
        self.project_permissions(guild_id, role_id=role_id, permissions_edited="permissions" in changes)
        self.emit("GUILD_ROLE_UPDATE", {"guild_id": str(guild_id), "role": serializers.role_payload(role)})
        return role

    def reorder_roles(self, guild_id: int, positions: Iterable[Mapping[str, Any]]) -> Guild:
        """Apply a list of ``{id, position}`` updates and announce each move.

        discord.py's ``Guild.edit_role_positions`` sends the whole new ordering
        through ``PATCH /guilds/{id}/roles``; only the roles whose position
        actually changes fire GUILD_ROLE_UPDATE.
        """
        guild = self.get_guild(guild_id)
        changed: list[Role] = []
        for item in positions:
            role = guild.roles.get(int(item["id"]))
            if role is None or item.get("position") is None:
                continue
            new_position = int(item["position"])
            if role.position != new_position:
                role.position = new_position
                changed.append(role)
        self.announce_role_updates(guild_id, changed)
        return guild

    def delete_role(self, guild_id: int, role_id: int) -> None:
        guild = self.get_guild(guild_id)
        self.get_role(guild_id, role_id)
        if role_id == guild_id:  # the @everyone role shares the guild id and can't be deleted
            raise errors.invalid_form_body("Cannot delete the @everyone role")
        # Commit every reference first so each event, in Discord's recorded order
        # (members, channels, role), describes the finished deletion.
        del guild.roles[role_id]
        members = [member for member in guild.members.values() if role_id in member.role_ids]
        for member in members:
            member.role_ids.remove(role_id)
        channels = []
        for channel_id in guild.channel_ids:
            channel = self.channels[channel_id]
            kept = [
                o for o in channel.overwrites if not (o.type == OverwriteType.ROLE and o.target_id == role_id)
            ]
            if len(kept) != len(channel.overwrites):
                channel.overwrites = kept
                channels.append(channel)
        for emoji in guild.emojis.values():
            if role_id in emoji.role_ids:
                emoji.role_ids.remove(role_id)
        for rule in guild.auto_mod_rules.values():
            if role_id in rule.exempt_roles:
                rule.exempt_roles.remove(role_id)
        for key in [k for k in self.command_permissions if k[0] == guild_id]:
            entries = self.command_permissions[key]
            filtered = [
                entry for entry in entries if not (int(entry["type"]) == 1 and int(entry["id"]) == role_id)
            ]
            if filtered:
                self.command_permissions[key] = filtered
            else:
                del self.command_permissions[key]
        self.project_permissions(guild_id)
        self.awaiting_channel_update = {channel.id for channel in channels}
        for member in members:
            self.announce_member_update(guild_id, member.user_id)
        self.awaiting_channel_update = set()
        for channel in channels:
            cast("Backend", self).announce_channel_update(channel.id)
        self.emit("GUILD_ROLE_DELETE", {"guild_id": str(guild_id), "role_id": str(role_id)})
