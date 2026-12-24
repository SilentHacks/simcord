"""Run AutoMod's Rust-flavored patterns with Python's ``re``, or refuse them.

Discord matches ``regex_patterns`` with Rust's regex engine. The syntax both
engines read the same way is accepted, with the few spellings that differ
rewritten. A pattern Rust itself rejects raises :class:`InvalidPattern`; one
only Rust can run raises :class:`UnsupportedPattern`.
"""

from __future__ import annotations

import re
from functools import lru_cache


class InvalidPattern(ValueError):
    """Rust's regex engine rejects the pattern."""


class UnsupportedPattern(ValueError):
    """Rust accepts the pattern, but Python cannot run it the same way."""


_QUANTIFIER = re.compile(r"[*+?]|\{\d+(?:,\d*)?\}")
_ESCAPE = re.compile(
    r"\\(?:x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|[dDwWsSntrfva]|[ -/:;=?@\[-`{-~])"
)
_GROUP_NAME = re.compile(r"\?P?<([A-Za-z_][A-Za-z0-9_]*)>")
_FLAGS = re.compile(r"\?([a-zA-Z]*)(-[a-zA-Z]+)?([:)])")


def _escape(pattern: str, at: int) -> str:
    """The escape at ``at`` that means the same in both engines."""
    if found := _ESCAPE.match(pattern, at):
        return found[0]
    following = pattern[at + 1 : at + 2]
    if following in ("p", "P", "x", "u", "U", "<", ">"):
        raise UnsupportedPattern(f"\\{following}")
    raise InvalidPattern(pattern[at : at + 2])


def _character_class(pattern: str, at: int) -> str:
    """The bracketed class starting at ``at``, without Rust's nested classes and set operations."""
    end = at + 1
    if pattern[end : end + 1] == "^":
        end += 1
    if pattern[end : end + 1] == "]":
        end += 1
    while end < len(pattern) and pattern[end] != "]":
        if pattern[end] == "[" or pattern[end : end + 2] in ("&&", "--", "~~"):
            raise UnsupportedPattern("nested classes and set operations")
        end += len(_escape(pattern, end)) if pattern[end] == "\\" else 1
    if end >= len(pattern):
        raise InvalidPattern("unclosed character class")
    return pattern[at : end + 1]


def _group(pattern: str, at: int, multiline: bool) -> tuple[str, str, bool, bool]:
    """Read a group opening: source, Python spelling, multi-line mode, and whether it opens a group."""
    if pattern[at + 1 : at + 2] != "?":
        return "(", "(", multiline, True
    if name := _GROUP_NAME.match(pattern, at + 1):
        return "(" + name[0], f"(?P<{name[1]}>", multiline, True
    flags = _FLAGS.match(pattern, at + 1)
    if flags is None or (not flags[1] and not flags[2] and flags[3] == ")"):
        raise InvalidPattern("look-around and backreferences")
    on, off, close = flags[1], (flags[2] or "")[1:], flags[3]
    source = "(" + flags[0]
    if set(on + off) - set("imsRUux"):
        raise InvalidPattern(source)
    if set(on + off) - set("ims") or len(set(on + off)) != len(on + off):
        raise UnsupportedPattern(source)
    if close == ")" and (off or not re.fullmatch(r"(?:\(\?[ims]+\))*", pattern[:at])):
        raise UnsupportedPattern(f"{source} after the start of the pattern")
    return source, source, ("m" in on or multiline) and "m" not in off, close == ":"


@lru_cache(maxsize=256)
def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Compile one AutoMod pattern so that Python matches what Rust would."""
    translated: list[str] = []
    multiline = False
    outer: list[bool] = []
    at = 0
    repeatable = anchored = False
    while at < len(pattern):
        character = pattern[at]
        if quantifier := _QUANTIFIER.match(pattern, at):
            if not repeatable:
                raise InvalidPattern("a repetition needs something to repeat")
            if anchored:
                raise UnsupportedPattern("a repeated anchor")
            source = spelled = quantifier[0]
            if pattern[at + len(source) : at + len(source) + 1] == "?":
                source = spelled = source + "?"
            if _QUANTIFIER.match(pattern, at + len(source)):
                # Python reads a second quantifier as possessive or as an error.
                raise UnsupportedPattern("stacked repetitions")
        elif character == "{":
            if re.match(r"\{\s*[\d,]", pattern[at:]):
                raise UnsupportedPattern("this repetition range")
            raise InvalidPattern("{")
        elif character == "(":
            source, spelled, inner, opens = _group(pattern, at, multiline)
            if opens:
                outer.append(multiline)
            multiline = inner
        elif character == ")":
            if not outer:
                raise InvalidPattern("unopened group")
            multiline = outer.pop()
            source = spelled = character
        elif character == "[":
            source = spelled = _character_class(pattern, at)
        elif character == "$":
            # Without multi-line mode Python's ``$`` also matches before a final line break.
            source, spelled = character, "$" if multiline else r"\Z"
        elif character == "\\" and pattern[at + 1 : at + 2] in ("A", "z", "b", "B"):
            source = pattern[at : at + 2]
            if source == r"\b" and pattern[at + 2 : at + 3] == "{":
                raise UnsupportedPattern(r"\b{")
            # Python's own ``\B`` never matches in empty text.
            spelled = {r"\z": r"\Z", r"\B": r"(?!\b)"}.get(source, source)
        elif character == "\\":
            source = spelled = _escape(pattern, at)
        else:
            source = spelled = character
        translated.append(spelled)
        anchored = source in ("^", "$", r"\A", r"\z", r"\b", r"\B")
        repeatable = not (source == "(" or source.startswith("(?") or character == "|")
        at += len(source)
    try:
        return re.compile("".join(translated))
    except (re.error, OverflowError) as error:
        raise InvalidPattern(str(error)) from error
