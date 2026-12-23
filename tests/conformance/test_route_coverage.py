"""Surface conformance: simcord's route table measured against discord.py.

``parity.unimplemented_routes()`` reads the ``Route(...)`` literals out of
``discord.http.HTTPClient`` and subtracts what simcord serves, so the parity
matrix's gap list is derived, not hand-written. These tests guard that
derivation: that extraction still works against the installed discord.py, and
that the implemented/gap split is correct on known anchors. The matrix-sync
check in ``tests/unit/test_parity.py`` turns a discord.py change into a failing
build until the gap list is regenerated — the drift guard.
"""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from importlib.metadata import version

import pytest
from _world import build_world, resolve, state
from discord.http import HTTPClient
from discord.webhook.async_ import AsyncWebhookAdapter

from simcord import parity
from simcord.http import router
from simcord.http._inputs import NO_EFFECT, PENDING_INPUTS, QUERY, QUERY_REFUSED, timestamp
from simcord.http.router import BackendError, RouteNotImplemented, UnsupportedField, dispatch


def test_route_extraction_is_healthy():
    # If discord.py changes how it writes routes, extraction would silently
    # under-report gaps. Assert we still introspect the bulk of the REST surface.
    assert len(parity.discordpy_rest_routes()) >= 150


def test_implemented_methods_are_not_reported_as_gaps():
    """Normalisation must match simcord routes to discord.py despite differing
    path-parameter names (e.g. ``{event_id}`` vs ``{guild_scheduled_event_id}``)."""
    gap_methods = {name for name, _, _ in parity.unimplemented_routes()}
    for method in (
        "send_message",
        "edit_message",
        "get_member",
        "ban",
        "add_reaction",
        "create_channel",
        "edit_channel",
        "edit_role",
        "get_guild",
        "create_invite",
        "delete_scheduled_event",
        "edit_channel_permissions",
        # Tier-1 routes implemented for 1.0.
        "get_role",
        "edit_my_member",
        "move_role_position",
        "bulk_channel_update",
        "leave_guild",
        "get_guilds",
        "edit_profile",
    ):
        assert method not in gap_methods, f"{method} is implemented but reported as a gap"


def test_unimplemented_methods_are_reported_as_gaps():
    """Feature areas simcord has no routes for must show up as gaps."""
    gap_methods = {name for name, _, _ in parity.unimplemented_routes()}
    for method in (
        "create_soundboard_sound",
        "create_integration",
        "get_guild_onboarding",
        "edit_widget",
        # GET vanity-url is implemented; editing it (change_vanity_code) is not.
        "change_vanity_code",
    ):
        assert method in gap_methods, f"{method} is unimplemented but not reported as a gap"


def test_out_of_scope_methods_are_separated_from_gaps():
    """Deliberate non-goals are reported as out-of-scope, not as backlog gaps,
    and stay valid discord.py methods (so the set can't silently rot)."""
    derivable = parity.discordpy_rest_routes()
    gap_methods = {name for name, _, _ in parity.unimplemented_routes()}
    oos_methods = {name for name, _, _ in parity.out_of_scope_routes()}

    assert parity.OUT_OF_SCOPE <= set(derivable), "an OUT_OF_SCOPE method is unknown to discord.py"
    assert oos_methods == set(parity.OUT_OF_SCOPE)
    assert not (oos_methods & gap_methods), "out-of-scope methods must not double-count as gaps"


@pytest.mark.parametrize("_,method,template", parity.unimplemented_routes() + parity.out_of_scope_routes())
def test_gaps_reach_real_dispatcher(_, method, template):
    world = build_world()
    ids = {
        "applications": world.app_id,
        "guilds": world.gid,
        "channels": world.text,
        "commands": world.command,
        "roles": world.role,
        "members": world.member_uid,
    }
    parts = template.split("/")
    path = "/".join(
        str(ids.get(parts[i - 1], "123")) if part == "{}" else part for i, part in enumerate(parts)
    )
    with pytest.raises(RouteNotImplemented) as caught:
        dispatch(world.backend, method, path)
    assert (caught.value.method, caught.value.path) == (method, path)


@pytest.mark.parametrize("method,template", parity.implemented_routes())
def test_unknown_query_refused_on_every_route(method, template):
    world = build_world()
    path = resolve(template, world)
    assert path is not None, template
    before = state(world.backend)
    with pytest.raises(UnsupportedField) as caught:
        dispatch(world.backend, method, path, params={"unknown_option": 1})
    assert (caught.value.method, caught.value.path, caught.value.fields) == (method, path, ["unknown_option"])
    assert state(world.backend) == before


@pytest.mark.parametrize(
    "method,template", [(m, p) for m, p in parity.implemented_routes() if re.search(r"\{\w+_id\}", p)]
)
def test_id_wildcard_does_not_swallow_unsupported_literal(method, template):
    world = build_world()
    path = resolve(re.sub(r"\{\w+_id\}", "unsupported-literal", template, count=1), world)
    assert path is not None
    before = state(world.backend)
    with pytest.raises(RouteNotImplemented) as caught:
        dispatch(world.backend, method, path)
    assert (caught.value.method, caught.value.path) == (method, path)
    assert state(world.backend) == before


@pytest.mark.parametrize(
    "method,template", [(m, p) for m, p in parity.implemented_routes() if re.search(r"\{\w+_id\}", p)]
)
def test_overflowing_path_id_raises_discord_400(method, template):
    world = build_world()
    path = resolve(re.sub(r"\{\w+_id\}", str(1 << 64), template, count=1), world)
    assert path is not None
    before = state(world.backend)
    with pytest.raises(BackendError) as caught:
        dispatch(world.backend, method, path)
    assert (caught.value.status, caught.value.code) == (400, 50035)
    assert state(world.backend) == before


