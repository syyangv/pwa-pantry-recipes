"""Parsing of a `材料` / `调料` frontmatter value into a matchable name.

`raw` is the audit anchor and is returned byte-for-byte, so every transformation
happens on a working copy: NFKC folds compatibility forms (`Ｋａｌｅ` → `Kale`)
and must never reach the caller's string.

Five shapes are observed across the 26 distinct `材料` values, plus the three
emoji-only Seasonings in `调料` — the same parser handles both frontmatter keys,
which is why `EMOJI_NAMES` is one key set rather than a `材料`-only table.

The emoji run is a hand-built character-range class over an explicit key set and
not a Unicode property escape (F15, locked). `🍋‍🟩` is `U+1F34B U+200D
U+1F7E9` — one ZWJ sequence meaning lime. A property class matches the three
parts, not the run, and matching them separately leaves garbage behind; only a
set of literal keys can name that sequence. The `regex` module would not help
either, because matching a run rather than its parts needs grapheme
clustering.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal

ParseMethod = Literal[
    "bare",
    "wikilink",
    "emoji_alt",
    "emoji_only",
    "alt_pair",
    "unparseable",
]

EMOJI_NAMES: Final[dict[str, str]] = {
    "🥦": "西兰花",
    "🥚": "鸡蛋",
    "🍚": "米饭",
    "🥔": "土豆",
    "🍠": "红薯",
    "🍅": "番茄",
    "🧄": "蒜",
    "🫚": "姜",
    "🌶️": "小米椒",
    "🍋‍🟩": "青柠",
    "🧀": "奶酪",
    "🍄": "蘑菇",
    "🐔": "鸡肉",
    "🍞": "面包",
    "🧅": "洋葱",
    "🍉": "西瓜",
    "🧈": "黄油",
    "🦀": "螃蟹",
    "🦞": "龙虾",
    "🍋": "柠檬",
    "🍆": "茄子",
    "🦐": "虾",
    "🥬": "生菜",
}

# Decision-dense (F15): the run is an explicit range class plus the two
# invisible joiners, consumed greedily from offset 0. U+FE0F is a variation
# selector that NFKC does not remove, and U+200D is the ZWJ that makes
# `🍋‍🟩` a single unit; without either in the class a run is split and the
# text after it turns to garbage.
_EMOJI_RUN: Final = re.compile(
    r"^(?:[\U0001F300-\U0001FAFF\u2600-\u27bf\u2b00-\u2bff"
    r"\U0001F1E6-\U0001F1FF\ufe0f\u200d])+"
)

_KEYS_LONGEST_FIRST: Final[tuple[str, ...]] = tuple(
    sorted(EMOJI_NAMES, key=lambda key: (-len(key), key))
)

_QUOTE_PAIRS: Final[dict[str, str]] = {
    '"': '"',
    "“": "”",
    "‘": "’",
}

_WIKILINK: Final = re.compile(r"\A\[\[(?P<target>.*)\]\]\Z", re.DOTALL)

#: A trailing quantity, and the qualifier that can follow it. Recipe frontmatter
#: is free text: `鸡蛋 1个`, `香菜 2棵（叶）`, `黄油 15g`. None of that is part of
#: the food's name, and leaving it on turns a resolvable Ingredient into a miss.
#:
#: `（…）` is NFKC-folded to `(…)` before this runs, so the ASCII spelling is the
#: one the parser needs; the full-width alternative is kept for the raw source a
#: reader may be looking at.
_TRAILING_QUANTITY: Final = re.compile(
    r"\s*\d+(?:[./]\d+)?\s*"
    r"(?:tbsp|tsp|汤匙|茶匙|人份|ml|克|个|棵|瓣|把|片|根|勺|g|T)"
    r"(?:\s*\([^)]*\))?\s*$",
    re.IGNORECASE,
)
#: A quantity **prefix** is the other shape: `1/2 tsp 干辣椒碎`, `2 1/2 tbsp 生抽`.
#: It must be stripped before the `/` alt-pair split, or `1/2` becomes the left
#: side of an alt pair and the ladder sees the food name `1`.
_LEADING_QUANTITY: Final = re.compile(
    r"^\s*(?:\d+\s+)?\d+(?:[./]\d+)?\s*"
    r"(?:tbsp|tsp|汤匙|茶匙|人份|ml|克|个|棵|瓣|把|片|根|勺|g|T)"
    r"\s*",
    re.IGNORECASE,
)
#: A trailing `，…` is a qualifier (`干辣椒碎，可选`), not part of the name. The
#: **Chinese** comma only: an ASCII comma is part of a real product name
#: (`Sugar, 4 Lb`) and tier 2 matches that name exactly, so stripping it would
#: turn an exact match into a different food.
_TRAILING_QUALIFIER: Final = re.compile(r"，[^，]*$")
#: A `/` between digits is a fraction, never an alternative. P2 keeps `1/2` from
#: becoming the alt-pair name `1`; this predicate is the parser half of the rule.
_FRACTION_SLASH: Final = re.compile(r"\d\s*/\s*\d")


@dataclass(frozen=True)
class ParsedIngredient:
    """One frontmatter value, its recovered name, and the shape it was written in.

    `parsed_name` is `None` only when the value carries no recoverable name, and
    then `parse_method` is `"unparseable"`. `raw` is always the untouched input.
    """

    raw: str
    parsed_name: str | None
    parse_method: ParseMethod


def parse_ingredient_value(raw: str) -> ParsedIngredient:
    """Parse a `材料` / `调料` value into `(raw, parsed_name, parse_method)`.

    Order: NFKC → one layer of matching surrounding quotes → trailing
    quantity/qualifier text and a leading quantity prefix → `[[…]]` wikilink →
    leading emoji run → a leading `/` makes it an emoji+alt pair → an
    emoji-only value names itself from `EMOJI_NAMES` → a remaining `/` makes it
    a bare `X/Y` pair whose **left** side is the CJK primary → otherwise the
    value is the name. A `/` between digits is a fraction and never an alt pair.
    """
    working = _strip_one_quote_layer(raw.strip())
    # The qualifier is stripped **before NFKC**, because NFKC folds `，` to an
    # ASCII comma — and an ASCII comma is part of a real product name
    # (`Sugar, 4 Lb`), whose exact match tier 2 owns. Two passes so
    # `干辣椒碎，可选，切碎` loses both qualifiers rather than only the last one.
    for _ in range(2):
        working = _TRAILING_QUALIFIER.sub("", working).strip()
    working = unicodedata.normalize("NFKC", working)
    working = _strip_quantities_and_qualifier(working)

    wikilink = _WIKILINK.match(working)
    if wikilink is not None:
        return _parsed(raw, wikilink.group("target"), "wikilink")

    run = _EMOJI_RUN.match(working)
    remainder = working if run is None else working[run.end() :]
    if run is not None and remainder.startswith("/"):
        return _parsed(raw, remainder[1:], "emoji_alt")
    if run is not None and not remainder:
        return _parsed(raw, _emoji_key_name(working), "emoji_only")
    if "/" in remainder and _FRACTION_SLASH.search(remainder) is None:
        return _parsed(raw, remainder.split("/", 1)[0], "alt_pair")
    return _parsed(raw, remainder, "bare")


def _strip_quantities_and_qualifier(value: str) -> str:
    """Remove a trailing `，…` and any quantity text at either end.

    Two passes because the shapes compose: `鸡蛋 1个，打散` has the qualifier
    outside the quantity, while a doubled size (`10g 1 包`) leaves a second
    quantity behind once the first is gone. The function is deliberately not a
    general cleaner — it removes only the two ends, and only when the end is a
    recognised quantity or a `，`-introduced qualifier.
    """
    working = value.strip()
    for _ in range(2):
        working = _TRAILING_QUALIFIER.sub("", working).strip()
        working = _TRAILING_QUANTITY.sub("", working).strip()
    working = _LEADING_QUANTITY.sub("", working)
    return working.strip()


def strip_leading_emoji_run(value: str) -> str:
    """Return `value` without its leading emoji run; other text is untouched.

    The run is a range class rather than a dictionary lookup so a VS-16-only or
    ZWJ-only sequence stays consumable when it names nothing in
    `EMOJI_NAMES`. Shared with `app.recipes.normalize`, which strips the run from
    catalog names too.
    """
    run = _EMOJI_RUN.match(value)
    return value[run.end() :] if run is not None else value


def _strip_one_quote_layer(value: str) -> str:
    """Remove one matching pair of surrounding quotes, then re-trim."""
    if len(value) >= 2:
        opening, closing = value[0], value[-1]
        if _QUOTE_PAIRS.get(opening) == closing:
            return value[1:-1].strip()
    return value


def _emoji_key_name(value: str) -> str | None:
    """Resolve a value that is entirely an emoji run to its dictionary name.

    Longest key first, so a multi-codepoint ZWJ key wins over any shorter one it
    starts with, and a key only matches when the run ends there — `🐔🍄` is two
    emoji, not a `🐔`. Lookups run with and without U+FE0F so `🌶` and `🌶️`
    both reach `小米椒`.
    """
    for key in _KEYS_LONGEST_FIRST:
        if _key_covers(key, value) or _key_covers(_without_selector(key), value):
            return EMOJI_NAMES[key]
    return None


def _key_covers(key: str, value: str) -> bool:
    if not value.startswith(key):
        return False
    return len(value) == len(key) or _EMOJI_RUN.match(value[len(key) :]) is None


def _without_selector(key: str) -> str:
    return key.replace("\ufe0f", "")


def _parsed(raw: str, name: str | None, method: ParseMethod) -> ParsedIngredient:
    trimmed = name.strip() if name is not None else ""
    if not trimmed:
        return ParsedIngredient(raw=raw, parsed_name=None, parse_method="unparseable")
    return ParsedIngredient(raw=raw, parsed_name=trimmed, parse_method=method)
