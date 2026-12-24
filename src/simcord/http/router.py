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
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import parse_qsl

from ..backend import Backend, errors
from ..backend.errors import BackendError, UnavailableGuildRequest
from ..backend.models import Channel, Message
from ..enums import CallbackType
from ..types import HttpLogEntry
from ._inputs import NO_EFFECT, QUERY, QUERY_REFUSED, Validator, snowflake

#: Creating and deleting a guild, which Discord took away from bots.
_RETIRED = re.compile(r"POST /guilds|DELETE /guilds/\d+")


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
        retired = _RETIRED.fullmatch(f"{method} {path}")
        if retired:
            message = f"Discord no longer lets bots use '{method} {path}'."
            note = "Set up servers with env.create_guild(). A bot can still leave one with Guild.leave()."
        else:
            message = f"simcord does not implement '{method} {path}' yet."
            note = (
                "See the parity matrix in the docs; please open an issue if your bot needs this route: "
                "https://github.com/SilentHacks/simcord/issues"
            )
        super().__init__(501, 0, message)
        self.method = method
        self.path = path
        self.add_note(note)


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
    query: Mapping[str, Any] = field(default_factory=dict)
    files: list[Any] = field(default_factory=list)
    #: The ``X-Audit-Log-Reason`` discord.py attached to this call, if any.
    reason: str | None = None
    method: str = ""
    path: str = ""
    #: Portal/API authorization, independent of the Gateway identify mask.
    message_content_access: bool = True
    members_access: bool = True
    template: str = ""

    def int_arg(self, name: str) -> int:
        return int(self.args[name])

    def audit(self, guild_id: int | None, action: int, **entry: Any) -> None:
        """Log this request, with its reason, once the change and its events are done."""
        if guild_id is not None:
            self.backend.record_audit_log(guild_id, action, reason=self.reason, **entry)

    def fields(
        self,
        schema: Mapping[str, Validator] | None = None,
        *,
        ignore: Mapping[str, Validator] | None = None,
        reject: Mapping[str, str] | None = None,
        body: Any = None,
        required: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Pull the recognised ``schema`` keys out of the JSON body, failing
        loudly on any other key and validating every accepted value.

        Replaces the ``{k: body[k] for k in editable if k in body}`` idiom that
        silently dropped unrecognised edit fields. Every accepted field in
        ``schema`` and ``ignore`` is paired with its validator, mirroring the
        ``QUERY`` table so a missing validator cannot go unnoticed. ``ignore``
        names keys we deliberately accept-and-discard (e.g. a field Discord lets
        you send but that has no meaning for an offline test). ``reject`` maps a
        real discord.py field simcord deliberately will *not* model onto the
        reason why; sending one raises :class:`UnsupportedField` carrying that
        reason, so the refusal reads as a considered gap rather than an
        unfinished route. Anything neither handled, ignored nor rejected also
        raises — a parity gap must be loud.

        ``body`` defaults to the request's JSON body but may be an explicit dict for
        handlers whose payload is nested (e.g. an interaction callback's ``data`` or
        a forum post's starter ``message``), so those structured payloads get the
        same honesty guarantee as a top-level body instead of being read key-by-key.
        """
        if body is None:
            body = {} if self.json is None else self.json
        if not isinstance(body, Mapping):
            raise errors.invalid_form_body("Expected a JSON object")
        schema = schema or {}
        ignore = ignore or {}
        key = (self.method, self.template, "body")
        for name in ignore:
            if name not in NO_EFFECT.get(key, {}):
                raise AssertionError(f"Undocumented ignored input: {key}: {name}")
        return self._fields(body, schema, ignore, reject, required)

    def _fields(
        self,
        body: Mapping[str, Any],
        schema: Mapping[str, Validator],
        ignore: Mapping[str, Validator] | None = None,
        reject: Mapping[str, str] | None = None,
        required: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        ignore = ignore or {}
        reject = reject or {}
        missing_validators = [key for key in required if key not in schema]
        if missing_validators:
            raise AssertionError(f"Required fields missing from schema: {missing_validators}")
        for name, validator in (*schema.items(), *ignore.items()):
            if not callable(validator):
                raise AssertionError(f"Field {name!r} validator is not callable")
        refused = sorted(key for key in reject if key in body)
        if refused:
            raise UnsupportedField(
                self.method, self.path, refused, note=" ".join(reject[key] for key in refused)
            )
        allowed = set(schema) | set(ignore)
        unsupported = sorted(key for key in body if key not in allowed)
        if unsupported:
            raise UnsupportedField(self.method, self.path, unsupported)
        missing = [key for key in required if key not in body]
        if missing:
            raise errors.invalid_form_body(f"Required fields: {', '.join(missing)}")
        for key, validator in ignore.items():
            if key in body:
                validator(body[key], key)
        return {key: validator(body[key], key) for key, validator in schema.items() if key in body}

    def list_fields(
        self,
        schema: Mapping[str, Validator] | None = None,
        *,
        ignore: Mapping[str, Validator] | None = None,
        required: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Validate every item of a JSON array before the handler changes state."""
        if not isinstance(self.json, list) or not all(isinstance(item, Mapping) for item in self.json):
            raise errors.invalid_form_body("Expected an array of JSON objects")
        return [self.fields(schema, ignore=ignore, body=item, required=required) for item in self.json]

    def require_channel_permissions(
        self,
        channel_id: int,
        *names: str,
        denied_code: int = 50013,
        any_of: bool = False,
        require_view: bool = True,
    ) -> Channel:
        """Check the bot has ``names`` (or any one if ``any_of``) in a channel; return the channel.

        Consolidates the get-channel-then-permission-check preamble most route
        handlers share, so a missing check is a missing call rather than buried
        in a handler body.
        """
        channel = self.backend.get_channel(channel_id)
        self.backend.require_permissions(
            channel.guild_id,
            self.backend.bot_user.id,
            channel.id,
            *names,
            denied_code=denied_code,
            any_of=any_of,
            require_view=require_view,
        )
        return channel

    def require_guild_permissions(
        self, guild_id: int, *names: str, denied_code: int = 50013, any_of: bool = False
    ) -> None:
        """Check the bot has guild-level ``names`` (or any one if ``any_of``)."""
        self.backend.require_permissions(
            guild_id, self.backend.bot_user.id, None, *names, denied_code=denied_code, any_of=any_of
        )

    def require_own_application(self) -> None:
        """Fail loudly when an application-scoped route targets another application's ID."""
        if self.int_arg("application_id") != self.backend.application_id:
            raise RouteNotImplemented(self.method, self.path)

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


class _QueryMap(Mapping[str, Any]):
    """Read-only view of validated query options for a matched route.

    Reading an option that is undeclared, pending, or marked no-effect raises
    :class:`AssertionError`, so a handler cannot quietly depend on an option
    the route's query inventory does not expose to it.
    """

    def __init__(self, values: dict[str, Any], allowed: frozenset[str], route_label: str) -> None:
        self._values = values
        self._allowed = allowed
        self._route = route_label

    def _check(self, key: object) -> None:
        if not isinstance(key, str) or key not in self._allowed:
            raise AssertionError(f"Handler read undeclared query option {key!r} on '{self._route}'")

    def __getitem__(self, key: str) -> Any:
        self._check(key)
        return self._values[key]

    def __contains__(self, key: object) -> bool:
        self._check(key)
        return key in self._values

    def get(self, key: str, default: Any = None) -> Any:
        self._check(key)
        return self._values.get(key, default)

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


Handler = Callable[[RequestContext], Any]
_ROUTES: dict[str, list[tuple[list[str], Handler, str]]] = {}


def _match(template: list[str], segments: list[str]) -> dict[str, str] | None:
    if len(template) != len(segments):
        return None
    args = {}
    for tpl, seg in zip(template, segments, strict=True):
        if tpl.startswith("{"):
            name = tpl[1:-1]
            if name.endswith("_id") and not (seg.isascii() and seg.isdecimal()):
                return None
            args[name] = seg
        elif tpl != seg:
            return None
    return args


def _specificity(template: list[str]) -> tuple[bool, ...]:
    return tuple(not segment.startswith("{") for segment in template)


def route(method: str, template: str) -> Callable[[Handler], Handler]:
    def decorator(func: Handler) -> Handler:
        routes = _ROUTES.setdefault(method, [])
        routes.append((template.strip("/").split("/"), func, template))
        routes.sort(key=lambda entry: _specificity(entry[0]), reverse=True)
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
    members_access: bool = True,
) -> Any:
    path, _, query_string = path.partition("?")
    logged_params = copy.deepcopy(params or {})
    if query_string:
        logged_params = {**dict(parse_qsl(query_string, keep_blank_values=True)), **logged_params}
    entry_index = len(backend.http_requests)
    backend.http_requests.append(HttpLogEntry(method, path, logged_params, copy.deepcopy(json), reason))
    backend.transcript.append(
        ("HTTP", f"{method} {path}", copy.deepcopy(json) if isinstance(json, dict) else None)
    )
    segments = path.strip("/").split("/")
    best = None
    for template, handler, route_path in _ROUTES.get(method, ()):
        if (args := _match(template, segments)) is not None:
            best = (template, handler, route_path, args)
            break
    if best is None:
        # Preserve path-only fault injection, even on an unsupported route.
        _check_faults(backend, method, path, ())
        raise RouteNotImplemented(method, path)
    template, handler, route_path, args = best
    ctx = RequestContext(
        backend,
        args,
        json=json,
        files=files or [],
        reason=reason,
        method=method,
        path=path,
        message_content_access=message_content_access,
        members_access=members_access,
        template=route_path,
    )
    guild_ids = _request_guild_ids(ctx, template)
    if method == "POST":
        guild_ids += tuple(_message_source_guild_ids(ctx, template))
    _check_faults(backend, method, path, guild_ids)
    for guild_id in guild_ids:
        if (
            guild_id is not None
            and (guild := backend.guilds.get(guild_id)) is not None
            and guild.unavailable
            and not guild.allow_outage_requests
        ):
            raise UnavailableGuildRequest(guild_id, f"{method} {path}", http=True)
    for name, value in args.items():
        if name.endswith("_id"):
            snowflake(value, name)
    supplied: Mapping[str, Any] = params or {}
    if query_string:
        inline = _parse_query(query_string)
        if inline.keys() & supplied.keys():
            raise errors.invalid_form_body("Repeated query option")
        supplied = {**inline, **supplied}
    ctx.query = _query_fields(ctx, supplied)
    try:
        return handler(ctx)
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


def _parse_query(query_string: str) -> dict[str, str]:
    query: dict[str, str] = {}
    for name, value in parse_qsl(query_string, keep_blank_values=True):
        if name in query:
            raise errors.invalid_form_body(f"Repeated query option: {name}")
        query[name] = value
    return query


def _query_fields(ctx: RequestContext, supplied: Mapping[str, Any]) -> _QueryMap:
    route_key = (ctx.method, ctx.template)
    key = (*route_key, "query")
    schema = QUERY.get(route_key, {})
    options = ctx._fields(supplied, schema, reject=QUERY_REFUSED.get(route_key)) if supplied else {}
    if route_key in {
        ("GET", "/channels/{channel_id}/messages"),
        ("GET", "/applications/{application_id}/entitlements"),
        ("GET", "/skus/{sku_id}/subscriptions"),
    }:
        cursors = {"before", "after", "around"}.intersection(options)
        if len(cursors) > 1:
            raise errors.invalid_form_body(f"Conflicting cursors: {', '.join(sorted(cursors))}")
    hidden = frozenset(NO_EFFECT.get(key, {}))
    for name in hidden:
        options.pop(name, None)
    active = frozenset(schema) - hidden
    return _QueryMap(options, active, f"{ctx.method} {ctx.template}")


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
