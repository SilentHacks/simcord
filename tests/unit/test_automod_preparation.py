from copy import deepcopy

import pytest

from simcord.backend import Backend, serializers
from simcord.http import router


def _world(keywords):
    backend = Backend()
    guild = backend.create_guild("AutoMod")
    body = {
        "name": "Keywords",
        "event_type": 1,
        "trigger_type": 1,
        "trigger_metadata": {"keyword_filter": keywords, "extra": {"values": ["original"]}},
        "actions": [{"type": 1, "metadata": {"custom_message": "blocked", "extra": ["original"]}}],
    }
    rule = backend.create_auto_mod_rule(guild.id, backend.bot_user.id, body)
    return backend, guild, rule, body


def _matched(backend, rule, content):
    """The keyword of ``rule`` that ``content`` trips."""
    found = backend._auto_mod_match(rule, content)
    return None if found is None else found[0]


@pytest.mark.parametrize("edit", [False, True])
def test_nested_inputs_and_payloads_are_independent(edit):
    backend, guild, rule, body = _world(["original"])
    if edit:
        body["trigger_metadata"]["keyword_filter"] = ["replacement"]
        backend.edit_auto_mod_rule(guild.id, rule.id, body)
    expected = deepcopy(body)
    first = serializers.auto_mod_rule_payload(backend, rule)
    second = serializers.auto_mod_rule_payload(backend, rule)
    body["trigger_metadata"]["keyword_filter"][:] = ["caller"]
    body["trigger_metadata"]["extra"]["values"].append("caller")
    body["actions"][0]["metadata"]["extra"].append("caller")
    first["trigger_metadata"]["keyword_filter"][:] = ["consumer"]
    first["trigger_metadata"]["extra"]["values"].append("consumer")
    first["actions"][0]["metadata"]["extra"].append("consumer")
    for payload in (second, serializers.auto_mod_rule_payload(backend, rule)):
        assert payload["trigger_metadata"] == expected["trigger_metadata"]
        assert payload["actions"] == expected["actions"]
    keyword = expected["trigger_metadata"]["keyword_filter"][0]
    assert _matched(backend, rule, keyword) == keyword
    assert _matched(backend, rule, "caller consumer") is None


@pytest.mark.parametrize("method", ["POST", "PATCH", "GET", "LIST"])
def test_http_responses_logs_and_events_do_not_alias_rules(method):
    backend = Backend()
    guild = backend.create_guild("AutoMod")
    body = {
        "name": "Keywords",
        "event_type": 1,
        "trigger_type": 1,
        "trigger_metadata": {"keyword_filter": ["original"], "allow_list": ["safe"]},
        "actions": [{"type": 1, "metadata": {"custom_message": "blocked"}}],
    }
    rule = backend.create_auto_mod_rule(guild.id, backend.bot_user.id, body)
    path = f"/guilds/{guild.id}/auto-moderation/rules"
    if method in ("PATCH", "GET"):
        path += f"/{rule.id}"
    # A rule's trigger type cannot change (Modify Auto Moderation Rule lists no such field).
    sent = {"POST": body, "PATCH": {k: v for k, v in body.items() if k != "trigger_type"}}
    response = router.dispatch(
        backend,
        "GET" if method == "LIST" else method,
        path,
        json=sent.get(method),
    )
    if method == "LIST":
        response = response[0]
    stored = backend.get_auto_mod_rule(guild.id, int(response["id"]))
    history = deepcopy(backend.transcript)
    request = deepcopy(backend.http_requests[-1].json)
    body["trigger_metadata"]["keyword_filter"][:] = ["caller"]
    body["trigger_metadata"]["allow_list"].append("caller")
    body["actions"][0]["metadata"]["custom_message"] = "caller"
    response["trigger_metadata"]["keyword_filter"][:] = ["consumer"]
    response["trigger_metadata"]["allow_list"].append("consumer")
    response["actions"][0]["metadata"]["custom_message"] = "consumer"
    assert stored.trigger_metadata["keyword_filter"] == ["original"]
    assert stored.trigger_metadata["allow_list"] == ["safe"]
    assert stored.actions[0]["metadata"]["custom_message"] == "blocked"
    assert backend.transcript == history
    assert backend.http_requests[-1].json == request
    assert _matched(backend, stored, "original") == "original"
    assert _matched(backend, stored, "caller consumer") is None


