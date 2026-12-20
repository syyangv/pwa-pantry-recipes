#!/usr/bin/env python3
"""The canonical Pantry line grammar — parse vocabulary and the ingest writer.

**One definition of a `Pantry.md` task line.** `pwa-obsidian-daily` and
`pwa-pantry-recipes` both parse this note, and `amazon-orders` and
`wholefoods-to-pantry` write into it. The original consumers had grown their
own copies of the same sixteen regular expressions, the same
emoji-date extraction, and the same per-unit money walk. The copies started
byte-identical and had begun to drift, which is why this module exists: the
grammar is shared, the inventory *semantics* are not.

What lives here
---------------
* The line grammar: task/fence/heading shapes, the metadata emoji (``➕`` added,
  ``🛫`` started, ``✅``/``❌`` ended, ``📅``, ``✍️``), ``💵`` money, ``#tag``,
  and the ``k/N`` unit split.
* Pure extractors over one raw line: :func:`clean_text`, :func:`tags_of`,
  :func:`date_marker`, :func:`money_value`, :func:`indent_width`.
* :func:`money_of` — the per-unit money rule: a ``k/N`` child has no price of
  its own and inherits its **nearest** parent's ``💵``, which is the per-unit
  price. The walk stops at the first lower-indent row even when that row has no
  price, because a grandparent's price is not this unit's price.
* :func:`format_lines` — the ingest writer. Its output is already in the
  vault's canonical slot order, ``Name 💵 $X.XX ➕ YYYY-MM-DD``, so the
  `task-date-recorder` plugin never has to relocate the price marker.

What deliberately does NOT live here
------------------------------------
``open``/``in_progress``/``done`` derivation, the protein-powder money
exclusion, and the 冷冻 section rule stay in the app that owns the product
question — those answers genuinely differ between the two PWAs, and folding
them together would be a behaviour change disguised as a refactor.

Row layout
----------
Both parsers collect a raw row as::

    (byte_start, indent, status_char, text, section, line_index, frozen, subsection)

``indent`` is the *binary* nesting flag from :func:`indent_width` (0 = top
level, 1 = child), not a column count: the parsers compare indents with ``<``,
which only needs the two levels. This is the existing behaviour of both
consumers, pinned here so a tab-indented note and a two-space-indented note
agree.

Consumers get this file by vendoring (``scripts/vendor.py`` in
``syyangv/pwa-template``) — never by importing across repositories.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from datetime import date

#: A raw task row, in the layout both parsers collect (see the module docstring).
RawRow = tuple[int, int, str, str, str | None, int, bool, str | None]

# --- The line grammar ------------------------------------------------------

LINE_RE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r|$)")
FENCE_RE = re.compile(r"^(`{3,})(.*)$")
# Task line: leading indent, `- [x]` marker, then the item text. The status is
# a SINGLE CHARACTER and it is matched, never assumed: `[>]` and `[-]` are real
# markers in this vault and neither is open.
TASK_RE = re.compile(r"^(?P<indent>[ \t]*)- \[(?P<status>.)\][ \t]*(?P<text>.*)$")
# The note's own dataview money regex (parent money falls back to unit rows).
MONEY_RE = re.compile(r"💵\s*\$?([\d,]+(?:\.\d+)?)")
# Unit-split child: text like `1/2` or `2/2` (the note's per-unit counting).
UNIT_RE = re.compile(r"^\d+\/\d+")
EMBED_RE = re.compile(r"^!\[\[")
COMMENT_RE = re.compile(r"^\s*<!--")
# Any heading line (all levels) — the nearest heading's title decides whether
# a task sits in a 冷冻 (frozen) section, mirroring pantry_controls.md.
HEADING_RE = re.compile(r"^(?P<marker>#{1,6})[ \t]+(?P<body>[^\r\n]+?)[ \t]*$")
# Pantry metadata conventions: added ➕ date, in-progress 🛫 date, ended ✅/❌
# date, and the date tokens stripped from display text (✍️ ➕ 🛫 📅 ✅ ❌ + date).
ADDED_RE = re.compile(r"➕\s*(\d{4}-\d{2}-\d{2})")
STARTED_RE = re.compile(r"🛫\s*(\d{4}-\d{2}-\d{2})")
ENDED_RE = re.compile(r"[✅❌]\s*(\d{4}-\d{2}-\d{2})")
DATE_TOKEN_RE = re.compile(r"(?:✍️|➕|🛫|📅|✅|❌)\s*\d{4}-\d{2}-\d{2}")
TAG_RE = re.compile(r"(?:^|[ \t])#(?P<tag>[^\s#]+)")
TAG_TOKEN_RE = re.compile(r"(?:^|[ \t])#[^\s#]+")
# Numbered top-level section: `# 1 冰箱` -> number "1", title "冰箱".
SECTION_NUMBER_RE = re.compile(r"^\d+$")

#: Task markers that count as held stock. `[x]`/`[>]`/`[-]` are not open.
OPEN_STATUSES = frozenset({" ", "/"})

#: UTF-8 bytes of the three status glyphs. The parse stream matches them as text
#: (`STARTED_RE`/`ENDED_RE`); the toggle stream patches raw bytes, because it
#: rewrites one task line by byte span and never re-encodes the whole note. One
#: definition keeps a glyph change from updating only half the pipeline — and a
#: half-updated glyph is invisible until a toggle writes a marker the parser
#: then fails to read.
STATUS_DONE_BYTES = "✅".encode()
STATUS_START_BYTES = "🛫".encode()
STATUS_CANCEL_BYTES = "❌".encode()

#: Parsing bounds — a malformed note must fail closed, not exhaust memory.
MAX_ITEMS_PER_SECTION = 200
MAX_ITEMS_TOTAL = 1000

# --- The `$ flow` history vocabulary --------------------------------------
# Each event kind is the first `emoji + YYYY-MM-DD` on a row: ➕ ingested,
# ✅ consumed, ❌ cancelled. The unit test is the note's unanchored /\d+\/\d+/.
FLOW_UNIT_RE = re.compile(r"\d+/\d+")
FLOW_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ingested", ADDED_RE),
    ("consumed", re.compile(r"✅\s*(\d{4}-\d{2}-\d{2})")),
    ("cancelled", re.compile(r"❌\s*(\d{4}-\d{2}-\d{2})")),
)
MAX_FLOW_EVENTS = 5000


class PantryError(ValueError):
    """A typed failure with a stable code; a route maps it to 503.

    Raised — never swallowed — for an unreadable source, a missing one, a note
    that will not decode or parse, a note over ``max_bytes``, and an over-full
    note. The caller must not substitute an empty stock set: an empty Pantry
    and an unreadable one are the same screen, and only one of them is true.
    """


# --- Extractors over one raw line -----------------------------------------


def clean_text(raw: str) -> str:
    """Display text without money, tags, and emoji-date metadata.

    The PWA surfaces those as structured fields (money span, tag badges, age
    badge), so a row's text must not repeat them.
    """
    cleaned = MONEY_RE.sub("", raw)
    cleaned = DATE_TOKEN_RE.sub("", cleaned)
    cleaned = TAG_TOKEN_RE.sub("", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def tags_of(raw: str) -> tuple[str, ...]:
    """Every ``#tag`` on the line, in order, without the ``#``."""
    return tuple(TAG_RE.findall(raw))


