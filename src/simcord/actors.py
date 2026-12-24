"""Actors: simulated humans that drive the bot through the gateway.

Everything an actor does is permission-checked and validated against what a
real user could physically do in the Discord client (no clicking disabled or
missing buttons, no invoking unsynced commands, no speaking in hidden
channels), then delivered as authentic gateway events.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

import discord

from . import interactions as _interactions
from ._dpy_internals import message_belongs_to_states, resource_belongs_to_states
from .backend import errors, serializers
from .backend.access import can_access_channel, can_access_message, reaction_permissions
from .backend.command_access import command_access
from .backend.errors import BackendError, SetupError
from .backend.models import ScheduledEvent
from .builders import (
    ChannelHandle,
    GuildHandle,
    RoleHandle,
    UserHandle,
    _guard_builder_operation,
    _require_available,
    _require_handle,
)
from .components import walk_components
from .enums import SELECT_TYPES, AppCommandType, ComponentType, InteractionType
from .http.router import dispatch
from .results import InteractionResult, ResponseMessage, to_discord_message

if TYPE_CHECKING:
    from .env import Env

MessageLike = discord.Message | ResponseMessage


class MemberActor:
    """A guild member that acts like a real human user."""

    def __init__(self, env: Env, guild: GuildHandle, user: UserHandle) -> None:
        _require_handle(env, guild)
        _require_handle(env, user)
        self._env = env
        self.guild = guild
        self.user = user

    @property
    def id(self) -> int:
        return self.user.id

    @property
    def name(self) -> str:
        return self.user.name

    @property
    def mention(self) -> str:
        return self.user.mention

    @property
    def locale(self) -> str:
        """The member's Discord client locale (sent as ``interaction.locale``)."""
        return self.user.locale

    def set_locale(self, locale: str | discord.Locale) -> None:
        """Change this member's Discord client locale for subsequent interactions."""
        self.user.set_locale(locale)

    @property
    def member(self) -> discord.Member | None:
        cached = self._env.bot.get_guild(self.guild.id)
        return cached.get_member(self.id) if cached else None

    def _check(self, channel: ChannelHandle, *permissions: str) -> None:
        _require_handle(self._env, channel)
        _check_user_dm_channel(self, channel.id)
        _require_handle(self._env, channel, guild_id=self.guild.id)
        _require_available(self._env, self.guild.id)
        self._env.backend.require_permissions(self.guild.id, self.id, channel.id, *permissions)

    def _message(self, message: MessageLike) -> Any:
        """The message to act on, which an archived thread does not allow."""
        stored = _visible_message(self, message)
        if self._env.backend.get_channel(stored.channel_id).guild_id != self.guild.id:
            raise SetupError("That message is outside this member's guild")
        self._env.backend.require_thread_mutable(stored.channel_id, self.id)
        return stored

    # ------------------------------------------------------------------ text

    async def send(
        self,
        channel: ChannelHandle,
        content: str = "",
        *,
        reply_to: MessageLike | None = None,
        attachments: Sequence[tuple[str, bytes]] = (),
    ) -> discord.Message:
        backend = self._env.backend
        perm = "send_messages_in_threads" if channel.is_thread else "send_messages"
        self._check(channel, perm)
        backend.require_thread_mutable(channel.id, self.id, sending=True)
        backend.require_off_slowmode(channel.id, self.id)
        reference = None
        if reply_to is not None:
            _visible_message(self, reply_to)
            reference = {
                "channel_id": str(_channel_id_of(reply_to, self._env)),
                "message_id": str(reply_to.id),
            }
            reference = backend.normalize_message_reference(channel.id, reference)
        uploads = backend.stage_attachments(channel.id, attachments)
        message = backend.prepare_message(
            channel.id,
            self.id,
            content,
            reference=reference,
            attachments=[attachment for attachment, _ in uploads],
        )
        backend.cdn.install_attachments(uploads)
        message = backend.commit_message(message)
        backend.start_slowmode(message)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.send")
        return to_discord_message(self._env, message)

    async def forward(self, message: MessageLike, channel: ChannelHandle) -> discord.Message:
        """Forward the authoritative source as an immutable native message snapshot."""
        if channel._env is not self._env:
            raise SetupError("forward destination must belong to this environment")
        source_channel = _channel_id_of(message, self._env)
        backend = self._env.backend
        _require_available(self._env, backend.get_channel(source_channel).guild_id)
        _require_available(self._env, backend.get_channel(channel.id).guild_id)
        backend.require_thread_mutable(channel.id, self.id, sending=True)
        backend.require_off_slowmode(channel.id, self.id)
        forwarded = backend.create_message(
            channel.id,
            self.id,
            reference={
                "type": 1,
                "channel_id": str(source_channel),
                "message_id": str(message.id),
            },
        )
        backend.start_slowmode(forwarded)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.forward")
        return to_discord_message(self._env, forwarded)

    async def edit(self, message: MessageLike, content: str) -> None:
        stored = self._message(message)
        if stored.author_id != self.id:
            raise SetupError("Users can only edit their own messages")
        if stored.poll is not None:
            raise errors.cannot_edit_poll()
        self._env.backend.require_thread_mutable(stored.channel_id, self.id, editing=True)
        self._env.backend.edit_message(stored.channel_id, stored.id, {"content": content})
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.edit")

    async def delete(self, message: MessageLike) -> None:
        stored = self._message(message)
        self._env.backend.require_deletable(stored, self.id)
        self._env.backend.delete_message(stored.channel_id, stored.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.delete")

    async def set_pinned(self, message: MessageLike, pinned: bool) -> None:
        stored = self._message(message)
        if not isinstance(pinned, bool):
            raise SetupError("pinned must be a boolean")
        self._env.backend.require_permissions(self.guild.id, self.id, stored.channel_id, "pin_messages")
        self._env.backend.set_pinned(stored.channel_id, stored.id, pinned, actor_id=self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.set_pinned")

    async def typing(self, channel: ChannelHandle) -> None:
        self._check(channel, "send_messages_in_threads" if channel.is_thread else "send_messages")
        self._env.backend.announce_typing(channel.id, self.id)
        await self._env._settle_internal(dispatch="MEMBER.typing")

    async def react(self, message: MessageLike, emoji: str) -> None:
        stored = self._message(message)
        permissions = reaction_permissions(stored, emoji)
        self._env.backend.require_permissions(self.guild.id, self.id, stored.channel_id, *permissions)
        self._env.backend.set_reaction(stored.channel_id, stored.id, emoji, self.id, True)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.react")

    async def unreact(self, message: MessageLike, emoji: str) -> None:
        stored = self._message(message)
        self._env.backend.require_permissions(
            self.guild.id, self.id, stored.channel_id, "read_message_history"
        )
        self._env.backend.remove_reaction(stored.channel_id, stored.id, emoji, self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.unreact")

    async def set_reaction(self, message: MessageLike, emoji: str, *, reacted: bool) -> None:
        stored = self._message(message)
        permissions = reaction_permissions(stored, emoji, reacted=reacted)
        self._env.backend.require_permissions(self.guild.id, self.id, stored.channel_id, *permissions)
        self._env.backend.set_reaction(stored.channel_id, stored.id, emoji, self.id, reacted)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.set_reaction")

    async def send_dm(self, content: str = "", **kwargs: Any) -> discord.Message:
        return await self.user.send_dm(content, **kwargs)

    # ---------------------------------------------------------- app commands

    def _resolve_root(self, name: str, type: int, channel_id: int) -> dict[str, Any]:
        """Find and visibility-check a registered command by exact name."""
        return _resolve_visible_command(self, channel_id, name, type)

    async def slash(self, channel: ChannelHandle, name: str, /, **options: Any) -> InteractionResult:
        """Invoke a synced slash command; a shadowed name resolves to its guild command."""
        self._check(channel, "view_channel")
        return await _slash(self, channel, name, options)

    def available_commands(self, channel: ChannelHandle) -> tuple[str, ...]:
        """List accepted slash invocations once; shadowed names resolve to guild commands."""
        try:
            self._check(channel, "view_channel")
        except (BackendError, SetupError):
            return ()
        commands = self._env.backend.visible_commands(user_id=self.id, channel_id=channel.id)
        return tuple(
            dict.fromkeys(
                " ".join(path)
                for command in commands
                for path, _leaf in _interactions.command_leaves(command)
            )
        )

    async def context_menu(
        self, channel: ChannelHandle, name: str, target: MemberActor | MessageLike
    ) -> InteractionResult:
        """Invoke a user or message context-menu command on a target."""
        self._check(channel, "view_channel")
        backend = self._env.backend
        if isinstance(target, MemberActor):
            _require_handle(self._env, target, guild_id=self.guild.id)
            command_type = AppCommandType.USER
            guild = backend.get_guild(self.guild.id)
            if target.id not in guild.members:
                raise SetupError("That target is no longer a member of this guild")
            resolved: dict[str, Any] = {
                "users": {str(target.id): dict(serializers.user_payload(backend.get_user(target.id)))},
                "members": {
                    str(target.id): dict(
                        serializers.member_payload(backend, guild, guild.members[target.id], with_user=False)
                    )
                },
            }
        else:
            command_type = AppCommandType.MESSAGE
            stored = self._message(target)
            if stored.channel_id != channel.id:
                raise SetupError("Context-menu targets must belong to the invocation channel")
            resolved = {"messages": {str(target.id): dict(serializers.message_payload(backend, stored))}}
        # Context-menu names contain spaces and never nest, so resolve the full
        # name directly rather than treating words as a subcommand path.
        root = self._resolve_root(name, command_type, channel.id)
        data = {
            "id": root["id"],
            "name": root["name"],
            "type": command_type,
            "target_id": str(target.id),
            "resolved": resolved,
        }
        return await self._dispatch_interaction(InteractionType.APPLICATION_COMMAND, channel, data)

    async def autocomplete(
        self, channel: ChannelHandle, name: str, option: str, value: str, /, **filled: Any
    ) -> list[dict[str, Any]]:
        """Type into an autocomplete option; returns the choices the bot offered."""
        return await _autocomplete(self, channel, name, option, value, filled)

    # ------------------------------------------------------------ components
    async def click(
        self,
        message: MessageLike,
        *,
        label: str | None = None,
        custom_id: str | None = None,
    ) -> InteractionResult:
        """Click one interactive button, including buttons nested in V2 layouts."""
        return await _component_click(self, message, label=label, custom_id=custom_id)

    async def select(
        self,
        message: MessageLike,
        values: Sequence[Any],
        *,
        custom_id: str | None = None,
    ) -> InteractionResult:
        """Choose values in a select menu.

        String values are strings; entity values are existing
        :class:`UserHandle`/:class:`MemberActor`, :class:`RoleHandle`, or
        :class:`ChannelHandle` handles. Modal values use this same contract.
        """
        return await _component_select(self, message, values, custom_id=custom_id)

    async def submit_modal(self, shown: InteractionResult, values: dict[str, Any]) -> InteractionResult:
        """Fill and submit a modal shown to this user.

        Values are strings for text inputs and string selects, existing entity
        handles for entity selects, booleans for checkboxes, and
        ``(filename, bytes)`` tuples for file uploads (a sequence of tuples for
        multi-file controls). Optional controls may be omitted.
        """
        from ._modal import _submit_modal

        return await _submit_modal(self, shown, values)

    # ------------------------------------------------------------------ polls

    async def set_poll_votes(self, message: MessageLike, *, answers: Sequence[int]) -> None:
        stored = self._message(message)
        self._env.backend.set_poll_votes(stored.channel_id, stored.id, answers, self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.set_poll_votes")

    async def vote(self, message: MessageLike, *, answer: int) -> None:
        """Cast (or move) this user's vote to ``answer`` (a 1-based answer id)."""
        stored = self._message(message)
        self._env.backend.add_poll_vote(stored.channel_id, stored.id, answer, self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.vote")

    async def remove_vote(self, message: MessageLike, *, answer: int) -> None:
        """Retract this user's vote for ``answer``."""
        stored = self._message(message)
        self._env.backend.remove_poll_vote(stored.channel_id, stored.id, answer, self.id)
        self._env._mark_mutation()
        await self._env._settle_internal(dispatch="MEMBER.remove_vote")

    # ------------------------------------------------------------------ voice

    async def join_voice(
        self, channel: ChannelHandle, *, self_mute: bool = False, self_deaf: bool = False
    ) -> None:
        """Connect to a voice/stage channel (state only — no audio).

        A full channel refuses members without ``move_members``.
        """
        self._check(channel, "connect")
        backend = self._env.backend
        others = [
            state
            for state in backend.get_guild(self.guild.id).voice_states.values()
            if state.channel_id == channel.id and state.user_id != self.id
        ]
        limit = backend.get_channel(channel.id).user_limit
        if (
            limit
            and len(others) >= limit
            and not backend.has_permission_flags(self.guild.id, self.id, channel.id, "move_members")
        ):
            raise SetupError(f"That voice channel is full ({limit} members)")
        self._env.backend.set_voice_state(
            self.guild.id, self.id, channel.id, self_mute=self_mute, self_deaf=self_deaf
        )
        await self._env._settle_internal(dispatch="MEMBER.join_voice")

    async def leave_voice(self) -> None:
        """Disconnect from voice."""
        _require_available(self._env, self.guild.id)
        self._env.backend.set_voice_state(self.guild.id, self.id, None)
        await self._env._settle_internal(dispatch="MEMBER.leave_voice")

    async def set_voice(self, *, self_mute: bool | None = None, self_deaf: bool | None = None) -> None:
        """Update self-mute/self-deaf while connected."""
        _require_available(self._env, self.guild.id)
        state = self._env.backend.get_guild(self.guild.id).voice_states.get(self.id)
        if state is None:
            raise SetupError("This user is not connected to a voice channel")
        flags: dict[str, Any] = {}
        if self_mute is not None:
            flags["self_mute"] = self_mute
        if self_deaf is not None:
            flags["self_deaf"] = self_deaf
        self._env.backend.set_voice_state(self.guild.id, self.id, state.channel_id, **flags)
        await self._env._settle_internal(dispatch="MEMBER.set_voice")

    # -------------------------------------------------------- scheduled events

    def _event_id(self, event: Any) -> int:
        _require_available(self._env, self.guild.id)
        if isinstance(event, int):
            return event
        if isinstance(event, discord.ScheduledEvent):
            if not resource_belongs_to_states(event, self._env._message_states):
                raise SetupError("That event must belong to this environment")
            if event.guild_id != self.guild.id:
                raise SetupError("That event must belong to this guild")
        elif isinstance(event, ScheduledEvent):
            if self._env.backend.get_guild(self.guild.id).scheduled_events.get(event.id) is not event:
                raise SetupError("That event must belong to this guild and environment")
        elif hasattr(event, "_env"):
            _require_handle(self._env, event, guild_id=self.guild.id)
        return event.id

    async def subscribe_event(self, event: Any) -> None:
        """Mark interest in a scheduled event (accepts an id or a handle with ``.id``)."""
        event_id = self._event_id(event)
        self._env.backend.set_scheduled_event_subscription(self.guild.id, event_id, self.id, True)
        await self._env._settle_internal(dispatch="MEMBER.subscribe_event")

    async def unsubscribe_event(self, event: Any) -> None:
        event_id = self._event_id(event)
        self._env.backend.set_scheduled_event_subscription(self.guild.id, event_id, self.id, False)
        await self._env._settle_internal(dispatch="MEMBER.unsubscribe_event")

    # -------------------------------------------------------------- plumbing

    async def _dispatch_interaction(
        self,
        type: int,
        channel: ChannelHandle,
        data: dict[str, Any],
        *,
        extra: dict[str, Any] | None = None,
        source_message_id: int | None = None,
    ) -> InteractionResult:
        return await _dispatch_actor_interaction(
            self,
            type,
            channel,
            data,
            extra=extra,
            source_message_id=source_message_id,
        )

    def __repr__(self) -> str:
        return f"<MemberActor id={self.id} name={self.name!r} guild={self.guild.id}>"


def _unsynced_fallback(actor: Any, name: str, type: int) -> dict[str, Any]:
    tree = getattr(actor._env.bot, "tree", None)
    guild = getattr(actor, "guild", None)
    scopes = (discord.Object(guild.id), None) if guild is not None else (None,)
    in_tree = None
    if tree is not None:
        for scope in scopes:
            for cmd in tree.get_commands(guild=scope, type=discord.AppCommandType(type)):
                if cmd.name == name:
                    in_tree = (cmd, scope)
                    break
            if in_tree is not None:
                break
    if in_tree is None:
        raise SetupError(f"No application command named '{name}' exists")
    assert tree is not None
    if actor._env.strict_sync:
        raise SetupError(
            f"Command '{name}' exists in the command tree but was never synced — "
            "did you forget `await bot.tree.sync()`? "
            "(Pass strict_sync=False to simcord.run to auto-register unsynced commands.)"
        )
    cmd, scope = in_tree
    guild_id = guild.id if scope is not None and guild is not None else None
    command_path = f"/applications/{actor._env.backend.application_id}"
    if guild_id is not None:
        command_path += f"/guilds/{guild_id}"
    registered = dispatch(
        actor._env.backend,
        "PUT",
        f"{command_path}/commands",
        json=[c.to_dict(tree) for c in tree.get_commands(guild=scope)],
    )
    return next(
        c for c in registered if c["name"] == name and c.get("type", AppCommandType.CHAT_INPUT) == type
    )


def _check_command_access(actor: Any, channel_id: int, name: str, root: dict[str, Any]) -> None:
    if root.get("nsfw"):
        raise NotImplementedError("NSFW command features are not supported.")
    access = command_access(actor._env.backend, root, user_id=actor.id, channel_id=channel_id)
    if not access.allowed:
        reason = access.reason or "unknown"
        error = SetupError(
            f"Command '/{name}' is not visible to this user here — "
            f"a real user could not run it (reason: {reason})"
        )
        fixes = {
            "scope": "Use a command registered for this guild or a global command.",
            "context": "Allow this context with `@app_commands.allowed_contexts(...)` or `@app_commands.guild_only()` / `dm_permission`.",
            "archived-thread": "Send a message to the thread, or unarchive it, first.",
            "use-application-commands": "Grant this member the `use_application_commands` permission.",
            "channel-denied": "Remove the channel deny or seed an allow with `guild.set_command_permissions(...)`.",
            "override-denied": "Remove the member/role deny or seed an allow with `guild.set_command_permissions(...)`.",
            "default-member-permissions": "Grant the command's default member permissions or seed a command allow with `guild.set_command_permissions(...)`.",
        }
        error.add_note(
            fixes.get(reason, "Adjust the command's visibility settings for this user and channel.")
        )
        raise error


def _resolve_visible_command(actor: Any, channel_id: int, name: str, type: int) -> dict[str, Any]:
    """Resolve a command and enforce the same visibility rules as the picker."""
    guild = getattr(actor, "guild", None)
    guild_id = guild.id if guild is not None else None
    root = actor._env.backend.find_command(name, guild_id, type=type)
    if root is None:
        root = _unsynced_fallback(actor, name, type)
    _check_command_access(actor, channel_id, name, root)
    return root


async def _slash(
    actor: Any,
    channel: ChannelHandle,
    name: str,
    options: dict[str, Any],
    *,
    root: dict[str, Any] | None = None,
) -> InteractionResult:
    _check_actor_channel(actor, channel)
    parts = name.split()
    if root is None:
        root = _resolve_visible_command(actor, channel.id, parts[0], AppCommandType.CHAT_INPUT)
    else:
        _check_command_access(actor, channel.id, parts[0], root)
    leaf, nesting = _interactions.walk_to_subcommand(root, parts[1:])
    leaf_options, resolved = _interactions.build_options(actor, name, leaf, options, channel_id=channel.id)
    data: dict[str, Any] = {
        "id": root["id"],
        "name": root["name"],
        "type": root.get("type", AppCommandType.CHAT_INPUT),
        "options": _interactions.nest_options(root, nesting, leaf_options),
    }
    if resolved:
        data["resolved"] = resolved
    if root.get("guild_id"):
        data["guild_id"] = root["guild_id"]
    return await _dispatch_actor_interaction(actor, InteractionType.APPLICATION_COMMAND, channel, data)


async def _slash_resolved(
    actor: Any, channel: ChannelHandle, name: str, options: dict[str, Any], root: dict[str, Any]
) -> InteractionResult:
    """Invoke a pre-authorized catalog root under the public slash operation guard."""
    actor._env._begin_operation("slash")
    try:
        if isinstance(actor, MemberActor):
            actor._check(channel, "view_channel")
        _check_user_dm_channel(actor, channel.id)
        return await _slash(actor, channel, name, options, root=root)
    finally:
        actor._env._end_operation()


async def _autocomplete(
    actor: Any,
    channel: ChannelHandle,
    name: str,
    option: str,
    value: str,
    filled: dict[str, Any],
) -> list[dict[str, Any]]:
    result = await _autocomplete_result(actor, channel, name, option, value, filled)
    return result.autocomplete_choices or []


async def _autocomplete_result(
    actor: Any,
    channel: ChannelHandle,
    name: str,
    option: str,
    value: str,
    filled: dict[str, Any],
    *,
    root: dict[str, Any] | None = None,
) -> InteractionResult:
    """Dispatch autocomplete while retaining answered-versus-unanswered state."""
    _check_actor_channel(actor, channel)
    _check_user_dm_channel(actor, channel.id)
    parts = name.split()
    if root is None:
        root = _resolve_visible_command(actor, channel.id, parts[0], AppCommandType.CHAT_INPUT)
    else:
        _check_command_access(actor, channel.id, parts[0], root)
    leaf, nesting = _interactions.walk_to_subcommand(root, parts[1:])
    declared = {item["name"]: item for item in leaf.get("options") or []}
    if option not in declared:
        raise _interactions.OptionError(
            "option-unknown", option, f"Command '{name}' has no option '{option}'"
        )
    focused = declared[option]
    if not focused.get("autocomplete"):
        raise SetupError(f"Option '{option}' of '{name}' does not enable autocomplete")
    leaf_options, _resolved = _interactions.build_options(
        actor, name, leaf, filled, partial=True, channel_id=channel.id
    )
    leaf_options.append({"name": option, "type": focused["type"], "value": value, "focused": True})
    data = {
        "id": root["id"],
        "name": root["name"],
        "type": root.get("type", AppCommandType.CHAT_INPUT),
        "options": _interactions.nest_options(root, nesting, leaf_options),
    }
    if root.get("guild_id"):
        data["guild_id"] = root["guild_id"]
    result = await _dispatch_actor_interaction(
        actor, InteractionType.APPLICATION_COMMAND_AUTOCOMPLETE, channel, data
    )
    return result


async def _autocomplete_result_resolved(
    actor: Any,
    channel: ChannelHandle,
    name: str,
    option: str,
    value: str,
    filled: dict[str, Any],
    root: dict[str, Any],
) -> InteractionResult:
    """Dispatch catalog autocomplete under the public autocomplete operation guard."""
    actor._env._begin_operation("autocomplete")
    try:
        return await _autocomplete_result(actor, channel, name, option, value, filled, root=root)
    finally:
        actor._env._end_operation()


def _channel_id_of(message: MessageLike, env: Env, *, dm_user_id: int | None = None) -> int:
    if isinstance(message, ResponseMessage):
        if message._env is not env:
            raise SetupError("That message must belong to this environment")
        return message.channel_id
    if not isinstance(message, discord.Message) or not message_belongs_to_states(
        message, env._message_states
    ):
        raise SetupError("That message must belong to this environment")
    channel = message.channel
    if channel is None:
        channel_id = env.backend.dm_channels.get(dm_user_id) if dm_user_id is not None else None
        if channel_id is None:
            raise SetupError("That message is not bound to a channel")
        return channel_id
    return channel.id


_ENTITY_SELECT_HANDLES: dict[ComponentType, tuple[type, ...]] = {
    ComponentType.USER_SELECT: (UserHandle, MemberActor),
    ComponentType.ROLE_SELECT: (RoleHandle,),
    ComponentType.CHANNEL_SELECT: (ChannelHandle,),
    ComponentType.MENTIONABLE_SELECT: (UserHandle, MemberActor, RoleHandle),
}


def _check_actor_channel(actor: Any, channel: ChannelHandle) -> None:
    guild = getattr(actor, "guild", None)
    _require_handle(actor._env, channel)
    _check_user_dm_channel(actor, channel.id)
    _require_handle(actor._env, channel, guild_id=guild.id if guild is not None else None)
    _require_available(actor._env, guild.id if guild is not None else None)
    if not can_access_channel(actor._env, channel.id, actor):
        raise SetupError("That channel is not accessible to this user")


def _check_user_dm_channel(actor: Any, channel_id: int) -> None:
    if isinstance(actor, MemberActor) and actor._env.backend.dm_channels.get(actor.id) == channel_id:
        raise SetupError(
            "MemberActor is scoped to its guild, not this user's bot DM — "
            "use member.user.send_dm(...) for messages or member.user for "
            "slash, autocomplete, click, select, and submit_modal. "
            "member.send_dm(...) remains supported"
        )
    if isinstance(actor, UserHandle) and actor._env.backend.dm_channels.get(actor.id) != channel_id:
        channel = actor._env.backend.channels.get(channel_id)
        if channel is not None and channel.guild_id is not None:
            raise SetupError(
                "UserHandle operations are DM-scoped — use a MemberActor belonging to "
                "the target guild for guild messages and interactions"
            )
        raise SetupError("UserHandle operations are restricted to this user's DM channel")


def _visible_message(actor: Any, message: MessageLike) -> Any:
    backend = actor._env.backend
    channel_id = _channel_id_of(
        message, actor._env, dm_user_id=actor.id if isinstance(actor, UserHandle) else None
    )
    _check_user_dm_channel(actor, channel_id)
    guild = getattr(actor, "guild", None)
    if guild is not None and backend.get_channel(channel_id).guild_id != guild.id:
        raise SetupError("That message is outside this member's guild")
    _require_available(actor._env, guild.id if guild is not None else None)
    stored = backend.get_message(channel_id, message.id)
    if not can_access_message(actor._env, channel_id, stored, actor):
        raise SetupError("That message is not visible to this user — a real user could not interact with it")
    return stored


def _find_component(
    rows: list[dict[str, Any]],
    *,
    types: tuple[int, ...],
    custom_id: str | None,
    label: str | None,
) -> dict[str, Any]:
    found = []
    for component in walk_components(rows):
        if component.get("type") not in types:
            continue
        if custom_id is not None and component.get("custom_id") != custom_id:
            continue
        if label is not None and component.get("label") != label:
            continue
        found.append(component)
    if not found:
        raise SetupError(
            f"No matching component (custom_id={custom_id!r}, label={label!r}) — "
            "a real user could not interact with it"
        )
    if len(found) > 1:
        raise SetupError(
            f"Ambiguous component (custom_id={custom_id!r}, label={label!r}); identify exactly one component"
        )
    component = found[0]
    if component.get("disabled"):
        raise SetupError("That component is disabled — a real user could not interact with it")
    return component


async def _component_click(
    actor: Any,
    message: MessageLike,
    *,
    label: str | None,
    custom_id: str | None,
) -> InteractionResult:
    stored = _visible_message(actor, message)
    button = _find_component(
        stored.components, types=(ComponentType.BUTTON,), custom_id=custom_id, label=label
    )
    if button.get("style") in (5, 6) or not button.get("custom_id"):
        raise SetupError("That button is a link or premium control, not an interactive callback")
    data: dict[str, Any] = {
        "custom_id": button["custom_id"],
        "component_type": ComponentType.BUTTON,
    }
    if button.get("id") is not None:
        data["id"] = button["id"]
    return await _component_interaction(actor, stored, data)


def _check_select_handles(menu_type: int, values: Sequence[Any]) -> None:
    allowed = _ENTITY_SELECT_HANDLES[ComponentType(menu_type)]
    for value in values:
        if not isinstance(value, allowed):
            names = " or ".join(t.__name__ for t in allowed)
            raise SetupError(f"{ComponentType(menu_type).name} expects {names}, got {type(value).__name__}")


def _as_values(values: Any) -> list[Any]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise SetupError("Select values must be a sequence")
    return list(values)


def _ensure_unique(values: Sequence[Any]) -> None:
    for index, value in enumerate(values):
        if any(value == previous for previous in values[:index]):
            raise SetupError("A select cannot contain duplicate values")


async def _component_select(
    actor: Any,
    message: MessageLike,
    values: Sequence[Any],
    *,
    custom_id: str | None,
) -> InteractionResult:
    stored = _visible_message(actor, message)
    menu = _find_component(stored.components, types=SELECT_TYPES, custom_id=custom_id, label=None)
    chosen = _as_values(values)
    menu_type = ComponentType(menu["type"])
    _ensure_unique(chosen)
    lo = menu.get("min_values", 1)
    hi = menu.get("max_values", 1)
    if not isinstance(lo, int) or not isinstance(hi, int) or not lo <= len(chosen) <= hi:
        raise SetupError(f"Select expects between {lo} and {hi} value(s), got {len(chosen)}")

    data: dict[str, Any] = {"custom_id": menu["custom_id"], "component_type": menu_type}
    if menu.get("id") is not None:
        data["id"] = menu["id"]
    if menu_type == ComponentType.STRING_SELECT:
        if not all(isinstance(value, str) for value in chosen):
            raise SetupError("STRING_SELECT expects string values")
        valid = {option["value"] for option in menu.get("options") or []}
        for value in chosen:
            if value not in valid:
                error = SetupError(f"Select option {value!r} does not exist")
                error.add_note(f"Available options: {sorted(valid)}")
                raise error
        data["values"] = chosen
    else:
        _check_select_handles(menu_type, chosen)
        resolved: dict[str, dict[str, Any]] = {}
        for value in chosen:
            _interactions.resolve_handle(actor, value, resolved, channel_id=stored.channel_id)
        data["values"] = [str(value.id) for value in chosen]
        data["resolved"] = resolved
    return await _component_interaction(actor, stored, data)


async def _component_interaction(actor: Any, stored: Any, data: dict[str, Any]) -> InteractionResult:
    backend = actor._env.backend
    if stored.flags & backend.IS_CROSSPOST_FLAG:
        raise NotImplementedError(
            "SimCord does not model using a component on a published copy: "
            "Discord does not document what the bot receives."
        )
    channel = ChannelHandle(actor._env, getattr(actor, "guild", None), backend.get_channel(stored.channel_id))
    meta = channel._channel.thread_metadata
    if meta is not None and meta.archived:
        raise NotImplementedError(
            "SimCord does not model using a component in an archived thread: "
            "Discord does not document what happens. Unarchive the thread first."
        )
    return await _dispatch_actor_interaction(
        actor,
        InteractionType.MESSAGE_COMPONENT,
        channel,
        data,
        extra={"message": dict(serializers.message_payload(backend, stored))},
        source_message_id=stored.id,
    )


async def _dispatch_actor_interaction(
    actor: Any,
    type: int,
    channel: ChannelHandle,
    data: dict[str, Any],
    *,
    extra: dict[str, Any] | None = None,
    source_message_id: int | None = None,
) -> InteractionResult:
    _check_actor_channel(actor, channel)
    backend = actor._env.backend
    # A modal opened before its thread was archived can still be submitted.
    if type != InteractionType.MODAL_SUBMIT:
        backend.require_thread_mutable(channel.id, actor.id)
    guild = getattr(actor, "guild", None)
    guild_id = guild.id if guild is not None else None
    record, payload = _interactions.base_payload(
        backend,
        type=type,
        channel_id=channel.id,
        guild_id=guild_id,
        user_id=actor.id,
        data=data,
    )
    if extra:
        payload.update(extra)
    if source_message_id is not None:
        record.source_message_id = source_message_id
    actor._env._notify_dispatch_observers(record)
    backend.emit("INTERACTION_CREATE", payload)
    await actor._env._settle_internal(dispatch="INTERACTION_CREATE")
    return InteractionResult(actor._env, record)


for _operation_name in (
    "send",
    "forward",
    "edit",
    "delete",
    "typing",
    "set_pinned",
    "set_reaction",
    "set_poll_votes",
    "react",
    "unreact",
    "send_dm",
    "slash",
    "context_menu",
    "autocomplete",
    "click",
    "select",
    "submit_modal",
    "vote",
    "remove_vote",
    "join_voice",
    "leave_voice",
    "set_voice",
    "subscribe_event",
    "unsubscribe_event",
):
    setattr(MemberActor, _operation_name, _guard_builder_operation(getattr(MemberActor, _operation_name)))