def test_failed_ingress_copy_leaves_rule_unchanged():
    backend, guild, rule, body = _world(["original"])
    before = serializers.auto_mod_rule_payload(backend, rule)
    history = deepcopy(backend.transcript)

    class Uncopyable:
        def __deepcopy__(self, memo):
            raise RuntimeError("cannot copy input")

    with pytest.raises(RuntimeError, match="cannot copy input"):
        backend.edit_auto_mod_rule(
            guild.id,
            rule.id,
            {
                "name": "changed",
                "trigger_metadata": {"keyword_filter": ["changed"]},
                "actions": [Uncopyable()],
            },
        )
    assert serializers.auto_mod_rule_payload(backend, rule) == before
    assert backend.transcript == history
    assert _matched(backend, rule, "original") == "original"
    with pytest.raises(RuntimeError, match="cannot copy input"):
        backend.create_auto_mod_rule(guild.id, backend.bot_user.id, {**body, "actions": [Uncopyable()]})
    assert list(guild.auto_mod_rules) == [rule.id]
    assert backend.transcript == history


@pytest.mark.parametrize("edit", [False, True])
def test_event_delivery_failure_does_not_roll_back_committed_rule(edit):
    backend, guild, rule, body = _world(["original"])
    body["trigger_metadata"]["keyword_filter"] = ["committed"]

    def fail_delivery(event, payload):
        raise RuntimeError("delivery failed")

    backend.subscribers.append(fail_delivery)
    with pytest.raises(RuntimeError, match="delivery failed"):
        if edit:
            backend.edit_auto_mod_rule(guild.id, rule.id, body)
        else:
            backend.create_auto_mod_rule(guild.id, backend.bot_user.id, body)
    committed = rule if edit else list(guild.auto_mod_rules.values())[-1]
    assert backend.get_auto_mod_rule(guild.id, committed.id) is committed
    assert _matched(backend, committed, "committed") == "committed"
    assert _matched(backend, committed, "original") is None


@pytest.mark.parametrize(
    ("keywords", "content", "expected"),
    [
        (["later", "earlier"], "earlier then later", "later"),
        (["spam"], "spammer", None),
        (["spam"], "éSPAMé", None),
        (["spam"], "(SPAM)", "spam"),
        (["spam"], "1spam", None),
        (["spam"], "spam1", None),
        (["spam*"], "spammer", "spam*"),
        (["spam*"], "antispam", None),
        (["*spam"], "antispam", "*spam"),
        (["*spam"], "spammer", None),
        (["*spam*"], "antispammer", "*spam*"),
        (["**spam**"], "antispammer", "**spam**"),
        (["s"], "\N{LATIN SMALL LETTER LONG S}", "s"),
        (["k"], "\N{KELVIN SIGN}", "k"),
        (["\N{LATIN SMALL LETTER LONG S}"], "S", "\N{LATIN SMALL LETTER LONG S}"),
        (["\N{KELVIN SIGN}"], "K", "\N{KELVIN SIGN}"),
        (["i"], "\N{LATIN CAPITAL LETTER I WITH DOT ABOVE}", "i"),
        (["i"], "\N{LATIN SMALL LETTER DOTLESS I}", "i"),
        (["spam"], "xSPAMx", None),
        (["spam"], "xSPAMx then SPAM!", "spam"),
        (["spam", "spam", "*spam*"], "xSPAMx", "*spam*"),
        (["a*b"], "a*b", "a*b"),
        (["a*b"], "axxb", None),
        (["*a*b*"], "xa*by", "*a*b*"),
        (["", "*", "**", "spam"], "spam", "spam"),
        (["missing", "last"], "last", "last"),
        (["missing", "last"], "clean", None),
    ],
)
def test_keyword_matching_preserves_order_wildcards_and_boundaries(keywords, content, expected):
    backend, _, rule, _ = _world(keywords)
    assert _matched(backend, rule, content) == expected
    assert _matched(backend, rule, content) == expected


