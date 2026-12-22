"""Invites."""

from __future__ import annotations

import datetime

from .. import errors, serializers
from .._deadlines import parse_deadline
from ..models import Invite
from .base import BackendBase


class InviteMixin(BackendBase):
    def _schedule_invite(self, invite: Invite) -> None:
        self._invite_deadlines.set(
            invite.code,
            parse_deadline(invite.expires_at) if invite.expires_at is not None else None,
            (self._invite_order[invite.code],),
        )

    def _drop_invite(self, code: str, *, emit: bool = False) -> Invite | None:
        invite = self.invites.pop(code, None)
        self._invite_deadlines.set(code, None, ())
        self._invite_order.pop(code, None)
        if invite is None:
            return None
        guild = self.guilds.get(invite.guild_id)
        if guild is not None and guild.vanity_url_code == code:
            guild.vanity_url_code = None
        if emit:
            self.emit(
                "INVITE_DELETE",
                {
                    "code": code,
                    "channel_id": str(invite.channel_id),
                    "guild_id": str(invite.guild_id),
                },
            )
        return invite

    def set_vanity_url(self, guild_id: int, code: str) -> None:
        """Install a fixture-owned vanity invite without an API invite event."""
        guild = self.get_guild(guild_id)
        if not guild.channel_ids:
            raise errors.SetupError("set_vanity_url needs a channel; create one first")
        if guild.vanity_url_code is not None and guild.vanity_url_code != code:
            self._drop_invite(guild.vanity_url_code, emit=False)
        invite = Invite(
            code=code,
            guild_id=guild_id,
            channel_id=guild.channel_ids[0],
            inviter_id=self.bot_user.id,
            created_at=self.now_iso(),
        )
        guild.vanity_url_code = code
        self.invites[code] = invite
        self._invite_order[code] = self._registration_order()
        self._schedule_invite(invite)

    def create_invite(
        self,
        channel_id: int,
        inviter_id: int,
        *,
        max_uses: int = 0,
        max_age: int = 86400,
        temporary: bool = False,
    ) -> Invite:
        channel = self.get_channel(channel_id)
        invite = Invite(
            code=f"sc{self.snowflake() % 100000000:08d}",
            guild_id=channel.guild_id,  # type: ignore[arg-type]
            channel_id=channel_id,
            inviter_id=inviter_id,
            created_at=self.now_iso(),
            max_uses=max_uses,
            max_age=max_age,
            temporary=temporary,
            expires_at=self.iso_after(max_age) if max_age else None,
        )
        self.invites[invite.code] = invite
        self._invite_order[invite.code] = self._registration_order()
        self._schedule_invite(invite)
        self.emit("INVITE_CREATE", serializers.invite_payload(self, invite, with_inviter=True))
        return invite

    def next_invite_deadline(self) -> datetime.datetime | None:
        return self._invite_deadlines.next()

    def expire_due_invites(self) -> None:
        """Drop any invites whose expiry has passed on the virtual clock."""
        now = datetime.datetime.fromisoformat(self.now_iso())
        with self._invite_deadlines.due(now) as due:
            for code in due:
                invite = self.invites.get(code)
                if invite is None or invite.expires_at is None:
                    self._invite_deadlines.set(code, None, ())
                    continue
                if datetime.datetime.fromisoformat(invite.expires_at) <= now:
                    self._drop_invite(code, emit=False)

    def get_invite(self, code: str) -> Invite:
        self.expire_due_invites()
        invite = self.invites.get(code)
        if invite is None:
            raise errors.unknown_invite()
        return invite

    def use_invite(self, code: str) -> Invite:
        """Record one invite use and expire it once ``max_uses`` is reached."""
        invite = self.get_invite(code)
        invite.uses += 1
        if invite.max_uses > 0 and invite.uses >= invite.max_uses:
            self._drop_invite(code, emit=False)
        return invite

    def delete_invite(self, code: str) -> Invite:
        invite = self.get_invite(code)
        self._drop_invite(code, emit=True)
        return invite
