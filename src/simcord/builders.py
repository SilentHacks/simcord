"""Omnipotent world builders: handles for arranging the virtual Discord.

Builders construct state directly on the backend — the *test* is omnipotent;
only the bot and simulated users are permission-checked. Queries return real
discord.py model objects from the bot's own cache wherever possible, which
doubles as a continuous check that gateway dispatch populated the cache.
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any

import discord

from ._dpy_internals import resource_belongs_to_states
from .backend.errors import SetupError
from .backend.models import (
    AuditLogEntry,
    Channel,
    Guild,
    GuildEmoji,
    Invite,
    Overwrite,
    Role,
    ScheduledEvent,
    Sticker,
    User,
    VoiceState,
    Webhook,
)
from .enums import ChannelType, MessageType, OverwriteType
from .results import ResponseMessage, to_discord_message

if TYPE_CHECKING:
    from discord.types.command import ApplicationCommandPermissions, ApplicationCommandPermissionType

    from .actors import MemberActor
    from .env import Env


_SUPPORTED_LOCALES: frozenset[str] = frozenset(loc.value for loc in discord.Locale)


def _normalize_locale(locale: str | discord.Locale) -> str:
    value = locale.value if isinstance(locale, discord.Locale) else locale
    if not isinstance(value, str) or value not in _SUPPORTED_LOCALES:
        raise SetupError(f"unsupported locale {locale!r}")
    return value


class UserHandle:
    """A virtual human user (independent of any guild)."""

    def __init__(self, env: Env, user: User) -> None:
        self._env = env
        self._user = user

    @property
    def id(self) -> int:
        return self._user.id

    @property
    def name(self) -> str:
        return self._user.name

    @property
    def bot(self) -> bool:
        """Whether this user is a bot/application account."""
        return self._user.bot

    @property
    def system(self) -> bool:
        """Whether this user is an official Discord system account."""
        return self._user.system

    @property
    def global_name(self) -> str | None:
        """The user's display name, if distinct from the username."""
        return self._user.global_name

    @property
    def discriminator(self) -> str:
        """The legacy four-digit tag (``"0"`` for migrated accounts)."""
        return self._user.discriminator

    @property
    def avatar(self) -> str | None:
        """The avatar image hash; ``None`` falls back to a default avatar."""
        return self._user.avatar

    @property
    def locale(self) -> str:
        """The user's Discord client locale (sent as ``interaction.locale``)."""
        return self._user.locale

    def set_locale(self, locale: str | discord.Locale) -> None:
        """Change this user's Discord client locale for subsequent interactions."""
        self._user.locale = _normalize_locale(locale)

    @property
    def mention(self) -> str:
        return f"<@{self.id}>"

    @property
    def dm_channel(self) -> ChannelHandle:
        """The user's DM channel with the bot."""
        return ChannelHandle(self._env, None, self._env.backend.get_dm_channel(self.id))

    async def send_dm(self, content: str = "", **kwargs: Any) -> discord.Message:
        """DM the bot as this user."""
        channel = self._env.backend.get_dm_channel(self.id)
        message = self._env.backend.create_message(channel.id, self.id, content, **kwargs)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="USER.send_dm")
        return to_discord_message(self._env, message)

    def available_commands(self) -> tuple[str, ...]:
        """List accepted slash invocations once; guild-shadowed names are DM-global only."""
        from .interactions import command_leaves

        commands = self._env.backend.visible_commands(user_id=self.id, channel_id=self.dm_channel.id)
        return tuple(
            dict.fromkeys(" ".join(path) for command in commands for path, _leaf in command_leaves(command))
        )

    async def slash(self, name: str, /, **options: Any) -> Any:
        """Invoke a global slash command visible in this user's bot DM."""
        from .actors import _check_user_dm_channel, _slash

        channel = self.dm_channel
        _check_user_dm_channel(self, channel.id)
        return await _slash(self, channel, name, options)

    async def autocomplete(
        self, name: str, option: str, value: str, /, **filled: Any
    ) -> list[dict[str, Any]]:
        """Type into an autocomplete option in this user's bot DM."""
        from .actors import _autocomplete, _check_user_dm_channel

        channel = self.dm_channel
        _check_user_dm_channel(self, channel.id)
        return await _autocomplete(self, channel, name, option, value, filled)

    async def edit(self, message: Any, content: str) -> None:
        from .actors import _visible_message

        stored = _visible_message(self, message)
        if stored.author_id != self.id:
            raise SetupError("Users can only edit their own messages")
        self._env.backend.edit_message(stored.channel_id, stored.id, {"content": content})
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="USER.edit")

    async def delete(self, message: Any) -> None:
        from .actors import _visible_message

        stored = _visible_message(self, message)
        if stored.author_id != self.id:
            raise SetupError("Users can only delete their own DM messages")
        self._env.backend.delete_message(stored.channel_id, stored.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="USER.delete")

    async def set_reaction(self, message: Any, emoji: str, *, reacted: bool) -> None:
        from .actors import _visible_message

        stored = _visible_message(self, message)
        self._env.backend.set_reaction(stored.channel_id, stored.id, emoji, self.id, reacted)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="USER.set_reaction")

    async def set_poll_votes(self, message: Any, *, answers: Sequence[int]) -> None:
        from .actors import _visible_message

        stored = _visible_message(self, message)
        self._env.backend.set_poll_votes(stored.channel_id, stored.id, answers, self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="USER.set_poll_votes")

    async def click(
        self,
        message: Any,
        *,
        label: str | None = None,
        custom_id: str | None = None,
    ) -> Any:
        """Click an interactive component in this user's DM."""
        from .actors import _component_click

        return await _component_click(self, message, label=label, custom_id=custom_id)

    async def select(
        self,
        message: Any,
        values: Sequence[Any],
        *,
        custom_id: str | None = None,
    ) -> Any:
        """Select values in a DM component using the same handle/value contract as guild actors."""
        from .actors import _component_select

        return await _component_select(self, message, values, custom_id=custom_id)

    async def submit_modal(self, shown: Any, values: dict[str, Any]) -> Any:
        """Submit a DM modal using strings, entity handles, booleans, or file tuples."""
        from ._modal import _submit_modal

        return await _submit_modal(self, shown, values)

    def __repr__(self) -> str:
        return f"<UserHandle id={self.id} name={self.name!r}>"


