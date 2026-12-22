import pytest

from simcord import HttpLogEntry
from simcord.backend import Backend
from simcord.backend.errors import BackendError
from simcord.http import router
from simcord.http import routes as _routes  # noqa: F401  — registers handlers


def test_unknown_route_raises_with_route_name_and_records_attempt():
    backend = Backend()
    params = {"nested": {"limit": 3}}
    with pytest.raises(router.RouteNotImplemented, match="GET /made/up/route"):
        router.dispatch(backend, "GET", "/made/up/route", params=params)
    entry = backend.http_requests[-1]
    assert isinstance(entry, HttpLogEntry)
    assert entry.params == params and entry.params is not params


def test_http_request_records_defaults_and_reason():
    backend = Backend()
    guild = backend.create_guild("g")
    path = f"/guilds/{guild.id}"
    router.dispatch(backend, "GET", path)
    entry = backend.http_requests[-1]
    assert (entry.method, entry.path, entry.params, entry.json, entry.reason) == (
        "GET",
        path,
        {},
        None,
        None,
    )

    payload = {"name": "g"}
    router.dispatch(backend, "GET", path, json=payload, reason="cleanup needed")
    entry = backend.http_requests[-1]
    assert entry.json == payload and entry.json is not payload
    assert entry.reason == "cleanup needed"


def test_http_request_preserves_top_level_json_arrays():
    backend = Backend()
    guild = backend.create_guild("g")
    payload = [{"name": "g"}, "raw", None]
    router.dispatch(backend, "GET", f"/guilds/{guild.id}", json=payload)
    entry = backend.http_requests[-1]
    assert entry.json == payload
    assert entry.json is not payload


def test_http_request_records_detached_nested_values_before_fault():
    backend = Backend()
    guild = backend.create_guild("g")
    path = f"/guilds/{guild.id}"
    params = {"filters": {"limit": 3}}
    payload = {"nested": {"items": [1, 2]}}
    backend.faults.append(
        {
            "method": "GET",
            "path": path,
            "status": 500,
            "code": 0,
            "message": "boom",
            "times": 1,
        }
    )
    with pytest.raises(BackendError):
        router.dispatch(backend, "GET", path, params=params, json=payload)

    entry = backend.http_requests[-1]
    params["filters"]["limit"] = 99
    payload["nested"]["items"].append(3)
    assert entry.params == {"filters": {"limit": 3}}
    assert entry.json == {"nested": {"items": [1, 2]}}
    assert entry.params["filters"] is not params["filters"]
    assert entry.json["nested"] is not payload["nested"]


def test_literal_segments_beat_parameters():
    backend = Backend()
    guild = backend.create_guild("g")
    channel = backend.create_channel(guild.id, "general")
    message = backend.create_message(channel.id, backend.bot_user.id, "hi")
    backend.set_pinned(channel.id, message.id, True)
    # ".../messages/pins" must not be captured by ".../messages/{message_id}".
    result = router.dispatch(backend, "GET", f"/channels/{channel.id}/messages/pins")
    assert [int(i["message"]["id"]) for i in result["items"]] == [message.id]


def test_snowflakes_are_monotonic_and_timestamped():
    backend = Backend()
    flakes = [backend.snowflake() for _ in range(100)]
    assert flakes == sorted(flakes) and len(set(flakes)) == 100
    import discord

    # Embedded timestamps decode to the fixed virtual epoch (2026+).
    assert discord.utils.snowflake_time(flakes[0]).year >= 2026


