"""Route table mapping (method, path template) -> backend handlers.

Unknown routes always fail loudly with :class:`RouteNotImplemented` — a
testing tool must never silently fake success. The router also services
test-injected faults (``env.inject_error``) and records every call to
``backend.http_requests``.
"""

from __future__ import annotations

import copy
import fnmatch
import json as _json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from ..backend import Backend, errors
from ..backend.errors import BackendError, UnavailableGuildRequest
from ..backend.models import Channel, Message
from ..enums import CallbackType
from ..types import HttpLogEntry


class RouteNotImplemented(BackendError):
    """An unimplemented route — a parity gap that must surface loudly.

    Although it subclasses :class:`BackendError`, the transports catch it (and
    :class:`UnsupportedField`) *before* the generic ``except BackendError`` that
    maps backend failures onto Discord errors, so it is never disguised as an
    ``HTTPException`` a broad ``except`` could swallow. For the same reason a
    handler must never wrap a route lookup or :meth:`RequestContext.fields` in a
    broad ``except BackendError`` — doing so would re-hide the parity gap.
    """

    def __init__(self, method: str, path: str) -> None:
        super().__init__(501, 0, f"simcord does not implement '{method} {path}' yet.")
        self.method = method
        self.path = path
        self.add_note(
            "See the parity matrix in the docs; please open an issue if your bot needs this route: "
            "https://github.com/SilentHacks/simcord/issues"
        )


class UnsupportedField(BackendError):
    """A handler was sent a request field it does not honour.

    The field-level analogue of :class:`RouteNotImplemented`: silently dropping
    an edit field would let a bot test pass while the real edit diverges. Like
    ``RouteNotImplemented`` it is *not* disguised as an ``HTTPException`` (the
    transports re-raise it), so a broad ``except discord.HTTPException`` cannot
    swallow a parity gap. It does subclass :class:`BackendError`, so — as with
    ``RouteNotImplemented`` — a handler must never wrap :meth:`RequestContext.fields`
    in a broad ``except BackendError``, which would re-hide the gap.
    """

    def __init__(self, method: str, path: str, fields: list[str], *, note: str | None = None) -> None:
        joined = ", ".join(fields)
        super().__init__(
            501, 0, f"simcord does not implement the field(s) [{joined}] on '{method} {path}' yet."
        )
        self.method = method
        self.path = path
        self.fields = list(fields)
        # ``note`` lets a handler explain a *deliberate* refusal (a real discord.py
        # field simcord will not model), so the failure reads as a considered gap
        # rather than an unfinished route; otherwise point at the parity matrix.
        self.add_note(
            note
            or "See the parity matrix in the docs; please open an issue if your bot needs this field: "
            "https://github.com/SilentHacks/simcord/issues"
        )