class WebhookHandle:
    """An incoming webhook that can post messages into its channel.

    Created via :meth:`GuildHandle.create_webhook`. Messages it sends arrive at
    the bot under test with ``message.webhook_id`` set and
    ``message.author.bot`` True — distinct from a bot *member* posting, which
    has ``author.bot`` True but no ``webhook_id``.
    """

    def __init__(self, env: Env, webhook: Webhook) -> None:
        self._env = env
        self._webhook = webhook

    @property
    def id(self) -> int:
        return self._webhook.id

    @property
    def name(self) -> str:
        return self._webhook.name

    @property
    def channel_id(self) -> int:
        return self._webhook.channel_id

    @property
    def url(self) -> str:
        """Discord-form URL with a simulated token, usable with ``discord.Webhook.from_url``."""
        return f"https://discord.com/api/webhooks/{self.id}/{self._webhook.token}"

    async def send(
        self,
        content: str = "",
        *,
        username: str | None = None,
        avatar_url: str | None = None,
        embed: discord.Embed | None = None,
        embeds: Sequence[discord.Embed] = (),
        attachments: Sequence[tuple[str, bytes]] = (),
    ) -> discord.Message:
        """Post a message as this webhook, optionally overriding the display name.

        ``username`` mirrors a webhook execution's per-message ``username=``
        override (the message shows under that name, not the webhook's own).
        Pass ``embed`` or ``embeds`` (real ``discord.Embed`` objects) to post an
        embed — the common "service posts an embed" case.
        """
        if embed is not None and embeds:
            raise SetupError("Pass either embed= or embeds=, not both")
        _require_available(self._env, self._webhook.guild_id)
        chosen = [embed] if embed is not None else embeds
        embed_dicts: list[dict[str, Any]] = [dict(e.to_dict()) for e in chosen]
        backend = self._env.backend
        backend.get_webhook(self._webhook.id)
        uploads = backend.stage_attachments(self.channel_id, attachments)
        message = backend.prepare_message(
            self.channel_id,
            self._webhook.webhook_user_id,
            content,
            embeds=embed_dicts,
            attachments=[attachment for attachment, _ in uploads],
            webhook_id=self._webhook.id,
            author_name=username,
            author_avatar=avatar_url,
        )
        backend.cdn.install_attachments(uploads)
        message = backend.commit_message(message)
        await self._env._settle_internal(dispatch="WEBHOOK.send")
        return to_discord_message(self._env, message)

    def __repr__(self) -> str:
        return f"<WebhookHandle id={self.id} name={self.name!r}>"


