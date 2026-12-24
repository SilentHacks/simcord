from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Webhook:
    id: int
    token: str | None  # a channel follower has none: only Discord posts with it
    channel_id: int
    guild_id: int | None
    name: str
    creator_id: int
    webhook_user_id: int  # the synthetic user webhook messages are authored as
    application_id: int | None = None
    #: The announcement channel a channel follower repeats. It outlives that channel.
    source_channel_id: int | None = None