def _sdk_query_keys(source):
    """Read the dictionaries passed via params=, including keys set conditionally."""
    nodes = list(ast.walk(ast.parse(textwrap.dedent(source))))
    values = [node.value for node in nodes if isinstance(node, ast.keyword) and node.arg == "params"]
    names = {node.id for node in values if isinstance(node, ast.Name)}
    keys = set()
    for node in nodes:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id in names and node.value is not None:
                values.append(node.value)
            if (
                isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Name)
                and target.value.id in names
                and isinstance(target.slice, ast.Constant)
            ):
                keys.add(target.slice.value)
    for value in values:
        for node in ast.walk(value):
            if isinstance(node, ast.Dict):
                keys.update(key.value for key in node.keys if isinstance(key, ast.Constant))
    return keys


def test_sdk_query_options_are_in_inventory():
    implemented = {(m, parity._normalize(p)): (m, p) for m, p in parity.implemented_routes()}
    classified = 0
    for cls in (HTTPClient, AsyncWebhookAdapter):
        for name, func in inspect.getmembers(cls, inspect.isfunction):
            source = inspect.getsource(func)
            for method, template in parity._ROUTE_LITERAL.findall(source):
                route = implemented.get((method, parity._normalize(template)))
                if route is not None and (keys := _sdk_query_keys(source)):
                    assert keys <= QUERY.get(route, {}).keys() | QUERY_REFUSED.get(route, {}).keys(), name
                    classified += 1
    assert classified >= 22  # 2.7.1 has at least this many option-bearing SDK methods


def test_rest_input_inventory_partitions_options():
    implemented = set(parity.implemented_routes())
    assert QUERY.keys() | QUERY_REFUSED.keys() <= implemented
    for route in QUERY.keys() & QUERY_REFUSED.keys():
        assert QUERY[route].keys().isdisjoint(QUERY_REFUSED[route])
    for key in NO_EFFECT.keys() & PENDING_INPUTS.keys():
        assert NO_EFFECT[key].keys().isdisjoint(PENDING_INPUTS[key])
    for inventory in (NO_EFFECT, PENDING_INPUTS):
        for (method, path, location), options in inventory.items():
            assert (method, path) in implemented
            if location == "query":
                assert options.keys() <= QUERY[method, path].keys()
    if int(version("simcord").split(".", 1)[0]) >= 5:
        assert not PENDING_INPUTS, "Resolve all pending REST inputs before releasing SimCord 5"


@pytest.mark.parametrize("method,template", QUERY)
def test_malformed_query_values_are_rejected_before_dispatch(method, template):
    world = build_world()
    path = resolve(template, world)
    assert path is not None
    before = state(world.backend)
    for name in QUERY[method, template]:
        with pytest.raises(BackendError) as caught:
            dispatch(world.backend, method, path, params={name: {}})
        assert (caught.value.status, caught.value.code) == (400, 50035), name
        assert state(world.backend) == before


@pytest.mark.parametrize("method,template", QUERY_REFUSED)
def test_documented_query_refusals_have_reasons(method, template):
    world = build_world()
    path = resolve(template, world)
    assert path is not None
    for name, reason in QUERY_REFUSED[method, template].items():
        with pytest.raises(UnsupportedField) as caught:
            dispatch(world.backend, method, path, params={name: 1})
        assert caught.value.fields == [name]
        assert reason in caught.value.__notes__


@pytest.mark.parametrize("method,template", QUERY)
def test_query_options_are_used_or_listed_without_effect(monkeypatch, method, template):
    key = (method, template, "query")
    consumed = set()
    original = router._query_fields

    class Observed(router._QueryMap):
        def get(self, name, default=None):
            consumed.add(name)
            return super().get(name, default)

        def __contains__(self, name):
            consumed.add(name)
            return super().__contains__(name)

        def __getitem__(self, name):
            consumed.add(name)
            return super().__getitem__(name)

    def observe(ctx, supplied):
        result = original(ctx, supplied)
        return Observed(result._values, result._allowed, result._route)

    monkeypatch.setattr(router, "_query_fields", observe)
    ignored = NO_EFFECT.get(key, {}).keys() | PENDING_INPUTS.get(key, {}).keys()
    for name in QUERY[method, template].keys() - ignored:
        world = build_world()
        backend = world.backend
        path = resolve(template, world)
        json = None
        if template.endswith("/audit-logs"):
            backend.record_audit_log(world.gid, 30, target_id=world.role)
        elif "/reactions/" in template:
            backend.add_reaction(world.text, world.msg, "👍", world.member_uid)
        elif template.endswith("/thread-members/{user_id}"):
            backend.add_thread_member(world.thread, world.member_uid)
        elif template.endswith("/callback"):
            json = {"type": 4, "data": {"content": "Response"}}
        elif template.startswith("/webhooks/"):
            path = f"/webhooks/{world.webhook}/{world.webhook_token}"
            if method == "PATCH":
                path += f"/messages/{world.wh_msg}"
            json = {"content": "Webhook message"}
        sample = "2026-01-01T00:00:00+00:00" if QUERY[method, template][name] is timestamp else "1"
        if name == "thread_id":
            sample = str(world.thread)
            sent = backend.create_message(world.thread, world.webhook, "news", webhook_id=world.webhook)
            path = f"/webhooks/{world.webhook}/{world.webhook_token}"
            path += "" if method == "POST" else f"/messages/{sent.id}"
        consumed.clear()
        assert path is not None
        params = {name: sample}
        if "/subscriptions" in template:
            params["user_id"] = str(world.member_uid)
        dispatch(backend, method, path, json=json, params=params)
        assert name in consumed, f"{method} {template} did not read {name}"