class RoleHandle:
    def __init__(self, env: Env, guild: GuildHandle, role: Role) -> None:
        self._env = env
        self._role = role
        self.guild = guild

    @property
    def id(self) -> int:
        return self._role.id

    @property
    def name(self) -> str:
        return self._role.name

    @property
    def mention(self) -> str:
        return f"<@&{self.id}>"

    def __repr__(self) -> str:
        return f"<RoleHandle id={self.id} name={self.name!r}>"


@dataclass(frozen=True, slots=True)
class AllChannelsHandle:
    """The All Channels target for a guild's application command permissions."""

    guild: GuildHandle

    @property
    def _env(self) -> Env:
        return self.guild._env

    @property
    def id(self) -> int:
        return self.guild.id - 1


class GuildHandle:
    def __init__(self, env: Env, guild: Guild) -> None:
        self._env = env
        self._guild = guild

    @property
    def id(self) -> int:
        return self._guild.id

    @property
    def name(self) -> str:
        return self._guild.name

    @property
    def preferred_locale(self) -> str:
        """The guild's preferred locale (sent as ``interaction.guild_locale``)."""
        return self._guild.preferred_locale

    def set_preferred_locale(self, locale: str | discord.Locale) -> None:
        """Update the guild's preferred locale and emit ``GUILD_UPDATE``."""
        normalized = _normalize_locale(locale)
        self._env.backend.edit_guild(self.id, {"preferred_locale": normalized})
        if self._env._started:
            self._env._mark_mutation()

    @property
    def unavailable(self) -> bool:
        """Whether the simulated guild is currently in an outage."""
        return self._guild.unavailable

    async def set_unavailable(self, *, allow_requests: bool = False) -> None:
        """Start an outage and settle the bot's ``on_guild_unavailable`` handler.

        By default, guild-owned HTTP requests fail loudly unless a matching
        fault is injected. Pass ``allow_requests=True`` to let REST, webhook,
        and interaction requests use normal routing, still subject to injected
        faults. This is a choice made by the test, not documented Discord
        behavior. Gateway events and simulated user actions remain restricted.

        Calling this again during an outage updates the setting without
        emitting another event. Recovery clears the setting.
        """
        if not isinstance(allow_requests, bool):
            raise SetupError("allow_requests must be a boolean")
        await self._change_membership(unavailable=True, allow_requests=allow_requests)

    async def set_available(self) -> None:
        """End an outage and settle recovery, including any member chunking."""
        await self._change_membership(unavailable=False)

    async def remove_bot(self) -> None:
        """Remove the bot from the guild and settle ``on_guild_remove``, even during an outage."""
        await self._change_membership(unavailable=None)

    async def _change_membership(self, *, unavailable: bool | None, allow_requests: bool = False) -> None:
        env = self._env
        if not env._started:
            raise SetupError("Guild transitions require a running Env")
        # A synchronous create can still have a join waiting on member chunks.
        await env._settle_internal()
        if env.backend.guilds.get(self.id) is not self._guild:
            raise SetupError(f"Guild {self.id} has been removed")
        if unavailable is None:
            env.backend.remove_guild(self.id)
            event = "GUILD_DELETE"
        else:
            changed = self.unavailable != unavailable
            if not changed and self._guild.allow_outage_requests == allow_requests:
                return
            self._guild.allow_outage_requests = allow_requests
            event = env.backend.set_guild_unavailable(self._guild, unavailable) if changed else None
        env._mark_mutation()
        if event is None:
            return
        try:
            await env._settle_internal(dispatch=event)
        except BaseException as error:
            error.add_note(f"The transition for guild {self.id} was committed; do not retry it.")
            raise

    @property
    def default_role(self) -> RoleHandle:
        return RoleHandle(self._env, self, self._guild.everyone_role)

    @property
    def all_channels(self) -> AllChannelsHandle:
        """Target every channel in this guild with ``set_command_permissions``."""
        return AllChannelsHandle(self)

    @property
    def owner(self) -> UserHandle:
        return UserHandle(self._env, self._env.backend.get_user(self._guild.owner_id))

    @property
    def me(self) -> discord.Member | None:
        cached = self._env.bot.get_guild(self.id)
        return cached.me if cached else None

    @property
    def channels(self) -> dict[str, ChannelHandle]:
        backend = self._env.backend
        return {
            backend.channels[cid].name or str(cid): ChannelHandle(self._env, self, backend.channels[cid])
            for cid in self._guild.channel_ids
        }

    @property
    def roles(self) -> dict[str, RoleHandle]:
        return {r.name: RoleHandle(self._env, self, r) for r in self._guild.roles.values()}

    def create_text_channel(
        self,
        name: str,
        *,
        overwrites: dict[
            RoleHandle
            | MemberActor
            | UserHandle
            | discord.Role
            | discord.Member
            | discord.User
            | discord.ClientUser,
            discord.PermissionOverwrite,
        ]
        | None = None,
        topic: str | None = None,
        category: ChannelHandle | None = None,
    ) -> ChannelHandle:
        model_overwrites = []
        if category is not None:
            _require_handle(self._env, category, guild_id=self.id)
        for target, overwrite in (overwrites or {}).items():
            _require_overwrite_target(self._env, target, guild_id=self.id)
            allow, deny = overwrite.pair()
            model_overwrites.append(
                Overwrite(
                    target_id=target.id,
                    type=(
                        OverwriteType.ROLE
                        if isinstance(target, (RoleHandle, discord.Role))
                        else OverwriteType.MEMBER
                    ),
                    allow=allow.value,
                    deny=deny.value,
                )
            )
        channel = self._env.backend.create_channel(
            self.id,
            name,
            overwrites=model_overwrites,
            topic=topic,
            parent_id=category.id if category else None,
        )
        return ChannelHandle(self._env, self, channel)

    def create_voice_channel(
        self,
        name: str,
        *,
        category: ChannelHandle | None = None,
        user_limit: int = 0,
        bitrate: int = 64000,
    ) -> ChannelHandle:
        if category is not None:
            _require_handle(self._env, category, guild_id=self.id)
        channel = self._env.backend.create_channel(
            self.id,
            name,
            type=ChannelType.VOICE,
            user_limit=user_limit,
            bitrate=bitrate,
            parent_id=category.id if category else None,
        )
        return ChannelHandle(self._env, self, channel)

    def create_stage_channel(self, name: str, *, category: ChannelHandle | None = None) -> ChannelHandle:
        if category is not None:
            _require_handle(self._env, category, guild_id=self.id)
        channel = self._env.backend.create_channel(
            self.id, name, type=ChannelType.STAGE_VOICE, parent_id=category.id if category else None
        )
        return ChannelHandle(self._env, self, channel)

    def create_news_channel(self, name: str, *, category: ChannelHandle | None = None) -> ChannelHandle:
        if category is not None:
            _require_handle(self._env, category, guild_id=self.id)
        channel = self._env.backend.create_channel(
            self.id, name, type=ChannelType.NEWS, parent_id=category.id if category else None
        )
        return ChannelHandle(self._env, self, channel)

    def create_category(self, name: str) -> ChannelHandle:
        channel = self._env.backend.create_channel(self.id, name, type=ChannelType.CATEGORY)
        return ChannelHandle(self._env, self, channel)

    def create_forum_channel(self, name: str) -> ChannelHandle:
        channel = self._env.backend.create_channel(self.id, name, type=ChannelType.FORUM)
        return ChannelHandle(self._env, self, channel)

    def create_scheduled_event(
        self,
        name: str,
        *,
        start_time: str,
        entity_type: int = 2,
        channel: ChannelHandle | None = None,
        description: str | None = None,
        end_time: str | None = None,
        location: str | None = None,
    ) -> ScheduledEvent:
        """Create a scheduled event directly (omnipotent setup)."""
        if channel is not None:
            _require_handle(self._env, channel, guild_id=self.id)
        return self._env.backend.create_scheduled_event(
            self.id,
            name=name,
            entity_type=entity_type,
            scheduled_start_time=start_time,
            channel_id=channel.id if channel else None,
            description=description,
            scheduled_end_time=end_time,
            entity_metadata={"location": location} if location else None,
        )

    def create_webhook(self, channel: ChannelHandle, name: str = "Webhook") -> WebhookHandle:
        """Create an incoming webhook bound to ``channel`` (omnipotent setup).

        Use the returned handle's :meth:`~WebhookHandle.send` to post messages
        as the webhook would — they arrive with ``message.webhook_id`` set and
        ``message.author.bot`` True, which is how a webhook (a GitHub/CI
        integration, another service posting an embed, etc.) appears to the bot
        under test. It belongs to the guild owner, not to an application, so
        buttons and selects the bot could answer are refused; a webhook the bot
        creates with ``TextChannel.create_webhook`` belongs to its application.
        """
        _require_handle(self._env, channel, guild_id=self.id)
        webhook = self._env.backend.create_webhook(channel.id, name, self._guild.owner_id)
        return WebhookHandle(self._env, webhook)

    def create_emoji(self, name: str, *, animated: bool = False) -> GuildEmoji:
        return self._env.backend.create_emoji(self.id, name, self._env.backend.bot_user.id, animated=animated)

    def create_sticker(
        self,
        name: str,
        *,
        description: str | None = None,
        tags: str = "",
        format_type: int = 1,
    ) -> Sticker:
        return self._env.backend.create_sticker(
            self.id,
            name,
            self._env.backend.bot_user.id,
            description=description,
            tags=tags,
            format_type=format_type,
        )

    def create_system_message(
        self,
        channel: ChannelHandle,
        message_type: MessageType,
        *,
        author: UserHandle | MemberActor,
        recipient: UserHandle | MemberActor | None = None,
        target_channel: ChannelHandle | None = None,
        referenced_message: discord.Message | ResponseMessage | None = None,
    ) -> discord.Message:
        """Seed a typed service message with real identities, not arbitrary content.

        References must belong to this Env and guild, but may come from another channel.
        """
        if channel._env is not self._env or channel.guild is None or channel.guild.id != self.id:
            raise SetupError("system message channel must belong to this guild and environment")
        _require_handle(self._env, author, guild_id=self.id)
        if recipient is not None:
            _require_handle(self._env, recipient, guild_id=self.id)
        if target_channel is not None and (
            target_channel._env is not self._env
            or target_channel.guild is None
            or target_channel.guild.id != self.id
        ):
            raise SetupError("system message target channel must belong to this guild and environment")
        referenced_channel_id = None
        referenced_message_id = None
        if referenced_message is not None:
            from .actors import _channel_id_of

            referenced_channel_id = _channel_id_of(referenced_message, self._env)
            if self._env.backend.get_channel(referenced_channel_id).guild_id != self.id:
                raise SetupError("system message reference must belong to this guild and environment")
            referenced_message_id = referenced_message.id
        stored = self._env.backend.create_system_message(
            channel.id,
            message_type,
            author.id,
            recipient_id=recipient.id if recipient is not None else None,
            target_channel_id=target_channel.id if target_channel is not None else None,
            referenced_channel_id=referenced_channel_id,
            referenced_message_id=referenced_message_id,
        )
        return to_discord_message(self._env, stored)

    def set_command_permissions(
        self,
        command: Any,
        permissions: dict[
            RoleHandle
            | UserHandle
            | MemberActor
            | ChannelHandle
            | AllChannelsHandle
            | discord.app_commands.AllChannels,
            bool,
        ],
    ) -> None:
        """Replace up to 100 permission overrides for a command or the application.

        Pass a fetched command, its ID, or the application ID. Map roles, users,
        members, channels or ``guild.all_channels`` to allow (``True``) or deny
        (``False``). An empty mapping clears saved overrides (emitting an empty
        update, omitting the target from bulk reads, and returning 404/10066 on
        single-command reads). Use ``await env.settle()`` to wait for the bot's
        permission update listeners.
        """
        if len(permissions) > 100:
            raise SetupError("Command permissions support at most 100 overrides")
        if isinstance(command, discord.app_commands.AppCommand):
            if not resource_belongs_to_states(command, self._env._message_states):
                raise SetupError("That command must belong to this environment")
            if command.guild_id is not None and command.guild_id != self.id:
                raise SetupError("That command must belong to this guild")
        entries: list[ApplicationCommandPermissions] = []
        for target, allowed in permissions.items():
            kind: ApplicationCommandPermissionType
            if isinstance(target, discord.app_commands.AllChannels):
                if not isinstance(target.guild, discord.Guild) or not resource_belongs_to_states(
                    target.guild, self._env._message_states
                ):
                    raise SetupError("That All Channels target must belong to this environment")
                if target.guild.id != self.id:
                    raise SetupError("That All Channels target must belong to this guild")
                kind = 3
            else:
                _require_handle(self._env, target, guild_id=self.id)
                if isinstance(target, RoleHandle):
                    kind = 1
                elif isinstance(target, (ChannelHandle, AllChannelsHandle)):
                    kind = 3
                else:
                    kind = 2
            entries.append({"id": str(target.id), "type": kind, "permission": bool(allowed)})
        command_id = command if isinstance(command, int) else command.id
        self._env.backend.set_command_permissions(self.id, command_id, entries)
        if self._env._started:
            self._env._mark_mutation()

    def audit_log(self) -> list[AuditLogEntry]:
        """The guild's recorded audit-log entries, oldest first."""
        return list(self._guild.audit_log_entries)

    def voice_states(self) -> dict[int, VoiceState]:
        """Current voice states keyed by user id."""
        return dict(self._guild.voice_states)

    def invites(self) -> list[Invite]:
        self._env.backend.expire_due_invites()
        return [inv for inv in self._env.backend.invites.values() if inv.guild_id == self.id]

    def set_vanity_url(self, code: str) -> None:
        """Give the guild a vanity invite code so ``Guild.vanity_invite()`` resolves.

        Discord backs a vanity URL with a real invite, so this stores one under
        ``code`` pointing at the guild's first channel — the populated path is
        genuine modelled state a test can read back, not a constant fake.
        """
        self._env.backend.set_vanity_url(self.id, code)

    def create_role(
        self, name: str, *, permissions: discord.Permissions | None = None, **fields: Any
    ) -> RoleHandle:
        role = self._env.backend.create_role(
            self.id, name, permissions=permissions.value if permissions else 0, **fields
        )
        return RoleHandle(self._env, self, role)

    def add_member(
        self,
        user: UserHandle,
        *,
        roles: Sequence[RoleHandle] = (),
        nick: str | None = None,
        avatar: str | None = None,
    ) -> MemberActor:
        from .actors import MemberActor

        _require_handle(self._env, user)
        for role in roles:
            _require_handle(self._env, role, guild_id=self.id)

        self._env.backend.add_member(
            self.id,
            user.id,
            roles=[r.id for r in roles],
            nick=nick,
            avatar=avatar,
            announce=True,
        )
        return MemberActor(self._env, self, user)

    def remove_member(self, member: MemberActor | UserHandle) -> None:
        """The member leaves the guild (dispatches the leave event)."""
        _require_handle(self._env, member, guild_id=self.id)
        self._env.backend.remove_member(self.id, member.id)

    def get_ban(self, user: UserHandle | MemberActor) -> dict[str, Any] | None:
        _require_handle(self._env, user, guild_id=self.id)
        if user.id not in self._guild.bans:
            return None
        return {"user": user, "reason": self._guild.bans[user.id]}

    def member_ids(self) -> list[int]:
        return list(self._guild.members)

    def __repr__(self) -> str:
        return f"<GuildHandle id={self.id} name={self.name!r}>"