@dataclass
class RequestContext:
    backend: Backend
    args: dict[str, str]
    json: Any | None = None
    params: dict[str, Any] = field(default_factory=dict)
    files: list[Any] = field(default_factory=list)
    #: The ``X-Audit-Log-Reason`` discord.py attached to this call, if any.
    reason: str | None = None
    method: str = ""
    path: str = ""
    #: Portal/API authorization, independent of the Gateway identify mask.
    message_content_access: bool = True

    def int_arg(self, name: str) -> int:
        return int(self.args[name])

    def fields(
        self,
        *handled: str,
        ignore: tuple[str, ...] = (),
        reject: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Pull the recognised ``handled`` keys out of the JSON body, failing
        loudly on any other key.

        Replaces the ``{k: body[k] for k in editable if k in body}`` idiom that
        silently dropped unrecognised edit fields. ``ignore`` names keys we
        deliberately accept-and-discard (e.g. a field Discord lets you send but
        that has no meaning for an offline test). ``reject`` maps a real discord.py
        field simcord deliberately will *not* model onto the reason why; sending one
        raises :class:`UnsupportedField` carrying that reason, so the refusal reads
        as a considered gap rather than an unfinished route. Anything neither
        handled, ignored nor rejected also raises — a parity gap must be loud.

        ``body`` defaults to the request's JSON body but may be an explicit dict for
        handlers whose payload is nested (e.g. an interaction callback's ``data`` or
        a forum post's starter ``message``), so those structured payloads get the
        same honesty guarantee as a top-level body instead of being read key-by-key.
        """
        body = self.body() if body is None else body
        reject = reject or {}
        refused = sorted(key for key in reject if key in body)
        if refused:
            raise UnsupportedField(
                self.method, self.path, refused, note=" ".join(reject[key] for key in refused)
            )
        allowed = set(handled) | set(ignore)
        unsupported = sorted(key for key in body if key not in allowed)
        if unsupported:
            raise UnsupportedField(self.method, self.path, unsupported)
        return {key: body[key] for key in handled if key in body}

    def list_fields(self, *handled: str, ignore: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        """The :meth:`fields` honesty guarantee for JSON-array bodies.

        The bulk reorder endpoints (``PATCH /guilds/{id}/roles`` and
        ``PATCH /guilds/{id}/channels``) send a *list* of per-item dicts rather
        than a single object, so :meth:`fields` does not apply. Vet every item's
        keys the same way — anything neither handled nor ignored across any item
        raises :class:`UnsupportedField` — and return the items unchanged so a
        parity gap in a bulk payload is just as loud as in a scalar one.
        """
        items = [item for item in (self.json or []) if isinstance(item, Mapping)]
        allowed = set(handled) | set(ignore)
        unsupported = sorted({key for item in items for key in item if key not in allowed})
        if unsupported:
            raise UnsupportedField(self.method, self.path, unsupported)
        return [dict(item) for item in items]

    def require_channel_permissions(self, channel_id: int, *names: str, denied_code: int = 50013) -> Channel:
        """Check the bot has ``names`` in a channel; return the channel.

        Consolidates the get-channel-then-permission-check preamble most route
        handlers share, so a missing check is a missing call rather than buried
        in a handler body.
        """
        channel = self.backend.get_channel(channel_id)
        self.backend.require_permissions(
            channel.guild_id, self.backend.bot_user.id, channel.id, *names, denied_code=denied_code
        )
        return channel

    def require_guild_permissions(self, guild_id: int, *names: str, denied_code: int = 50013) -> None:
        """Check the bot has guild-level ``names`` (no channel context)."""
        self.backend.require_permissions(
            guild_id, self.backend.bot_user.id, None, *names, denied_code=denied_code
        )

    def require_message(
        self, channel_id: int, message_id: int, *names: str, denied_code: int = 50013
    ) -> Message:
        """Authorize a bot-authenticated channel message before exposing or mutating it."""
        self.require_channel_permissions(channel_id, *names, denied_code=denied_code)
        message = self.backend.get_message(channel_id, message_id)
        # Ephemeral messages are available only through their interaction token,
        # never the bot-authenticated channel message API.
        if message.is_ephemeral:
            raise errors.unknown_message()
        return message

    def body(self) -> dict[str, Any]:
        return self.json if isinstance(self.json, dict) else {}

    def store_files(self, channel_id: int) -> list[dict[str, Any]]:
        attachments = []
        for f in self.files:
            data = f.fp.read()
            attachments.append(
                self.backend.cdn.store_attachment(
                    self.backend.snowflake(), channel_id, f.filename, data, f.description
                )
            )
        return attachments


Handler = Callable[[RequestContext], Any]
_ROUTES: dict[str, list[tuple[list[str], Handler]]] = {}


def route(method: str, template: str) -> Callable[[Handler], Handler]:
    def decorator(func: Handler) -> Handler:
        _ROUTES.setdefault(method, []).append((template.strip("/").split("/"), func))
        return func

    return decorator


def dispatch(
    backend: Backend,
    method: str,
    path: str,
    *,
    json: Any | None = None,
    params: dict[str, Any] | None = None,
    files: list[Any] | None = None,
    reason: str | None = None,
    message_content_access: bool = True,
) -> Any:
    entry_index = len(backend.http_requests)
    backend.http_requests.append(
        HttpLogEntry(method, path, copy.deepcopy(params or {}), copy.deepcopy(json), reason)
    )
    backend.transcript.append(
        ("HTTP", f"{method} {path}", copy.deepcopy(json) if isinstance(json, dict) else None)
    )
    segments = path.strip("/").split("/")
    # Prefer the most-literal match so e.g. ".../messages/pins" beats ".../messages/{message_id}".
    best: tuple[int, dict[str, str], Handler, list[str]] | None = None
    for template, handler in _ROUTES.get(method, ()):
        if len(template) != len(segments):
            continue
        args: dict[str, str] = {}
        literals = 0
        for tpl, seg in zip(template, segments, strict=True):
            if tpl.startswith("{") and tpl.endswith("}"):
                args[tpl[1:-1]] = seg
            elif tpl == seg:
                literals += 1
            else:
                break
        else:
            if best is None or literals > best[0]:
                best = (literals, args, handler, template)
    if best is None:
        # Preserve path-only fault injection, even on an unsupported route.
        _check_faults(backend, method, path, ())
        raise RouteNotImplemented(method, path)
    ctx = RequestContext(
        backend,
        best[1],
        json=json,
        params=params or {},
        files=files or [],
        reason=reason,
        method=method,
        path=path,
        message_content_access=message_content_access,
    )
    guild_ids = _request_guild_ids(ctx, best[3])
    if method == "POST":
        guild_ids += tuple(_message_source_guild_ids(ctx, best[3]))
    _check_faults(backend, method, path, guild_ids)
    for guild_id in guild_ids:
        if (
            guild_id is not None
            and (guild := backend.guilds.get(guild_id)) is not None
            and guild.unavailable
            and not guild.allow_outage_requests
        ):
            raise UnavailableGuildRequest(guild_id, f"{method} {path}", http=True)
    try:
        return best[2](ctx)
    except BackendError as error:
        if error.code in (50001, 50013, 160002):
            detail = getattr(error, "denial", None)
            if detail is None:
                detail = backend.record_denial(
                    "missing_access" if error.code == 50001 else "authorization",
                    actor_id=backend.bot_user.id,
                    code=error.code,
                    method=method,
                    path=path,
                    **{
                        key: int(value)
                        for key, value in ctx.args.items()
                        if key in ("guild_id", "channel_id")
                    },
                )
            backend.http_requests[entry_index] = replace(
                backend.http_requests[entry_index], denial=copy.deepcopy(detail)
            )
        raise


def _as_id(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError, OverflowError):
        # Ownership lookup is not request validation; leave it to the handler.
        return None


def _channel_guild(backend: Backend, value: Any) -> int | None:
    channel = backend.channels.get(_as_id(value) or 0)
    return channel.guild_id if channel is not None else None


def _request_guild_ids(ctx: RequestContext, template: list[str]) -> tuple[int | None, ...]:
    backend, args = ctx.backend, ctx.args
    if "guild_id" in args:
        return (_as_id(args["guild_id"]),)
    if "channel_id" in args:
        guild_id = _channel_guild(backend, args["channel_id"])
        if template[-1] == "followers":
            # Following reads from one guild and installs a webhook in another.
            return guild_id, _channel_guild(backend, ctx.body().get("webhook_channel_id"))
        return (guild_id,)
    if "interaction_id" in args:
        record = backend.interactions.get(_as_id(args["interaction_id"]) or 0)
        if record is not None and record.token == args["token"]:
            return (record.guild_id,)
        return ()
    if "webhook_id" in args:
        webhook_id = _as_id(args["webhook_id"])
        token = args.get("token")
        if (
            webhook_id == backend.application_id
            and token is not None
            and (ctx.method == "POST" or "messages" in template)
        ):
            record_id = backend.interaction_tokens.get(token)
            if record_id is not None:
                return (backend.interactions[record_id].guild_id,)
        webhook = backend.webhooks.get(webhook_id or 0)
        if webhook is not None and (token is None or token == webhook.token):
            return (webhook.guild_id,)
        return ()
    if "code" in args:
        invite = backend.invites.get(args["code"])
        return (invite.guild_id,) if invite is not None else ()
    if template == ["stage-instances"]:
        return (_channel_guild(backend, ctx.body().get("channel_id")),)
    return ()


def _message_source_guild_ids(ctx: RequestContext, template: list[str]) -> Iterator[int]:
    """Some sends read guild-owned sources as well as writing to the destination."""
    body = ctx.body()
    if template[0] == "interactions":
        if body.get("type") != CallbackType.CHANNEL_MESSAGE_WITH_SOURCE:
            return
        body = body.get("data")
    elif template == ["channels", "{channel_id}", "threads"]:
        body = body.get("message")
    elif template[-1] != "messages" and template[0] != "webhooks":
        return
    if not isinstance(body, dict):
        return
    reference = body.get("message_reference")
    if isinstance(reference, dict) and reference.get("type") == 1:
        source = _channel_guild(ctx.backend, reference.get("channel_id"))
        if source is not None:
            yield source
    stickers = body.get("sticker_ids")
    if isinstance(stickers, list) and len(stickers) <= 3:
        for value in stickers:
            if (sticker_id := _as_id(value)) is not None:
                sticker = ctx.backend.find_sticker(sticker_id)
                if sticker is not None:
                    yield sticker.guild_id


def _check_faults(backend: Backend, method: str, path: str, guild_ids: tuple[int | None, ...]) -> None:
    for fault in backend.faults:
        if (scope := fault.get("guild_id")) is not None and scope not in guild_ids:
            continue
        if fault["method"] not in (method, "*"):
            continue
        if not fnmatch.fnmatch(path, fault["path"]):
            continue
        if fault["times"] is not None:
            fault["times"] -= 1
            if fault["times"] <= 0:
                backend.faults.remove(fault)
        raise BackendError(fault["status"], fault["code"], fault["message"])


def parse_form(form: list[dict[str, Any]], files: list[Any]) -> tuple[Any | None, list[Any]]:
    """Extract the JSON payload from a multipart form built by discord.py.

    Most multipart calls (messages/webhooks with attachments) carry the body in a
    single ``payload_json`` part. A few — notably sticker creation — instead send
    each field as its own scalar part (``name``/``description``/``tags``) beside
    the file. Reconstruct those into a body dict so the route handler sees them
    (and can vet them through :meth:`RequestContext.fields`); ``payload_json``
    still wins when present.
    """
    payload = None
    scalar: dict[str, Any] = {}
    for part in form:
        name = part.get("name")
        if name == "payload_json":
            payload = _json.loads(part["value"])
        elif name is not None and "filename" not in part:
            scalar[name] = part["value"]
    if payload is None and scalar:
        payload = scalar
    return payload, list(files or [])
