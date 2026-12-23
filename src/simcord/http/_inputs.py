"""REST query inventory and input policies.

Includes options sent by discord.py 2.7.1's HTTPClient and AsyncWebhookAdapter,
plus options in the Discord API resource docs. Implemented routes not listed
here have no query options. The dispatcher never passes pending or ignored
options to handlers as if they were implemented.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any

from ..backend import errors

Validator = Callable[[Any, str], Any]


def text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise errors.invalid_form_body(f"{name} must be a string")
    return value


def object_value(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise errors.invalid_form_body(f"{name} must be an object")
    return value


def nullable(validate: Validator) -> Validator:
    def parse(value: Any, name: str) -> Any:
        return validate(value, name) if value is not None else None

    return parse


def array_of(validate: Validator) -> Validator:
    def parse(value: Any, name: str) -> list[Any]:
        if not isinstance(value, (list, tuple)):
            raise errors.invalid_form_body(f"{name} must be an array")
        return [validate(item, f"{name}.{index}") for index, item in enumerate(value)]

    return parse


def required_value(body: dict[str, Any], key: str, validate: Validator) -> Any:
    if key not in body:
        raise errors.invalid_form_body(f"Required field: {key}")
    return validate(body[key], key)


def number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise errors.invalid_form_body(f"{name} must be a number")
    return float(value)


def integer(value: Any, name: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(value, str) and value.removeprefix("-").isascii() and value.removeprefix("-").isdecimal():
        try:
            value = int(value)
        except ValueError:
            raise errors.invalid_form_body(f"{name} must be an integer") from None
    if not isinstance(value, int) or isinstance(value, bool):
        raise errors.invalid_form_body(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise errors.invalid_form_body(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise errors.invalid_form_body(f"{name} must be at most {maximum}")
    return value


def snowflake(value: Any, name: str) -> int:
    return integer(value, name, minimum=0, maximum=(1 << 64) - 1)


def boolean(value: Any, name: str) -> bool:
    if isinstance(value, str):
        value = value.lower()
    if isinstance(value, (int, str)) and value in (0, 1, "0", "1", "true", "false"):
        return value in (1, "1", "true")
    raise errors.invalid_form_body(f"{name} must be a boolean")


def strict_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise errors.invalid_form_body(f"{name} must be a boolean")
    return value


def int_choice(*choices: int) -> Validator:
    allowed = frozenset(choices)

    def parse(value: Any, name: str) -> int:
        parsed = integer(value, name)
        if parsed not in allowed:
            raise errors.invalid_form_body(f"{name} must be one of {sorted(allowed)}")
        return parsed

    return parse


def nonce_value(value: Any, name: str) -> str | int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise errors.invalid_form_body(f"{name} must be a string or integer")
    return value


def string_map(value: Any, name: str) -> dict[str, str]:
    mapping = object_value(value, name)
    return {text(k, f"{name}.key"): text(v, f"{name}.{k}") for k, v in mapping.items()}


def timestamp(value: Any, name: str) -> str:
    if isinstance(value, str):
        try:
            datetime.fromisoformat(value)
        except ValueError:
            pass
        else:
            return value
    raise errors.invalid_form_body(f"{name} must be an ISO 8601 timestamp")


_user_id = partial(integer, minimum=1, maximum=(1 << 64) - 1)
DELETE_MESSAGE_SECONDS = partial(integer, minimum=0, maximum=604800)


def _limit(maximum: int) -> Validator:
    return partial(integer, minimum=1, maximum=maximum)


def _sku_ids(value: Any, name: str) -> set[int]:
    if not isinstance(value, str):
        raise errors.invalid_form_body(f"{name} must be a comma-separated list of IDs")
    return {snowflake(item, name) for item in value.split(",")}


_COMMANDS = "/applications/{application_id}/commands"
_GUILD = "/guilds/{guild_id}"
_GUILD_COMMANDS = "/applications/{application_id}/guilds/{guild_id}/commands"
_CHANNEL = "/channels/{channel_id}"
_WEBHOOK = "/webhooks/{webhook_id}/{token}"
_WEBHOOK_MESSAGE = _WEBHOOK + "/messages/{message_id}"
_EVENT = _GUILD + "/scheduled-events/{event_id}"
_CALLBACK = "/interactions/{interaction_id}/{token}/callback"
_REACTIONS = _CHANNEL + "/messages/{message_id}/reactions/{emoji}"
_VOTERS = _CHANNEL + "/polls/{message_id}/answers/{answer_id}"

# Validate pending and no-effect options too. A pending pagination control does
# not have an effect on results yet, but it does not accept a malformed cursor.
QUERY = {
    ("GET", _COMMANDS): {"with_localizations": boolean},
    ("GET", _GUILD_COMMANDS): {"with_localizations": boolean},
    ("GET", "/applications/{application_id}/entitlements"): {
        "user_id": snowflake,
        "sku_ids": _sku_ids,
        "before": snowflake,
        "after": snowflake,
        "limit": _limit(100),
        "guild_id": snowflake,
        "exclude_ended": boolean,
        "exclude_deleted": boolean,
    },
    ("GET", "/skus/{sku_id}/subscriptions"): {
        "before": snowflake,
        "after": snowflake,
        "limit": _limit(100),
        "user_id": _user_id,
    },
    ("GET", "/skus/{sku_id}/subscriptions/{subscription_id}"): {"user_id": _user_id},
    ("GET", _CHANNEL + "/messages"): {
        "limit": _limit(100),
        "before": snowflake,
        "after": snowflake,
        "around": snowflake,
    },
    ("GET", _CHANNEL + "/messages/pins"): {"before": timestamp, "limit": _limit(50)},
    ("GET", _REACTIONS): {
        "limit": _limit(100),
        "after": snowflake,
        "type": partial(integer, minimum=0, maximum=1),
    },
    ("GET", _VOTERS): {"after": snowflake, "limit": _limit(100)},
    ("GET", _CHANNEL + "/thread-members"): {"with_member": boolean, "after": snowflake, "limit": _limit(100)},
    ("GET", _CHANNEL + "/thread-members/{user_id}"): {"with_member": boolean},
    ("GET", _CHANNEL + "/threads/archived/public"): {"before": timestamp, "limit": _limit(100)},
    ("GET", _CHANNEL + "/threads/archived/private"): {"before": timestamp, "limit": _limit(100)},
    ("GET", _CHANNEL + "/users/@me/threads/archived/private"): {"before": snowflake, "limit": _limit(100)},
    ("POST", _CHANNEL + "/threads"): {"use_nested_fields": boolean},
    ("GET", _GUILD): {"with_counts": boolean},
    ("GET", _GUILD + "/audit-logs"): {
        "user_id": snowflake,
        "action_type": integer,
        "before": snowflake,
        "after": snowflake,
        "limit": _limit(100),
    },
    ("GET", _GUILD + "/bans"): {"limit": _limit(1000), "before": snowflake, "after": snowflake},
    ("PUT", _GUILD + "/bans/{user_id}"): {"delete_message_seconds": DELETE_MESSAGE_SECONDS},
    ("GET", _GUILD + "/members"): {"limit": _limit(1000), "after": snowflake},
    ("GET", _GUILD + "/prune"): {"days": _limit(30)},
    ("GET", _GUILD + "/scheduled-events"): {"with_user_count": boolean},
    ("GET", _EVENT): {"with_user_count": boolean},
    ("GET", _EVENT + "/users"): {
        "limit": _limit(100),
        "with_member": boolean,
        "before": snowflake,
        "after": snowflake,
    },
    ("POST", _CALLBACK): {"with_response": boolean},
    ("GET", "/invites/{code}"): {"with_counts": boolean},
    ("GET", "/users/@me/guilds"): {
        "with_counts": boolean,
        "limit": _limit(200),
        "before": snowflake,
        "after": snowflake,
    },
    ("POST", _WEBHOOK): {"wait": boolean, "with_components": boolean, "thread_id": snowflake},
    ("GET", _WEBHOOK_MESSAGE): {"thread_id": snowflake},
    ("PATCH", _WEBHOOK_MESSAGE): {"thread_id": snowflake, "with_components": boolean},
    ("DELETE", _WEBHOOK_MESSAGE): {"thread_id": snowflake},
}

PRUNE_ROLES_REASON = "SimCord models inactivity as having no roles and cannot apply a role filter."
QUERY_REFUSED = {
    ("GET", _GUILD + "/prune"): {"include_roles": PRUNE_ROLES_REASON},
    ("GET", "/users/@me/guilds"): {"shard": "Large-bot REST shard filtering is not modeled."},
    ("GET", "/invites/{code}"): {
        "guild_scheduled_event_id": "Invite responses do not include scheduled event objects."
    },
}

PENDING_INPUTS = {
    ("GET", _CHANNEL + "/messages/pins", "query"): {"before": "S27", "limit": "S27"},
    ("GET", _REACTIONS, "query"): {"type": "S25"},
    ("GET", _CHANNEL + "/thread-members", "query"): {"with_member": "S26", "after": "S26", "limit": "S26"},
    ("GET", _CHANNEL + "/thread-members/{user_id}", "query"): {"with_member": "S26"},
    ("GET", _CHANNEL + "/threads/archived/public", "query"): {"before": "S25", "limit": "S25"},
    ("GET", _CHANNEL + "/threads/archived/private", "query"): {"before": "S25", "limit": "S25"},
    ("GET", _CHANNEL + "/users/@me/threads/archived/private", "query"): {"before": "S25", "limit": "S25"},
    ("GET", _GUILD, "query"): {"with_counts": "S26"},
    ("GET", "/invites/{code}", "query"): {"with_counts": "S26"},
    ("GET", "/users/@me/guilds", "query"): {"with_counts": "S26"},
    ("PUT", _GUILD + "/bans/{user_id}", "query"): {"delete_message_seconds": "S11"},
    ("PUT", _GUILD + "/bans/{user_id}", "body"): {"delete_message_seconds": "S11"},
    ("POST", _WEBHOOK, "query"): {"thread_id": "S05"},
    ("GET", _WEBHOOK_MESSAGE, "query"): {"thread_id": "S05"},
    ("PATCH", _WEBHOOK_MESSAGE, "query"): {"thread_id": "S05"},
    ("DELETE", _WEBHOOK_MESSAGE, "query"): {"thread_id": "S05"},
    ("POST", _CHANNEL + "/messages", "body"): {"nonce": "S29", "enforce_nonce": "S29"},
    ("POST", _CHANNEL + "/threads", "body"): {"invitable": "S38", "nonce": "S29", "enforce_nonce": "S29"},
    ("POST", _CALLBACK, "body"): {"nonce": "S29", "enforce_nonce": "S29"},
    ("POST", _WEBHOOK, "body"): {"nonce": "S29", "enforce_nonce": "S29"},
    ("POST", _GUILD + "/bulk-ban", "body"): {"delete_message_seconds": "S11"},
}

NO_EFFECT = {
    ("POST", _CHANNEL + "/threads", "query"): {
        "use_nested_fields": "Forum starter messages are always nested."
    },
    ("GET", _COMMANDS, "query"): {
        "with_localizations": "Command reads always include the stored localization dictionaries."
    },
    ("GET", _GUILD_COMMANDS, "query"): {
        "with_localizations": "Command reads always include the stored localization dictionaries."
    },
    ("GET", _GUILD + "/prune", "query"): {
        "days": "Offline prune estimates use role membership, not activity history."
    },
    ("POST", "/guilds", "body"): {"icon": "Guild images are not stored."},
    ("POST", _GUILD + "/emojis", "body"): {"image": "Emoji images are not stored."},
    ("POST", "/applications/{application_id}/emojis", "body"): {"image": "Emoji images are not stored."},
    ("POST", _CHANNEL + "/webhooks", "body"): {"avatar": "Webhook profile images are not stored."},
    ("POST", _CHANNEL + "/invites", "body"): {"unique": "SimCord always issues a new invite code."},
    ("POST", _GUILD + "/scheduled-events", "body"): {"image": "Event cover images are not stored."},
    ("POST", "/stage-instances", "body"): {
        "send_start_notification": "Stage start notifications are not simulated."
    },
    ("POST", _CHANNEL + "/messages", "body"): {"attachments": "New attachments use the uploaded files."},
    ("POST", _CHANNEL + "/threads", "body"): {
        "attachments": "Forum starter attachments use the uploaded files."
    },
    ("POST", _CALLBACK, "body"): {
        "attachments": "New attachments use the uploaded files.",
        "tts": "Interaction message edits do not change text-to-speech.",
    },
    ("POST", _WEBHOOK, "body"): {
        "attachments": "New attachments use the uploaded files.",
        "username": "Interaction followups use the application's identity.",
        "avatar_url": "Interaction followups use the application's identity.",
        "tts": "Completing a deferred response does not change text-to-speech.",
    },
    ("PATCH", _CHANNEL + "/messages/{message_id}", "body"): {
        "tts": "Message edits do not change text-to-speech."
    },
    ("PATCH", _WEBHOOK_MESSAGE, "body"): {"tts": "Message edits do not change text-to-speech."},
    ("PATCH", _WEBHOOK + "/messages/@original", "body"): {
        "tts": "Message edits do not change text-to-speech."
    },
}