class ChannelHandle:
    def __init__(self, env: Env, guild: GuildHandle | None, channel: Channel) -> None:
        self._env = env
        self._channel = channel
        self.guild = guild

    @property
    def id(self) -> int:
        return self._channel.id

    @property
    def name(self) -> str | None:
        return self._channel.name

    @property
    def mention(self) -> str:
        return f"<#{self.id}>"

    @property
    def is_thread(self) -> bool:
        return self._channel.is_thread

    @property
    def threads(self) -> list[ChannelHandle]:
        backend = self._env.backend
        return [
            ChannelHandle(self._env, self.guild, c)
            for c in backend.channels.values()
            if c.is_thread and c.parent_id == self.id
        ]

    def history(self, *, viewer: MemberActor | UserHandle | None = None) -> list[discord.Message]:
        """All messages, oldest first, as real ``discord.Message`` objects.

        With ``viewer=``, ephemeral messages not addressed to that user are
        hidden — exactly what that user would see in their client.
        """
        if viewer is not None:
            from .backend.access import can_access_channel

            _require_handle(self._env, viewer, guild_id=self.guild.id if self.guild else None)
            if not can_access_channel(self._env, self.id, viewer, history=True):
                raise SetupError("That viewer cannot read this channel's history")
        viewer_id = viewer.id if viewer is not None else None
        return [
            to_discord_message(self._env, message)
            for message in self._env.backend.iter_messages(self.id, viewer_id=viewer_id)
        ]

    @property
    def last_message(self) -> discord.Message | None:
        messages = self._env.backend.select_messages(self.id, newest_first=True, limit=1)
        return to_discord_message(self._env, messages[0]) if messages else None

    def pinned_messages(self) -> list[discord.Message]:
        return [
            to_discord_message(self._env, message)
            for message in self._env.backend.iter_messages(self.id, pinned=True)
        ]

    def __repr__(self) -> str:
        return f"<ChannelHandle id={self.id} name={self.name!r}>"


