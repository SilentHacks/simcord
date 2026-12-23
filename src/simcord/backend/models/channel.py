from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ...enums import ChannelType, OverwriteType

THREAD_TYPES = (ChannelType.NEWS_THREAD, ChannelType.PUBLIC_THREAD, ChannelType.PRIVATE_THREAD)
#: The minutes a thread may wait before archiving itself.
AUTO_ARCHIVE_DURATIONS = (60, 1440, 4320, 10080)
PINNED_FLAG = 1 << 1  # a forum post kept at the top of its forum


@dataclass
class Overwrite:
    target_id: int
    type: OverwriteType  # ROLE or MEMBER
    allow: int = 0
    deny: int = 0


@dataclass
class ThreadMetadata:
    archived: bool = False
    auto_archive_duration: int = 1440
    archive_timestamp: str = ""
    locked: bool = False
    create_timestamp: str = ""
    invitable: bool = True


@dataclass
class Channel:
    id: int
    type: int
    name: str | None = None
    guild_id: int | None = None
    position: int = 0
    overwrites: list[Overwrite] = field(default_factory=list)
    topic: str | None = None
    parent_id: int | None = None
    rate_limit_per_user: int = 0
    flags: int = 0
    last_message_id: int | None = None
    recipient_ids: list[int] = field(default_factory=list)  # DM channels
    slowmode_until: dict[int, datetime] = field(default_factory=dict)  # by user id
    # What a new thread gets when its creator does not say
    default_auto_archive_duration: int | None = None
    default_thread_rate_limit_per_user: int = 0
    # Voice/stage-only fields
    bitrate: int = 64000
    user_limit: int = 0
    rtc_region: str | None = None
    video_quality_mode: int = 1
    # Forum-only fields
    available_tags: list[dict[str, Any]] = field(default_factory=list)
    default_reaction_emoji: dict[str, Any] | None = None
    default_sort_order: int | None = None
    default_forum_layout: int = 0
    # Thread-only fields
    owner_id: int | None = None
    thread_metadata: ThreadMetadata | None = None
    message_count: int = 0  # leaves out the initial message and deleted ones
    total_message_sent: int = 0  # the same, but deleting does not lower it
    applied_tags: list[int] = field(default_factory=list)  # forum-post threads
    thread_members: dict[int, str] = field(default_factory=dict)  # user_id -> join ISO

    @property
    def is_thread(self) -> bool:
        return self.type in THREAD_TYPES

    def permission_channel_id(self) -> int:
        """Threads inherit permissions from their parent channel."""
        return self.parent_id if self.is_thread and self.parent_id else self.id
