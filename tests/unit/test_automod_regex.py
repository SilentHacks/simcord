"""Patterns checked against Rust's own regex crate (1.13.1) when the translation was written."""

import pytest

from simcord.backend.automod_regex import InvalidPattern, UnsupportedPattern, compile_pattern


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        ("cat$", "cat\n", None),
        ("(?m)cat$", "cat\nx", "cat"),
        ("(?m:^a$)|b$", "b\n", None),
        ("(?m:(?-m:a$))", "a\n", None),
        (r"a\z", "a", "a"),
        (r"(?<first>a)b", "ab", "ab"),
        (r"\B", "", ""),
        ("(?i)(?s)a.b", "A\nB", "A\nB"),
        ("(?i:c)at", "Cat", "Cat"),
        ("(?i:c)at", "CAT", None),
        ("[]a]+", "a]", "a]"),
        ("a{2,3}?", "aaa", "aa"),
        (r"a\ b", "a b", "a b"),
        (r"[\w-]+", "a-1!", "a-1"),
    ],
)
def test_patterns_match_like_rust(pattern, text, expected):
    found = compile_pattern(pattern).search(text)
    assert (found and found[0]) == expected


@pytest.mark.parametrize(
    "pattern",
    [
        "a(?=b)",
        "a(?!b)",
        "(?<=a)b",
        r"(a)\1",
        "(?P<n>a)(?P=n)",
        "(?>a)",
        "(?#note)a",
        r"a\Z",
        r"\q",
        "a{b",
        "*a",
        "(?i)*a",
        "(a",
        "a)",
        "[a",
        "[b-a]",
        "a{3,1}",
        "(?)",
    ],
)
def test_patterns_rust_rejects(pattern):
    with pytest.raises(InvalidPattern):
        compile_pattern(pattern)


@pytest.mark.parametrize(
    "pattern",
    [
        r"\p{Greek}",
        r"\x{41}",
        r"\<a",
        r"\b{start}a",
        "[[:alpha:]]",
        "[a-z&&[^b]]",
        "[a--b]",
        "a(?i)b",
        "(?-i)a",
        "(?U)a+",
        "(?x)a b",
        "a*+",
        "a**",
        "^*a",
        "a{ 2}",
    ],
)
def test_patterns_only_rust_can_run(pattern):
    with pytest.raises(UnsupportedPattern):
        compile_pattern(pattern)