def _require_handle(env: Env, handle: Any, *, guild_id: int | None = None) -> None:
    """Validate a public handle before using its identity in this world."""
    if getattr(handle, "_env", None) is not env:
        raise SetupError("That handle must belong to this environment")
    if guild_id is not None and not isinstance(handle, UserHandle):
        guild = getattr(handle, "guild", None)
        if guild is None or guild.id != guild_id or guild._env is not env:
            raise SetupError("That handle must belong to this guild")


def _require_available(env: Env, guild_id: int | None) -> None:
    if guild_id is not None and (guild := env.backend.guilds.get(guild_id)) is not None and guild.unavailable:
        raise SetupError(f"Guild {guild_id} is unavailable")


def _require_overwrite_target(env: Env, target: Any, *, guild_id: int) -> None:
    if not isinstance(target, (discord.Role, discord.Member, discord.User, discord.ClientUser)):
        _require_handle(env, target, guild_id=guild_id)
        return
    if not resource_belongs_to_states(target, env._message_states):
        raise SetupError("That overwrite target must belong to this environment")
    if isinstance(target, (discord.Role, discord.Member)):
        if not resource_belongs_to_states(target.guild, env._message_states) or target.guild.id != guild_id:
            raise SetupError("That overwrite target must belong to this guild")