def date_marker(raw: str, pattern: re.Pattern[str]) -> str | None:
    """The first ``YYYY-MM-DD`` carried by ``pattern`` (➕/🛫/✅), else None."""
    match = pattern.search(raw)
    return match.group(1) if match is not None else None


def money_value(text: str) -> float | None:
    """The ``💵`` amount on one line, rounded to cents, or None."""
    match = MONEY_RE.search(text)
    if match is None:
        return None
    try:
        return round(float(match.group(1).replace(",", "")), 2)
    except ValueError:
        return None


def indent_width(indent: str) -> int:
    """Binary nesting flag: 0 for a top-level row, 1 for any indented row.

    Deliberately not a column count — see the module docstring. A tab counts as
    four columns before the flag is taken, which is what makes a tab-indented
    child and a two-space-indented child land on the same value.
    """
    width = 0
    for character in indent:
        width += 4 if character == "\t" else 1
    return 1 if width > 0 else 0


def money_of(rows: Sequence[RawRow], index: int) -> float | None:
    """Row money: its own ``💵`` value, else its nearest parent's.

    **The per-unit invariant, implemented once.** A ``k/N`` child carries no
    ``💵`` of its own — the parent's value *is* the per-unit price — so the
    child inherits it and the parent is flagged ``has_units`` for exclusion by
    the caller. The walk stops at the first lower-indent row even when that row
    has no money, because a grandparent's price is not this unit's price.
    """
    indent = rows[index][1]
    text = rows[index][3]
    match = MONEY_RE.search(text)
    if match is not None:
        try:
            return round(float(match.group(1).replace(",", "")), 2)
        except ValueError:
            return None
    if UNIT_RE.match(text):
        for earlier in range(index - 1, -1, -1):
            if rows[earlier][1] < indent:
                ancestor_money = money_of(rows, earlier)
                if ancestor_money is not None:
                    return ancestor_money
                break
    return None


