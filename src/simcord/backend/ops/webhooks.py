"""Webhooks."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, cast

from ...enums import MessageType
from .. import errors
from ..models import SystemMessageMetadata, User, Webhook
from .base import BackendBase

if TYPE_CHECKING:
    from ..state import Backend


class WebhookMixin(BackendBase):
    def create_webhook(
        self,
        channel_id: int,
        name: str,
        creator_id: int,
        *,
        application_id: int | None = None,
        source_channel_id: int | None = None,
    ) -> Webhook:
        channel = self.get_channel(channel_id)
        webhook_id = self.snowflake()
        # A webhook authors its own messages: on real Discord the message's
        # author.id equals the webhook id. Register the authoring bot user under
        # that same id so provenance checks like ``author.id == webhook_id`` hold.
        webhook_user = User(id=webhook_id, name=name, bot=True)
        self.users[webhook_id] = webhook_user
        webhook = Webhook(
            id=webhook_id,
            token=f"simcord_webhook_{webhook_id:052d}" if source_channel_id is None else None,
            channel_id=channel_id,
            guild_id=channel.guild_id,
            name=name,
            creator_id=creator_id,
            webhook_user_id=webhook_id,
            application_id=application_id,
            source_channel_id=source_channel_id,
        )
        self.webhooks[webhook.id] = webhook
        if webhook.token is not None:
            self.webhook_tokens[webhook.token] = webhook.id
        self._emit_webhooks_update(channel_id)
        return webhook

    def follow_channel(self, source_id: int, destination_id: int, user_id: int) -> Webhook:
        """Repeat an announcement channel's published messages in another channel.

        Discord names the webhook after the followed server, and posts a notice
        that points at the followed channel.
        """
        backend = cast("Backend", self)
        source = self.get_channel(source_id)
        name = self.guilds[cast("int", source.guild_id)].name
        webhook = self.create_webhook(destination_id, name, user_id, source_channel_id=source_id)
        notice = backend.prepare_message(
            destination_id,
            user_id,
            name,
            message_type=MessageType.CHANNEL_FOLLOW_ADD,
            system_metadata=SystemMessageMetadata(),
        )
        notice.reference = {"type": 0, "channel_id": str(source_id), "guild_id": str(source.guild_id)}
        backend.commit_message(notice)
        return webhook

    def channel_followers(self, channel_id: int) -> list[Webhook]:
        return [webhook for webhook in self.webhooks.values() if webhook.source_channel_id == channel_id]

    def get_webhook(self, webhook_id: int) -> Webhook:
        webhook = self.webhooks.get(webhook_id)
        if webhook is None:
            raise errors.unknown_webhook()
        return webhook

    def edit_webhook(self, webhook_id: int, changes: Mapping[str, Any]) -> Webhook:
        """Edit a webhook's name and/or channel, announcing WEBHOOKS_UPDATE."""
        webhook = self.get_webhook(webhook_id)
        if changes.get("name") is not None:
            webhook.name = self.users[webhook.webhook_user_id].name = changes["name"]
        if changes.get("channel_id") is not None:
            webhook.channel_id = int(changes["channel_id"])
        self._emit_webhooks_update(webhook.channel_id)
        return webhook

    def delete_webhook(self, webhook_id: int) -> None:
        webhook = self.get_webhook(webhook_id)
        self._drop_webhook(webhook)
        self._emit_webhooks_update(webhook.channel_id)

    def _drop_webhook(self, webhook: Webhook) -> None:
        del self.webhooks[webhook.id]
        if webhook.token is not None:
            del self.webhook_tokens[webhook.token]

    def _emit_webhooks_update(self, channel_id: int) -> None:
        channel = self.get_channel(channel_id)
        payload: dict[str, Any] = {"channel_id": str(channel_id)}
        if channel.guild_id is not None:
            payload["guild_id"] = str(channel.guild_id)
        self.emit("WEBHOOKS_UPDATE", payload)