def _guard_builder_operation(method: Any) -> Any:
    if inspect.iscoroutinefunction(method):

        @wraps(method)
        async def guarded_async(self: Any, *args: Any, **kwargs: Any) -> Any:
            self._env._begin_operation(method.__name__)
            try:
                return await method(self, *args, **kwargs)
            finally:
                self._env._end_operation()

        return guarded_async

    @wraps(method)
    def guarded_sync(self: Any, *args: Any, **kwargs: Any) -> Any:
        self._env._begin_operation(method.__name__)
        try:
            return method(self, *args, **kwargs)
        finally:
            self._env._end_operation()

    return guarded_sync


for _operation_name in (
    "send_dm",
    "edit",
    "delete",
    "set_reaction",
    "set_poll_votes",
    "click",
    "select",
    "submit_modal",
    "slash",
    "autocomplete",
):
    setattr(UserHandle, _operation_name, _guard_builder_operation(getattr(UserHandle, _operation_name)))
WebhookHandle.send = _guard_builder_operation(WebhookHandle.send)
for _operation_name in (
    "set_unavailable",
    "set_available",
    "remove_bot",
    "create_text_channel",
    "create_voice_channel",
    "create_stage_channel",
    "create_news_channel",
    "create_category",
    "create_forum_channel",
    "create_scheduled_event",
    "create_webhook",
    "create_emoji",
    "create_sticker",
    "create_system_message",
    "set_command_permissions",
    "set_vanity_url",
    "create_role",
    "add_member",
    "remove_member",
):
    setattr(GuildHandle, _operation_name, _guard_builder_operation(getattr(GuildHandle, _operation_name)))
