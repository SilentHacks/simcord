"""Property-based fuzzing of the honesty layer.

Generalises ``test_field_honesty.py`` from a dozen hand-picked routes to a
property-based sweep over *every* route whose body flows through
``RequestContext.fields``/``list_fields``. The honesty layer and its synchronous
entry point (``router.dispatch(backend, ...)``) need no bot and no event loop, so
the whole sweep runs as a plain Hypothesis test against a populated backend world.

What it proves, for every honesty-vetted route:

* **Loudness** — a body key the handler does not declare is never silently
  dropped; it raises ``UnsupportedField`` naming that key. A handler that read its
  body directly (bypassing the layer) would drop the key and fail this test.
* **No false rejection** — a key the handler *does* declare never raises
  ``UnsupportedField``.
* **Reject reasons** — a deliberately-refused field surfaces its documented reason.

What it does *not* prove: that a declared key is actually written to state (the
``*_fields_apply`` cases in ``test_field_honesty.py`` cover that), and it only
covers routes that *use* the honesty layer. The handful that legitimately do not —
no-body routes, nested command-array validation, and the polymorphic
interaction-callback envelope — are enumerated in
``EXEMPT`` with a reason and guarded by :func:`test_every_write_route_is_classified`,
which — like the parity drift guard — fails loudly if a new write route is neither
vetted nor explicitly exempt.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from _world import build_world, resolve, state
from hypothesis import assume, given, settings
from hypothesis import strategies as st

if TYPE_CHECKING:
    from _pytest.python import Metafunc

from simcord.backend.errors import BackendError
from simcord.http._inputs import NO_EFFECT, PENDING_INPUTS
from simcord.http.router import RequestContext, UnsupportedField, dispatch
from simcord.parity import implemented_routes

_WRITE_METHODS = ("POST", "PATCH", "PUT")


class _Probe(BaseException):
    """Aborts a handler the instant it calls the honesty layer.

    A ``BaseException`` (not ``Exception``/``BackendError``) so no handler's
    ``except`` can swallow it, and so the handler never mutates state past the
    ``ctx.fields`` call — letting us record every route's field contract against
    one shared world without the routes trampling each other.
    """


@dataclass(frozen=True)
class Contract:
    method: str
    template: str
    kind: str  # "object" (fields) or "array" (list_fields)
    handled: frozenset[str]
    ignore: frozenset[str]
    required: frozenset[str]
    reject: tuple[tuple[str, str], ...]


@contextlib.contextmanager
def _honesty_probe(captured: dict[str, object]) -> Iterator[None]:
    """Replace the honesty layer with a probe that records a route's declared
    contract into ``captured`` and aborts (via :class:`_Probe`) before the handler
    mutates state, restoring the real methods on exit.

    Monkeypatching a production class is confined to this context manager and only
    runs during collection (see :func:`pytest_generate_tests`), never at import.
    """
    orig_fields, orig_list = RequestContext.fields, RequestContext.list_fields

    def probe_fields(self, *handled, ignore=(), reject=None, body=None, required=(), validate=None):
        captured["c"] = (
            "object",
            frozenset(handled) | frozenset(required),
            frozenset(ignore),
            tuple((reject or {}).items()),
            frozenset(required),
        )
        raise _Probe

    def probe_list(self, *handled, ignore=(), required=(), validate=None):
        captured["c"] = (
            "array",
            frozenset(handled) | frozenset(required),
            frozenset(ignore),
            (),
            frozenset(required),
        )
        raise _Probe

    RequestContext.fields = probe_fields  # type: ignore[method-assign]
    RequestContext.list_fields = probe_list  # type: ignore[method-assign]
    try:
        yield
    finally:
        RequestContext.fields = orig_fields  # type: ignore[method-assign]
        RequestContext.list_fields = orig_list  # type: ignore[method-assign]


@dataclass(frozen=True)
class Discovery:
    """The outcome of probing every write route once."""

    contracts: dict[tuple[str, str], Contract]
    #: Why each *non*-vetted route never reached the honesty layer (unresolved
    #: path, or the exception it raised first), so the completeness guard can
    #: explain an unclassified route instead of just naming it.
    reasons: dict[tuple[str, str], str]


def _discover() -> Discovery:
    """Probe every write route to learn which use the honesty layer, and how.

    Dispatches each route (in a fresh world, so a non-vetting route that runs to
    completion cannot mutate the next route's resources) with an empty body under
    :func:`_honesty_probe`. Routes that reach the layer are recorded; for the rest
    we record *why* they did not (so the completeness guard can explain itself).
    """
    contracts: dict[tuple[str, str], Contract] = {}
    reasons: dict[tuple[str, str], str] = {}
    captured: dict[str, object] = {}
    with _honesty_probe(captured):
        for method, template in _write_routes():
            world = build_world()
            path = resolve(template, world)
            if path is None:
                reasons[method, template] = "path did not resolve (no mapping in _world._param)"
                continue
            captured.pop("c", None)
            try:
                dispatch(world.backend, method, path, json={})
            except _Probe:
                kind, handled, ignore, reject, required = captured["c"]  # type: ignore[misc]
                contracts[method, template] = Contract(
                    method, template, kind, handled, ignore, required=required, reject=reject
                )
            except BackendError as exc:
                # Some routes can fail before the layer (e.g. a no-body route).
                # Python exceptions are not part of the transport contract.
                reasons[method, template] = f"reached no honesty layer ({type(exc).__name__}: {exc})"
            else:
                reasons[method, template] = "ran to completion without calling the honesty layer"
    return Discovery(contracts, reasons)


def _write_routes() -> list[tuple[str, str]]:
    return [(m, p) for m, p in implemented_routes() if m in _WRITE_METHODS]


_DISCOVERY: Discovery | None = None


def _discovery() -> Discovery:
    """The discovered route contracts, computed once at collection time.

    Lazy (not a module-level ``= _discover()``) so a probing failure surfaces as an
    error collecting *this* module rather than an opaque import error elsewhere, and
    the production-class monkeypatch in :func:`_honesty_probe` never runs at import.
    """
    global _DISCOVERY
    if _DISCOVERY is None:
        _DISCOVERY = _discover()
    return _DISCOVERY


def _contracts() -> dict[tuple[str, str], Contract]:
    return _discovery().contracts


def pytest_generate_tests(metafunc: Metafunc) -> None:
    """Parametrize each per-route test over the discovered contracts.

    Replaces module-level ``@parametrize(VETTED)`` so the contract discovery that
    feeds it runs at collection time through the normal pytest machinery.
    """
    if "route" not in metafunc.fixturenames:
        return
    contracts = _contracts()
    routes = sorted(contracts)
    if metafunc.function.__name__ == "test_reject_reason_surfaces":
        routes = [r for r in routes if contracts[r].reject]
    elif metafunc.function.__name__ == "test_required_fields_leave_state_unchanged":
        routes = [r for r in routes if contracts[r].required]
    metafunc.parametrize("route", routes, ids=_ids)


# Write routes that legitimately do NOT route a flat body through the honesty
# layer, each with the honest reason. Three kinds: routes with no JSON body to
# vet, routes that round-trip a structured payload verbatim (so no key is ever
# dropped), and one polymorphic envelope whose modelled sub-payload *is* vetted
# elsewhere. This is the honest inventory of the layer's own boundaries.
#
# Adding a route here is a deliberate, human-reviewed decision: the completeness
# guard below proves every write route is *classified*, but it cannot tell a
# legitimate exemption from a handler that simply skipped ctx.fields. A new entry
# must come with a reason that survives that scrutiny — prefer routing the body
# through ctx.fields (see bot_message / bulk-delete, which used to live here).
EXEMPT: dict[tuple[str, str], str] = {
    # No JSON body to vet.
    ("POST", "/channels/{channel_id}/messages/{message_id}/crosspost"): "no request body",
    ("POST", "/channels/{channel_id}/polls/{message_id}/expire"): "no request body",
    ("POST", "/channels/{channel_id}/typing"): "no request body",
    ("PUT", "/channels/{channel_id}/messages/pins/{message_id}"): "no request body",
    ("PUT", "/channels/{channel_id}/thread-members/@me"): "no request body",
    ("PUT", "/channels/{channel_id}/thread-members/{user_id}"): "no request body",
    ("PUT", "/channels/{channel_id}/messages/{message_id}/reactions/{emoji}/@me"): "no request body",
    ("PUT", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}"): "no request body",
    ("PUT", "/guilds/{guild_id}/bans/{user_id}"): (
        "delete_message_seconds is sent as a query param, not a JSON body — nothing to vet"
    ),
    # Nested command arrays vet every object, but do not have one flat-body contract.
    (
        "PUT",
        "/applications/{application_id}/commands",
    ): "nested command array; each object is vetted before atomic registration",
    ("PUT", "/applications/{application_id}/guilds/{guild_id}/commands"): (
        "nested command array; each object is vetted before atomic registration"
    ),
}

_GARBAGE_KEYS = st.text(max_size=8).map(lambda s: "zzfuzz_" + s)
_VALUES = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=12))
# Declared keys whose other values are deliberately rejected as UnsupportedField.
_VALUE_GATED = {"nsfw": st.just(False)}


def _ids(route: tuple[str, str]) -> str:
    return f"{route[0]} {route[1]}"


def _dispatch(method: str, template: str, body: object) -> None:
    world = build_world()
    path = resolve(template, world)
    assert path is not None  # VETTED routes always resolve
    dispatch(world.backend, method, path, json=body)


def _wrap(kind: str, key: str, value: object) -> object:
    return [{key: value}] if kind == "array" else {key: value}


@settings(max_examples=25, deadline=None)
@given(key=_GARBAGE_KEYS, value=_VALUES)
def test_unknown_field_rejected(route: tuple[str, str], key: str, value: object) -> None:
    """A body key no handler declares raises UnsupportedField, naming the key."""
    contract = _contracts()[route]
    assume(key not in contract.handled and key not in contract.ignore)
    assume(key not in {k for k, _ in contract.reject})
    with pytest.raises(UnsupportedField) as exc:
        _dispatch(contract.method, contract.template, _wrap(contract.kind, key, value))
    assert key in exc.value.fields


@settings(max_examples=15, deadline=None)
@given(data=st.data())
def test_declared_field_not_rejected(route: tuple[str, str], data: st.DataObject) -> None:
    """A key the handler declares is never rejected by the honesty layer."""
    contract = _contracts()[route]
    if not contract.handled:
        pytest.skip("route declares no handled fields")
    key = data.draw(st.sampled_from(sorted(contract.handled)))
    value = data.draw(_VALUE_GATED.get(key, _VALUES))
    try:
        _dispatch(contract.method, contract.template, _wrap(contract.kind, key, value))
    except UnsupportedField as exc:  # must precede BackendError — it is a subclass
        pytest.fail(f"declared field {key!r} wrongly rejected on {_ids(route)}: {exc}")
    except BackendError:
        pass  # a bad *value* (e.g. unparseable id) is fine; only the key matters here


def test_required_fields_leave_state_unchanged(route):
    method, template = route
    world = build_world()
    before = state(world.backend)
    with pytest.raises(BackendError) as caught:
        dispatch(
            world.backend,
            method,
            resolve(template, world),
            json=[{}] if _contracts()[route].kind == "array" else {},
        )
    assert (caught.value.status, caught.value.code) == (400, 50035)
    assert state(world.backend) == before


def test_discarded_inputs_are_in_public_inventory(monkeypatch):
    ignored = {(c.method, c.template, "body", name) for c in _contracts().values() for name in c.ignore}
    original = RequestContext.fields

    def observe(ctx, *handled, ignore=(), **kwargs):
        ignored.update((ctx.method, ctx.template, "body", name) for name in ignore)
        return original(ctx, *handled, ignore=ignore, **kwargs)

    monkeypatch.setattr(RequestContext, "fields", observe)
    world = build_world()
    b = world.backend
    callback = f"/interactions/{world.callback_id}/{world.callback_token}/callback"
    dispatch(
        b,
        "POST",
        f"/channels/{world.forum}/threads",
        json={"name": "Topic", "message": {"content": "Starter"}},
    )
    dispatch(b, "POST", callback, json={"type": 5})
    followup = f"/webhooks/{world.app_id}/{world.callback_token}"
    dispatch(b, "POST", followup, json={"content": "Complete the deferred response"})
    dispatch(b, "POST", followup, json={"content": "Follow up"})
    world = build_world()
    b = world.backend
    b.interactions[world.callback_id].source_message_id = world.msg
    callback = f"/interactions/{world.callback_id}/{world.callback_token}/callback"
    dispatch(b, "POST", callback, json={"type": 7, "data": {"content": "Updated"}})
    public = {
        (*key, name)
        for inventory in (NO_EFFECT, PENDING_INPUTS)
        for key, names in inventory.items()
        if key[-1] == "body"
        for name in names
    }
    assert ignored == public


def test_reject_reason_surfaces(route: tuple[str, str]) -> None:
    """A deliberately-refused field fails loudly carrying its documented reason."""
    contract = _contracts()[route]
    for key, reason in contract.reject:
        with pytest.raises(UnsupportedField) as exc:
            _dispatch(contract.method, contract.template, _wrap(contract.kind, key, "x"))
        assert key in exc.value.fields
        assert reason in " ".join(getattr(exc.value, "__notes__", []))


def test_every_write_route_is_classified() -> None:
    """Every write route is honesty-vetted or explicitly exempt — no silent gap.

    The drift guard for the honesty layer (mirrors ``test_parity``): a new write
    route must either flow its body through ``ctx.fields`` or be added to
    ``EXEMPT`` with a reason, or this fails.
    """
    discovery = _discovery()
    contracts = discovery.contracts
    writes = set(_write_routes())
    vetted = set(contracts)
    exempt = set(EXEMPT)
    assert not (vetted & exempt), f"routes both vetted and exempt (stale EXEMPT): {vetted & exempt}"
    assert exempt <= writes, f"EXEMPT names routes that no longer exist: {exempt - writes}"
    unclassified = writes - vetted - exempt
    # Each unclassified route comes with *why* discovery never reached its honesty
    # layer, so a drift failure points at the fix (route the body through ctx.fields,
    # add a resolver mapping, or add to EXEMPT) instead of just naming the route.
    detail = {r: discovery.reasons.get(r, "unknown") for r in sorted(unclassified)}
    assert not unclassified, (
        "unclassified write route(s) — route the body through ctx.fields or add to EXEMPT:\n"
        + "\n".join(f"  {m} {p}: {why}" for (m, p), why in detail.items())
    )
    # No magic coverage count: the partition above already proves every write route
    # is accounted for, and if discovery's reach collapsed those routes would surface
    # here as *unclassified*, not slip by. A route moving from vetted to EXEMPT is a
    # human-reviewed decision gated by the reason each EXEMPT entry must carry.
    assert any(c.reject for c in contracts.values()), (
        "expected at least one reject= route (e.g. prune include_roles)"
    )
