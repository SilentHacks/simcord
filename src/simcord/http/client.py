"""Fake transports replacing discord.py's HTTP client and webhook adapter.

``HTTPClient.request`` is the chokepoint for nearly all REST calls;
interaction responses/followups travel through the async webhook adapter
instead. Both funnel into the same route table, and backend errors surface as
genuine ``discord.HTTPException`` subclasses with authentic Discord codes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn

import discord
from discord.http import HTTPClient, Route

from .. import _dpy_internals
from ..backend import Backend, serializers
from ..backend.errors import BackendError
from . import router
from . import routes as _routes  # noqa: F401  — importing registers every route handler

_API_PREFIX = "/api/v"
_REST_SERVER_RETRIES = {500, 502, 504, 524}


class _FakeResponse:
    """Just enough of an aiohttp response for HTTPException construction."""

    def __init__(self, status: int) -> None:
        self.status = status
        self.reason = {400: "Bad Request", 403: "Forbidden", 404: "Not Found"}.get(status, "Error")
        self.headers: dict[str, str] = {}


def _raise_for(error: BackendError) -> NoReturn:
    response = _FakeResponse(error.status)
    data = error.to_json()
    if error.status == 403:
        raise discord.Forbidden(response, data)  # type: ignore[arg-type]
    if error.status == 404:
        raise discord.NotFound(response, data)  # type: ignore[arg-type]
    if error.status >= 500:
        raise discord.DiscordServerError(response, data)  # type: ignore[arg-type]
    raise discord.HTTPException(response, data)  # type: ignore[arg-type]


def _path_of(url: str) -> str:
    # Strip the API prefix; the dispatcher validates any inline query string.
    path = url
    idx = path.find(_API_PREFIX)
    if idx != -1:
        path = path[idx + len(_API_PREFIX) :]
        path = path[path.find("/") :]
    return path


async def _request(
    backend: Backend,
    route: Route,
    retry_delay: Callable[[int], Awaitable[None]],
    *,
    webhook: bool = False,
    **kwargs: Any,
) -> Any:
    path = _path_of(route.url)
    # Both discord.py transports make five attempts and even back off after
    # the last retryable response before raising DiscordServerError.
    for delay in (1, 3, 5, 7, 9):
        try:
            backend._http_dispatch_depth += not webhook
            try:
                return router.dispatch(backend, route.method, path, **kwargs)
            finally:
                backend._http_dispatch_depth -= not webhook
        except (router.RouteNotImplemented, router.UnsupportedField):
            # A parity gap must never masquerade as an HTTP error.
            raise
        except BackendError as error:
            retryable = error.status >= 500 if webhook else error.status in _REST_SERVER_RETRIES
            if retryable:
                await retry_delay(delay)
                if delay != 9:
                    continue
            _raise_for(error)


class FakeHTTPClient(HTTPClient):
    """Drop-in ``HTTPClient`` whose requests hit the virtual backend."""

    def __init__(
        self,
        backend: Backend,
        loop: asyncio.AbstractEventLoop,
        retry_delay: Callable[[int], Awaitable[None]],
        *,
        message_content_access: bool = True,
        members_access: bool = True,
    ) -> None:
        super().__init__(loop)
        self.backend = backend
        self._retry_delay = retry_delay
        self.message_content_access = message_content_access
        self.members_access = members_access
        _dpy_internals.initialize_http_session(self)

    async def static_login(self, token: str) -> Any:
        self.token = token
        return dict(serializers.user_payload(self.backend.bot_user))

    async def close(self) -> None:
        pass

    async def ws_connect(self, url: str, *, compress: int = 0) -> Any:
        raise RuntimeError("simcord never opens a real gateway connection")

    async def get_from_cdn(self, url: str) -> bytes:
        blob = self.backend.cdn.get(url)
        if blob is None:
            _raise_for(BackendError(404, 0, "asset not found"))
        return blob

    async def request(
        self,
        route: Route,
        *,
        files: Any | None = None,
        form: Any | None = None,
        **kwargs: Any,
    ) -> Any:
        json = kwargs.get("json")
        file_list = list(files or [])
        if form is not None:
            payload, file_list = router.parse_form(list(form), file_list)
            if payload is not None:
                json = payload
        return await _request(
            self.backend,
            route,
            self._retry_delay,
            json=json,
            params=kwargs.get("params"),
            files=file_list,
            reason=kwargs.get("reason"),
            message_content_access=self.message_content_access,
            members_access=self.members_access,
        )


class FakeWebhookAdapter:
    """Replacement for ``discord.webhook.async_.AsyncWebhookAdapter``.

    The real adapter's named helpers (``create_interaction_response``,
    ``execute_webhook``, ...) are thin wrappers around its generic
    ``request``; delegating them against this fake's ``request`` keeps all of
    that real code running.
    """

    def __init__(
        self,
        backend: Backend,
        retry_delay: Callable[[int], Awaitable[None]],
        *,
        message_content_access: bool = True,
        members_access: bool = True,
    ) -> None:
        self.backend = backend
        self._retry_delay = retry_delay
        self.message_content_access = message_content_access
        self.members_access = members_access

    def __getattr__(self, name: str) -> Any:
        return _dpy_internals.bind_webhook_helper(self, name)

    async def request(
        self,
        route: Route,
        session: Any,
        *,
        payload: dict[str, Any] | None = None,
        multipart: list[dict[str, Any]] | None = None,
        files: Any | None = None,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        json: Any = payload
        file_list = list(files or [])
        if multipart:
            parsed, file_list = router.parse_form(multipart, file_list)
            if parsed is not None:
                json = parsed
        return await _request(
            self.backend,
            route,
            self._retry_delay,
            webhook=True,
            json=json,
            params=params,
            files=file_list,
            reason=kwargs.get("reason"),
            message_content_access=self.message_content_access,
            members_access=self.members_access,
        )