def test_internal_edits_and_separate_live_rules_keep_matching_current():
    backend, guild, first, body = _world(["original"])
    second = backend.create_auto_mod_rule(guild.id, backend.bot_user.id, body)
    for rule in (first, second):
        assert _matched(backend, rule, "original") == "original"
    first.trigger_metadata["keyword_filter"][:] = ["inplace"]
    assert _matched(backend, first, "original") is None
    assert _matched(backend, first, "inplace") == "inplace"
    assert _matched(backend, second, "original") == "original"
    first.trigger_metadata = {"keyword_filter": ["replacement"]}
    assert _matched(backend, first, "inplace") is None
    assert _matched(backend, first, "replacement") == "replacement"
    second.trigger_metadata["keyword_filter"] = ["separate"]
    assert _matched(backend, second, "original") is None
    assert _matched(backend, second, "separate") == "separate"
    assert _matched(backend, first, "replacement") == "replacement"


class _RegexOnlyString(str):
    def isascii(self):
        raise AssertionError("subclass must use regex matching")

    def lower(self):
        raise AssertionError("subclass must use regex matching")


@pytest.mark.parametrize("subclass_keyword", [False, True])
@pytest.mark.parametrize("subclass_content", [False, True])
def test_keyword_matching_keeps_string_subclass_fallback(subclass_keyword, subclass_content):
    keyword = _RegexOnlyString("spam") if subclass_keyword else "spam"
    backend, _, rule, _ = _world([keyword])
    for content, expected in [("clean", None), ("xSPAMx", None), ("SPAM!", keyword)]:
        if subclass_content:
            content = _RegexOnlyString(content)
        assert _matched(backend, rule, content) == expected


@pytest.mark.parametrize("identity_equality", [False, True])
def test_text_identical_subclasses_keep_their_own_preparation(identity_equality):
    class StrictKeyword(str):
        def __str__(self):
            raise AssertionError("keyword must not be normalized")

        if identity_equality:

            def __eq__(self, other):
                return self is other

            __hash__ = object.__hash__

    class LooseKeyword(StrictKeyword):
        def startswith(self, *args, **kwargs):
            return True

        def endswith(self, *args, **kwargs):
            return True

    backend, _, rule, _ = _world([StrictKeyword("word"), LooseKeyword("word")])
    strict, loose = rule.trigger_metadata["keyword_filter"]
    for _ in range(2):
        assert _matched(backend, rule, "swordé") is loose
        assert _matched(backend, rule, "WORD!") is strict


def test_literal_misses_keep_unicode_and_later_hits_current():
    backend, _, rule, _ = _world(["*s*", "k"])
    for content, expected in [
        ("clean", None),
        ("\N{LATIN SMALL LETTER LONG S}", "*s*"),
        ("S", "*s*"),
        ("\N{KELVIN SIGN}", "k"),
        ("K", "k"),
        ("clean", None),
    ]:
        assert _matched(backend, rule, content) == expected
    rule.trigger_metadata["keyword_filter"][:] = ["new"]
    assert _matched(backend, rule, "K") is None
    assert _matched(backend, rule, "NEW") == "new"


def test_matching_keyword_does_not_prepare_unvisited_tail():
    class UnpreparableKeyword(str):
        def strip(self, chars=None):
            raise RuntimeError("cannot prepare keyword")

    backend, _, rule, _ = _world(["first", UnpreparableKeyword("later")])
    assert _matched(backend, rule, "FIRST") == "first"
    with pytest.raises(RuntimeError, match="cannot prepare keyword"):
        _matched(backend, rule, "clean")


def test_deferred_regex_keeps_its_owner_after_equal_keyword_replacement():
    class DifferentBoundaries(str):
        def startswith(self, *args, **kwargs):
            return True

        def endswith(self, *args, **kwargs):
            return True

    backend, _, rule, _ = _world(["word"])
    assert _matched(backend, rule, "clean") is None
    replacement = DifferentBoundaries("word")
    rule.trigger_metadata["keyword_filter"][:] = [replacement]
    assert _matched(backend, rule, "swordé") is None
    assert _matched(backend, rule, "WORD!") is replacement