def test_query_map_forbids_reading_undeclared_or_pending_options():
    backend = Backend()
    guild = backend.create_guild("g")
    # GET /guilds/{guild_id} has with_counts in PENDING_INPUTS, so no active options.
    ctx = router.RequestContext(
        backend, {"guild_id": str(guild.id)}, method="GET", template="/guilds/{guild_id}"
    )
    q = router._query_fields(ctx, {})
    for bad in ("undeclared", "with_counts"):
        with pytest.raises(AssertionError, match="undeclared query option"):
            _ = bad in q
        with pytest.raises(AssertionError, match="undeclared query option"):
            q.get(bad)
        with pytest.raises(AssertionError, match="undeclared query option"):
            _ = q[bad]

    # GET /guilds/{guild_id}/prune has days in NO_EFFECT, so handlers cannot read it either.
    prune_ctx = router.RequestContext(
        backend, {"guild_id": str(guild.id)}, method="GET", template="/guilds/{guild_id}/prune"
    )
    prune_q = router._query_fields(prune_ctx, {"days": 7})
    with pytest.raises(AssertionError, match="undeclared query option"):
        prune_q.get("days")


def test_fields_rejects_undocumented_ignore_even_when_key_absent():
    from simcord.http._inputs import text

    backend = Backend()
    ctx = router.RequestContext(
        backend, {}, json={}, method="PATCH", path="/guilds/1", template="/guilds/{guild_id}"
    )
    with pytest.raises(AssertionError, match="Undocumented ignored input"):
        ctx.fields({"name": text}, ignore={"undocumented_field": text})


def test_fields_requires_callable_validator_for_every_declared_field():
    from simcord.http._inputs import text

    backend = Backend()
    ctx = router.RequestContext(
        backend, {}, json={}, method="PATCH", path="/guilds/1", template="/guilds/{guild_id}"
    )
    with pytest.raises(AssertionError, match="Required fields missing from schema"):
        ctx.fields({"name": text}, required=("missing",))
    with pytest.raises(AssertionError, match="validator is not callable"):
        ctx.fields({"name": None})  # type: ignore[dict-item]


def test_repeated_query_options_raise_discord_400():
    backend = Backend()
    guild = backend.create_guild("g")
    channel = backend.create_channel(guild.id, "general")
    for path, params in (
        (f"/channels/{channel.id}/messages?limit=1&limit=2", None),
        (f"/channels/{channel.id}/messages?limit=1", {"limit": 2}),
    ):
        with pytest.raises(BackendError) as caught:
            router.dispatch(backend, "GET", path, params=params)
        assert (caught.value.status, caught.value.code) == (400, 50035)


def test_id_wildcards_do_not_swallow_unimplemented_literal_routes():
    backend = Backend()
    guild = backend.create_guild("g")
    for suffix, params in (("roles/member-counts", {}), ("members/search", {"query": "al"})):
        path = f"/guilds/{guild.id}/{suffix}"
        with pytest.raises(router.RouteNotImplemented) as caught:
            router.dispatch(backend, "GET", path, params=params)
        assert (caught.value.method, caught.value.path) == ("GET", path)


def test_http_request_records_inline_query_params():
    backend = Backend()
    guild = backend.create_guild("g")
    channel = backend.create_channel(guild.id, "general")
    router.dispatch(backend, "GET", f"/channels/{channel.id}/messages?limit=1")
    entry = backend.http_requests[-1]
    assert entry.path == f"/channels/{channel.id}/messages"
    assert entry.params == {"limit": "1"}


def test_literal_route_beats_non_id_wildcard_regardless_of_registration_order(monkeypatch):
    monkeypatch.setattr(router, "_ROUTES", {})

    @router.route("GET", "/items/{key}")
    def wildcard(ctx):
        return ("wildcard", ctx.args["key"])

    @router.route("GET", "/items/special")
    def literal(ctx):
        return ("literal",)

    backend = Backend()
    assert router.dispatch(backend, "GET", "/items/special") == ("literal",)
    assert router.dispatch(backend, "GET", "/items/other") == ("wildcard", "other")


def test_dispatch_does_not_swallow_raw_handler_bugs(monkeypatch):
    monkeypatch.setattr(router, "_ROUTES", {})

    @router.route("GET", "/boom")
    def buggy(ctx):
        raise RuntimeError("internal bug")

    backend = Backend()
    with pytest.raises(RuntimeError, match="internal bug"):
        router.dispatch(backend, "GET", "/boom")