# --- The ingest writer -----------------------------------------------------

#: A price as it may arrive from a scraper: `$7.49`, `7.5`, `$1,234.56`.
PRICE_RE = re.compile(r"^\$?(\d{1,3}(,\d{3})*|\d+)(\.\d{1,2})?$")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def check_date(value: str) -> None:
    """Raise ``ValueError`` unless ``value`` is a real ``YYYY-MM-DD`` date."""
    if not _DATE_RE.fullmatch(value or ""):
        raise ValueError(f"invalid date {value!r}: expected YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"invalid date {value!r}: {exc}") from exc


def format_price(price: str | None) -> str | None:
    """Normalise a captured price to ``$X.XX``; ``None`` stays ``None``."""
    if price is None:
        return None
    if not PRICE_RE.match(price):
        raise ValueError(f"invalid price {price!r}")
    amount = float(price.lstrip("$").replace(",", ""))
    return f"${amount:.2f}"


def format_lines(
    name: str,
    added_date: str,
    price: str | None = None,
    qty: int = 1,
    tag: str | None = None,
) -> list[str]:
    """The Pantry task lines for one ingested item (no trailing newline).

    Canonical shape::

        - [ ] Name 💵 $X.XX ➕ YYYY-MM-DD
          - [ ] 1/N ➕ YYYY-MM-DD    (only when qty > 1)

    An optional single tag (SF or #SF) goes after the name and each unit
    count. Whitespace is not permitted in a tag.

    ``➕`` is the added/delivery date and is the ONLY date written here: ``🛫``
    is the user's consumption-start date, set when they begin the item, and
    writing it at ingest made every new line look already-started (and left the
    age badge with nothing to count from). ``💵`` sits **before** ``➕`` because
    that is the slot order the vault's `task-date-recorder` plugin normalises
    to; writing it after the date is stable only until the line is first
    touched.
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("item name is required")
    check_date(added_date)
    if not isinstance(qty, int) or qty < 1:
        raise ValueError(f"invalid qty {qty!r}: expected integer >= 1")
    money = format_price(price)
    tag_suffix = ""
    if tag is not None:
        normalized = "#" + tag.removeprefix("#")
        if not TAG_RE.fullmatch(normalized):
            raise ValueError(f"invalid tag {tag!r}: expected one tag without whitespace")
        tag_suffix = f" {normalized}"

    parent = f"- [ ] {name}{tag_suffix}"
    if money is not None:
        parent += f" 💵 {money}"
    lines = [f"{parent} ➕ {added_date}"]
    if qty > 1:
        lines += [f"  - [ ] {n}/{qty}{tag_suffix} ➕ {added_date}" for n in range(1, qty + 1)]
    return lines


def main(argv: list[str] | None = None) -> int:
    """CLI: print the canonical lines for one item (used by ingest skills)."""
    parser = argparse.ArgumentParser(description="Render canonical Pantry.md task lines")
    parser.add_argument("item_name")
    parser.add_argument("--delivery-date", required=True, help="YYYY-MM-DD (becomes ➕)")
    parser.add_argument("--price", default=None, help="effective per-unit price, e.g. $7.49")
    parser.add_argument("--qty", type=int, default=1)
    parser.add_argument("--tag", help="one optional Pantry tag, e.g. #SF or SF")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        lines = format_lines(
            args.item_name, args.delivery_date, price=args.price, qty=args.qty, tag=args.tag
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
