#!/usr/bin/env python3
"""Read-only triage for ingredient links: unresolved slots and unlinked stock.

    .venv/bin/python scripts/audit_unmatched.py
    .venv/bin/python scripts/audit_unmatched.py --json
    .venv/bin/python scripts/audit_unmatched.py --item-ids 250,251,253
    .venv/bin/python scripts/audit_unmatched.py --recipe "红烧肉"

**What problem this answers.** The recipe→catalog ladder is deliberately
conservative: a miss renders a chip, and a false positive renders a chip
claiming you have something you do not. That is the right default, but it means
a newly bought grocery item can sit in `pantry_items.db` with no recipe ever
able to reach it, and a newly written recipe can name an ingredient no catalog
row explains. Neither failure is visible in the app: one is an orphan purchase,
the other is a permanent amber chip. This script surfaces both, and the
candidate rows that would let a human decide whether a `synonyms.yaml` entry is
the honest fix.

**Read-only, all three inputs.** The catalog is opened through
`app.pantry.catalog.open_read_only()` — the same `file:<path>?mode=ro` URI plus
`PRAGMA query_only` the app uses — so the producer's tracked database cannot be
written (AGENTS.md #4). The vault is only ever read: recipes through
`parse_recipe()`, `Pantry.md` through `parse_pantry()`. This script never opens
`recipes.sqlite3`, never calls the mapping store, and never writes a note. It is
safe to run against the live vault at any time.

**It reuses the shipped ladder, not a second one.** `resolve_ingredient()` is the
real matcher, driven with the real `StockJoin` from `join_stock()`, so a slot is
"unresolved" here exactly when the app would paint it missing. The stock side
inherits `join_stock()`'s `# 4 零食` exclusion and its done-item filtering. The
orphan section additionally drops Pantry Category family `4` (snacks), `5`
(drinks), `6`/`skip` (household/non-food), and keeps `1.1`, `1.2`, `2`, `3` —
the food families a recipe can use. `area`-excluded rows never enter the
candidate universe at all.

**It does not invent a synonym.** A candidate is evidence, not a verdict.
String overlap cannot distinguish `茄子` from `蒜香蒸茄子` (a prepared dish) and
`土豆` from `土豆粉` (starch), which is exactly why the ladder refuses those
matches. So this script prints the candidate with its relation and category,
and the caller — a skill or a human — decides whether the two names are the same
food and proposes the `synonyms.yaml` entry for approval. The one automatic
statement it makes is negative and useful: when a name already has a lexicon
entry but no catalog row reaches it, the gap is a *purchase* gap, not an alias
gap, and adding a second entry would be a duplicate-name error at load time.

**Modes.** No flags is the full corpus. `--item-ids` is the post-grocery-ingest
view: inspect the rows an order just inserted or touched, show which recipes
already reach each one, which unresolved slots it is a plausible candidate for,
and whether it is an in-stock cooking item nothing names. `--recipe` is the
post-recipe-add/edit view: one note's unresolved slots and their candidates.
The two modes are mutually exclusive.

**Output is a report, not a gate.** Findings exit 0. A missing/unreadable vault,
database, or `Pantry.md` exits 1 (fail closed, never an empty report). A bad
recipe name or malformed `--item-ids` exits 2. Nothing is ever written, so there
is no third state to report.

**Why the catalog query lives here rather than in `PantryCatalog`.** The app's
catalog provider is constructed from the fail-closed `Settings`, which requires a
public origin, an owner identity, and a writable `APP_DATA_DIR` — none of which a
read-only audit should need. The five selected columns are the same five
`app.pantry.catalog._SELECT_ITEMS` names, and `build_snapshot()` does all the
projection, so the only duplicate is one SELECT list. `tests/recipes/
test_audit_unmatched.py` compares this snapshot against `PantryCatalog`'s to keep
the two from drifting.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

_REPO_ROOT: Final = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:  # runnable as `python scripts/…` from anywhere
    sys.path.insert(0, str(_REPO_ROOT))

from app.pantry.catalog import (  # noqa: E402
    CatalogError,
    CatalogRow,
    CatalogSnapshot,
    build_snapshot,
    fold_name,
    open_read_only,
)
from app.pantry.stock import StockJoin, join_stock  # noqa: E402
from app.recipes.ingredients import parse_ingredient_value  # noqa: E402
from app.recipes.matcher import (  # noqa: E402
    SYNONYM_INDEX,
    MatchResult,
    resolve_ingredient,
)
from app.recipes.reader import (  # noqa: E402
    RecipeNote,
    RecipeNoteError,
    parse_recipe,
)
from app.vault.pantry import PantryError, parse_pantry  # noqa: E402

DEFAULT_VAULT: Final = Path.home() / "obsidian" / "syang"
DEFAULT_DATABASE: Final = (
    Path.home() / "projects" / "wholefoods-to-pantry" / "assets" / "pantry_items.db"
)
PANTRY_RELATIVE: Final = "Logistics/库存/Pantry.md"
RECIPES_ROOT: Final = "Hobbies/做饭/Recipes"
SCHEMA_VERSION: Final = 1

SOURCE_MATERIAL: Final = "材料"
SOURCE_SEASONING: Final = "调料"

#: The Pantry Category families a recipe can use. `1.1` covers `1.1c`/`1.1d`/
#: `1.1f`, `1.2` covers every frozen sub-code, `2` is shelf-stable grocery and
#: `3` is bakery. Family `4` is snacks, `5` drinks, `6` household (retired) and
#: `skip` non-food; none of those belongs in a "what can I cook" gap report.
COOKING_FAMILIES: Final[frozenset[str]] = frozenset({"1.1", "1.2", "2", "3"})

#: Non-cooking families, in the output's own words. A requested `--item-ids`
#: row outside the cooking families is reported, never silently dropped: the
#: caller asked about *this* id.
EXCLUDED_FAMILY_LABELS: Final[dict[str, str]] = {
    "4": "snack",
    "5": "drink",
    "6": "household",
    "skip": "non-food",
}

#: The relations that mean a row's name actually overlaps the ingredient's.
#: `near` is deliberately absent: it is a Levenshtein fallback over all CJK
#: names and produces `香菇 → Orri 蜜橘`-class noise. The ladder's own audit
#: (`token_contains`, `synonym_*`, `basename_prefix`) is the usable evidence.
OVERLAP_RELATIONS: Final[frozenset[str]] = frozenset(
    {
        "exact_name",
        "variant_alias",
        "basename_prefix",
        "normalized_exact",
        "token_contains",
        "synonym_exact",
        "synonym_token",
        "fuzzy_normalized",
        "whole_segment",
        "contains",
    }
)

#: Non-food families never appear as alias candidates. A synonym entry asserts
#: "these names are the same food", and `skip`/`6` are supplements, medications
#: and household goods — a row the ladder refuses on category alone is not an
#: alias target. They stay in the catalog's candidate universe (the app refuses
#: them at match time); this list only keeps them out of the triage evidence.
NON_FOOD_FAMILIES: Final[frozenset[str]] = frozenset({"6", "skip"})

#: Strongest relation first. A group that saw one row through two recipes keeps
#: the stronger relation, so the display does not depend on recipe order.
_RELATION_RANK: Final[dict[str, int]] = {
    "normalized_exact": 0,
    "exact_name": 0,
    "variant_alias": 0,
    "whole_segment": 0,
    "basename_prefix": 1,
    "synonym_exact": 1,
    "token_contains": 2,
    "synonym_token": 2,
    "contains": 2,
    "fuzzy_normalized": 3,
}

#: Markdown shows a bounded candidate list; `--json` carries every row.
_MARKDOWN_CANDIDATES: Final = 4


class AuditError(RuntimeError):
    """A source could not be read. Fail closed; never report an empty corpus."""


class UnknownRecipe(LookupError):
    """`--recipe` named a note this vault does not hold."""


@dataclass(frozen=True)
class RawRow:
    """One `items` row as stored, including `area`-excluded rows.

    `build_snapshot()` drops area rows from the candidate universe; `--item-ids`
    must still be able to say "this id exists, but it is excluded because it is
    Shampoo" rather than reporting it as unknown.
    """

    item_id: int
    canonical_name: str
    category: str
    area: str | None


@dataclass(frozen=True)
class Candidate:
    """One catalog row that name-overlaps an unresolved ingredient."""

    item_id: int
    canonical_name: str
    category: str
    family: str
    relation: str
    rejected_by: tuple[str, ...]
    distance: int | None
    in_stock: bool


@dataclass(frozen=True)
class UnresolvedGroup:
    """Every slot that reduces to one parsed name, and what might fill it."""

    name: str
    source: str
    recipes: tuple[str, ...]
    slots: int
    raw_values: tuple[str, ...]
    unparseable: bool
    misfiled_staple: bool
    existing_alias: str | None
    candidates: tuple[Candidate, ...]


@dataclass(frozen=True)
class ItemAudit:
    """One requested `--item-ids` row and every link the audit can see."""

    item_id: int
    status: str
    canonical_name: str | None
    category: str | None
    family: str | None
    area: str | None
    in_stock: bool
    recipes: tuple[str, ...]
    candidate_for: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Report:
    """The whole audit, rendered by one of two presentation layers."""

    vault: Path
    database: Path
    pantry: Path
    mode: str
    selected_recipe: str | None
    recipe_count: int
    recipe_count_with_slots: int
    skipped_recipes: tuple[str, ...]
    empty_recipes: tuple[str, ...]
    material_slots: int
    material_linked: int
    seasoning_slots: int
    seasoning_linked: int
    seasoning_staples: int
    catalog_rows: int
    candidate_rows: int
    excluded_rows: int
    stock_lines: int
    stock_ids: int
    unresolved: tuple[UnresolvedGroup, ...]
    orphan_stock: tuple[CatalogRow, ...]
    items: tuple[ItemAudit, ...]
    unknown_ids: tuple[int, ...]

    @property
    def unresolved_material(self) -> tuple[UnresolvedGroup, ...]:
        return tuple(group for group in self.unresolved if group.source == SOURCE_MATERIAL)

    @property
    def unresolved_seasoning(self) -> tuple[UnresolvedGroup, ...]:
        return tuple(group for group in self.unresolved if group.source == SOURCE_SEASONING)


@dataclass
class _Group:
    """Mutable accumulator for one `(source, name)` across recipes."""

    name: str
    source: str
    recipes: set[str] = field(default_factory=set)
    slots: int = 0
    raw_values: set[str] = field(default_factory=set)
    unparseable: bool = False
    misfiled_staple: bool = False
    candidates: dict[int, Candidate] = field(default_factory=dict)


def _parse_item_ids(value: str) -> tuple[int, ...]:
    """`250, 251,,253` -> `(250, 251, 253)`, preserving order and rejecting junk."""
    ids: list[int] = []
    seen: set[int] = set()
    for token in value.replace(",", " ").split():
        try:
            item_id = int(token)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"not an integer: {token!r}") from exc
        if item_id <= 0:
            raise argparse.ArgumentTypeError(f"ids must be positive: {item_id}")
        if item_id not in seen:
            seen.add(item_id)
            ids.append(item_id)
    if not ids:
        raise argparse.ArgumentTypeError("at least one id is required")
    return tuple(ids)


def _catalog(database: Path) -> tuple[CatalogSnapshot, dict[int, RawRow]]:
    """Read the producer's `items` table through SQLite's read-only URI."""
    try:
        connection = open_read_only(database)
    except sqlite3.Error as exc:
        raise AuditError(f"cannot open the pantry catalog at {database}: {exc}") from exc
    try:
        records = connection.execute(
            "SELECT id, canonical_name, category, variants, area FROM items ORDER BY id"
        ).fetchall()
    except sqlite3.Error as exc:
        raise AuditError(f"cannot read the pantry catalog at {database}: {exc}") from exc
    finally:
        connection.close()
    try:
        snapshot = build_snapshot(records)
    except CatalogError as exc:
        raise AuditError(f"invalid pantry catalog at {database}: {exc}") from exc
    raw = {
        int(record[0]): RawRow(
            item_id=int(record[0]),
            canonical_name=str(record[1]),
            category=str(record[2]),
            area=None if record[4] is None else str(record[4]),
        )
        for record in records
    }
    return snapshot, raw


def _pantry(vault: Path, pantry: Path | None) -> tuple[Path, Any]:
    """Parse the live Pantry note; a missing or unparseable note is fatal."""
    resolved = (vault / PANTRY_RELATIVE) if pantry is None else pantry
    resolved = resolved.expanduser().resolve()
    try:
        source = resolved.read_bytes()
    except OSError as exc:
        raise AuditError(f"cannot read Pantry.md at {resolved}: {exc}") from exc
    try:
        snapshot = parse_pantry(source)
    except PantryError as exc:
        raise AuditError(f"cannot parse Pantry.md at {resolved}: {exc}") from exc
    return resolved, snapshot


def _scan_recipes(
    vault: Path,
) -> tuple[list[RecipeNote], tuple[str, ...], tuple[str, ...]]:
    """Every direct `.md` child under the recipes root, in filename order.

    Mirrors `RecipeIndex`'s scan rules without constructing `Settings`: a direct
    `.md` child only, no dot-prefixed or symlinked entries, and the folder's own
    `Recipes.md` index skipped. A malformed note is counted and named rather than
    dropped silently: an audit that never saw a recipe must not look like a
    recipe with no gaps. A note with no `材料`/`调料` slots is reported as empty
    rather than skipped, because the folder is the server-owned recipes root and
    an empty stub is a recipe the inventory already counts (the app counts 54
    here where a slots-only scan would count 32).
    """
    root = vault / RECIPES_ROOT
    if not root.is_dir():
        raise AuditError(f"missing recipes root: {root}")
    index_name = f"{root.name}.md"
    notes: list[RecipeNote] = []
    skipped: list[str] = []
    empty: list[str] = []
    try:
        entries = sorted(os.scandir(root), key=lambda entry: entry.name)
    except OSError as exc:
        raise AuditError(f"cannot read recipes root {root}: {exc}") from exc
    for entry in entries:
        name = entry.name
        if name.startswith(".") or not name.lower().endswith(".md") or name == index_name:
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
        except OSError:
            continue
        path = Path(entry.path)
        try:
            note = parse_recipe(
                path.read_bytes(),
                note_name=name[: -len(".md")],
                note_path=path.relative_to(vault).as_posix(),
            )
        except (OSError, RecipeNoteError):
            skipped.append(name[: -len(".md")])
            continue
        if not note.ingredients and not note.seasonings:
            empty.append(note.note_name)
        notes.append(note)
    return notes, tuple(skipped), tuple(empty)


def _select_recipe(notes: list[RecipeNote], wanted: str) -> RecipeNote:
    """One note by exact basename, then case-insensitively, else a usage error."""
    for note in notes:
        if note.note_name == wanted:
            return note
    folded = wanted.casefold()
    for note in notes:
        if note.note_name.casefold() == folded:
            return note
    close = difflib.get_close_matches(
        wanted, [note.note_name for note in notes], n=3, cutoff=0.4
    )
    hint = f"; did you mean {', '.join(close)}?" if close else ""
    raise UnknownRecipe(f"no recipe named {wanted!r}{hint}")


def _candidate(result: MatchResult, in_stock: frozenset[int]) -> dict[int, Candidate]:
    """Merge the ladder's audit and its near misses into one evidence map.

    The audit wins where both name a row: it carries `rejected_by`, which is the
    only field that says *why* the ladder declined a row with the right text.
    Near misses fill in rows the audit never scanned (the `contains`/segment
    relation is computed over every basename) and their `relation` is the more
    direct statement of how the strings overlap.
    """
    merged: dict[int, Candidate] = {}
    for row in result.candidates:
        if row.relation not in OVERLAP_RELATIONS or row.family in NON_FOOD_FAMILIES:
            continue
        merged[row.pantry_item_id] = Candidate(
            item_id=row.pantry_item_id,
            canonical_name=row.canonical_name,
            category=row.pantry_category,
            family=row.family,
            relation=row.relation,
            rejected_by=row.rejected_by,
            distance=None,
            in_stock=row.pantry_item_id in in_stock,
        )
    for miss in result.near_misses:
        if (
            miss.relation not in OVERLAP_RELATIONS
            or miss.pantry_item_id in merged
            or miss.family in NON_FOOD_FAMILIES
        ):
            continue
        merged[miss.pantry_item_id] = Candidate(
            item_id=miss.pantry_item_id,
            canonical_name=miss.canonical_name,
            category=miss.pantry_category,
            family=miss.family,
            relation=miss.relation,
            rejected_by=(),
            distance=miss.distance,
            in_stock=miss.pantry_item_id in in_stock,
        )
    return merged


def _better(left: Candidate, right: Candidate) -> Candidate:
    """The stronger relation; a tie keeps the first, so scan order decides.

    A tie is a real case: two recipes can reach the same row through the same
    relation. Keeping the first is deterministic because the note scan is
    sorted by filename and the frontmatter entries keep their written order.
    """
    left_rank = _RELATION_RANK.get(left.relation, 99)
    right_rank = _RELATION_RANK.get(right.relation, 99)
    return right if right_rank < left_rank else left


def _existing_alias(name: str, unparseable: bool) -> str | None:
    """The canonical name of the synonym class `name` belongs to, if any.

    `fold_name()` and not raw equality: the lexicon index is NFKC + trim +
    casefolded, so `Focaccia` and `focaccia` are one entry and a raw dict lookup
    would call the capitalized spelling a new name.
    """
    if unparseable:
        return None
    entry = SYNONYM_INDEX.get(fold_name(name))
    return None if entry is None else entry.canonical


def build_report(
    *,
    vault: Path = DEFAULT_VAULT,
    database: Path = DEFAULT_DATABASE,
    pantry: Path | None = None,
    item_ids: tuple[int, ...] | None = None,
    recipe: str | None = None,
) -> Report:
    """Read the three sources and assemble the audit. No writes of any kind."""
    vault = vault.expanduser().resolve()
    database = database.expanduser().resolve()
    if not vault.is_dir():
        raise AuditError(f"missing vault: {vault}")
    if not database.is_file():
        raise AuditError(f"missing pantry catalog: {database}")
    pantry_path, pantry_snapshot = _pantry(vault, pantry)
    catalog, raw_rows = _catalog(database)
    notes, skipped, empty = _scan_recipes(vault)

    selected: RecipeNote | None = None
    if recipe is not None:
        selected = _select_recipe(notes, recipe)
        notes = [selected]
        empty = ()

    join: StockJoin = join_stock(catalog, pantry_snapshot.sections)
    in_stock = join.in_stock_ids

    linked_ids: set[int] = set()
    linked_recipes: dict[int, set[str]] = {}
    groups: dict[tuple[str, str], _Group] = {}
    candidate_groups: dict[int, set[tuple[str, str]]] = {}
    material_slots = material_linked = 0
    seasoning_slots = seasoning_linked = seasoning_staples = 0

    for note in notes:
        for source, entries in (
            (SOURCE_MATERIAL, note.ingredients),
            (SOURCE_SEASONING, note.seasonings),
        ):
            for entry in entries:
                parsed = parse_ingredient_value(entry.raw)
                result = resolve_ingredient(parsed, join, catalog, source=source)
                if source == SOURCE_MATERIAL:
                    material_slots += 1
                    if result.pantry_item_id is not None:
                        material_linked += 1
                else:
                    seasoning_slots += 1
                    if result.match_method == "staples":
                        seasoning_staples += 1
                    elif result.pantry_item_id is not None:
                        seasoning_linked += 1

                for linked_id in (*result.candidate_ids, result.pantry_item_id):
                    if linked_id is None:
                        continue
                    linked_ids.add(linked_id)
                    linked_recipes.setdefault(linked_id, set()).add(note.note_name)

                missing = result.match_method == "unparseable" or (
                    result.pantry_item_id is None and result.match_method != "staples"
                )
                if not missing:
                    continue
                name = result.parsed_name or entry.raw
                key = (source, name)
                group = groups.get(key)
                if group is None:
                    group = _Group(name=name, source=source)
                    groups[key] = group
                group.recipes.add(note.note_name)
                group.slots += 1
                group.raw_values.add(entry.raw)
                group.unparseable = group.unparseable or result.match_method == "unparseable"
                group.misfiled_staple = group.misfiled_staple or result.misfiled_staple
                for item_id, candidate in _candidate(result, in_stock).items():
                    existing = group.candidates.get(item_id)
                    group.candidates[item_id] = (
                        candidate if existing is None else _better(existing, candidate)
                    )
                    candidate_groups.setdefault(item_id, set()).add(key)

    unresolved = tuple(
        UnresolvedGroup(
            name=group.name,
            source=group.source,
            recipes=tuple(sorted(group.recipes)),
            slots=group.slots,
            raw_values=tuple(sorted(group.raw_values)),
            unparseable=group.unparseable,
            misfiled_staple=group.misfiled_staple,
            existing_alias=_existing_alias(group.name, group.unparseable),
            candidates=tuple(
                sorted(
                    group.candidates.values(),
                    key=lambda candidate: (
                        _RELATION_RANK.get(candidate.relation, 99),
                        candidate.item_id,
                    ),
                )
            ),
        )
        for group in sorted(
            groups.values(),
            key=lambda group: (-len(group.recipes), group.source, group.name),
        )
    )

    requested = set(item_ids or ())
    orphan_stock = tuple(
        row
        for row in sorted(catalog.rows, key=lambda row: -row.id)
        if row.id in in_stock
        and row.family in COOKING_FAMILIES
        and row.id not in linked_ids
        and (not requested or row.id in requested)
    )
    if selected is not None:
        # One recipe's unresolved slots are the recipe-mode question; an orphan
        # list over the whole catalog would be a second, unrelated audit.
        orphan_stock = ()

    items: list[ItemAudit] = []
    unknown_ids: list[int] = []
    if item_ids is not None:
        for item_id in item_ids:
            raw = raw_rows.get(item_id)
            row = catalog.by_id.get(item_id)
            if raw is None:
                unknown_ids.append(item_id)
                items.append(
                    ItemAudit(
                        item_id=item_id,
                        status="unknown",
                        canonical_name=None,
                        category=None,
                        family=None,
                        area=None,
                        in_stock=False,
                        recipes=(),
                        candidate_for=(),
                    )
                )
                continue
            status = _item_status(
                raw,
                row,
                item_id in in_stock,
                linked_recipes.get(item_id, set()),
                bool(candidate_groups.get(item_id)),
            )
            items.append(
                ItemAudit(
                    item_id=item_id,
                    status=status,
                    canonical_name=raw.canonical_name,
                    category=raw.category,
                    family=row.family if row is not None else None,
                    area=raw.area,
                    in_stock=item_id in in_stock,
                    recipes=tuple(sorted(linked_recipes.get(item_id, set()))),
                    candidate_for=tuple(
                        sorted(
                            (groups[key].name, groups[key].source)
                            for key in candidate_groups.get(item_id, set())
                        )
                    ),
                )
            )

    if item_ids is not None:
        requested_keys = {
            key
            for item_id in item_ids
            for key in candidate_groups.get(item_id, set())
        }
        unresolved = tuple(group for group in unresolved if _key(group) in requested_keys)

    mode = "item" if item_ids is not None else ("recipe" if selected else "audit")
    return Report(
        vault=vault,
        database=database,
        pantry=pantry_path,
        mode=mode,
        selected_recipe=selected.note_name if selected else None,
        recipe_count=len(notes),
        recipe_count_with_slots=sum(
            1 for note in notes if note.ingredients or note.seasonings
        ),
        skipped_recipes=skipped,
        empty_recipes=empty,
        material_slots=material_slots,
        material_linked=material_linked,
        seasoning_slots=seasoning_slots,
        seasoning_linked=seasoning_linked,
        seasoning_staples=seasoning_staples,
        catalog_rows=catalog.total_row_count,
        candidate_rows=len(catalog.rows),
        excluded_rows=catalog.excluded_row_count,
        stock_lines=join.line_count,
        stock_ids=len(in_stock),
        unresolved=unresolved,
        orphan_stock=orphan_stock,
        items=tuple(items),
        unknown_ids=tuple(unknown_ids),
    )


def _key(group: UnresolvedGroup) -> tuple[str, str]:
    return (group.source, group.name)


def _item_status(
    raw: RawRow,
    row: CatalogRow | None,
    in_stock: bool,
    linked: set[str],
    candidate_for: bool,
) -> str:
    """One status word, in precedence order. See the module docstring."""
    if raw.area is not None:
        return "area-excluded"
    if row is None:  # an area-less row build_snapshot refused would be a bug
        return "catalog-invalid"
    if row.family in EXCLUDED_FAMILY_LABELS:
        return EXCLUDED_FAMILY_LABELS[row.family]
    if linked:
        return "linked"
    if candidate_for:
        return "candidate"
    if row.family not in COOKING_FAMILIES:
        return "other"
    return "unlinked" if in_stock else "unlinked-not-in-stock"


# --- Markdown -----------------------------------------------------------------


def _recipe_list(names: tuple[str, ...], limit: int = 6) -> str:
    if len(names) <= limit:
        return ", ".join(names)
    shown = ", ".join(names[:limit])
    return f"{shown}, +{len(names) - limit} more"


def _group_line(group: UnresolvedGroup) -> list[str]:
    count = f"{len(group.recipes)} recipe" + ("" if len(group.recipes) == 1 else "s")
    if group.slots != len(group.recipes):
        count += f" / {group.slots} slots"
    lines = [f"- **{group.name}** ×{count} — {_recipe_list(group.recipes)}"]
    if group.unparseable:
        lines.append(
            f"  - unparseable value `{group.raw_values[0]}` — fix the recipe "
            "frontmatter, not the lexicon"
        )
        return lines
    if group.existing_alias:
        line = f"  - alias `{group.existing_alias}` already exists"
        if group.candidates:
            line += "; candidates below are rows the entry's guards refuse"
        else:
            line += "; no catalog row matches it (purchase gap, not an alias gap)"
        lines.append(line)
    elif not group.candidates:
        lines.append("  - no plausible catalog candidate")
    if group.candidates:
        shown = group.candidates[:_MARKDOWN_CANDIDATES]
        rendered = "; ".join(
            f"#{candidate.item_id} {candidate.canonical_name} "
            f"[{candidate.relation} · {candidate.category}"
            f"{' · in stock' if candidate.in_stock else ''}]"
            for candidate in shown
        )
        more = (
            f"; +{len(group.candidates) - len(shown)} more"
            if len(group.candidates) > len(shown)
            else ""
        )
        lines.append(f"  - candidates: {rendered}{more}")
    if group.misfiled_staple:
        lines.append(
            f"  - ⚠ `{group.name}` is a staple word listed under 材料 — probably "
            "misfiled (belongs in 调料)"
        )
    return lines


def _unresolved_section(report: Report, heading: str) -> list[str]:
    lines = [heading, ""]
    material = report.unresolved_material
    seasoning = report.unresolved_seasoning
    if not report.unresolved:
        return [heading, "", "_none_", ""]
    material_slots = sum(group.slots for group in material)
    seasoning_slots = sum(group.slots for group in seasoning)
    lines.append(
        f"_{len(material)} 材料 names / {material_slots} slots · "
        f"{len(seasoning)} 调料 names / {seasoning_slots} slots_"
    )
    lines.append("")
    for label, groups in (("材料", material), ("调料", seasoning)):
        if not groups:
            continue
        lines.append(f"### {label}")
        lines.append("")
        for group in groups:
            lines.extend(_group_line(group))
        lines.append("")
    return lines


def render_markdown(report: Report) -> str:
    """The compact default view. JSON is `render_json`."""
    lines = ["# Ingredient link audit (read-only)", ""]
    if report.mode == "recipe":
        lines.append(f"Recipe: **{report.selected_recipe}**")
    else:
        composition = ""
        if report.empty_recipes:
            composition = (
                f" ({report.recipe_count_with_slots} with ingredient slots · "
                f"{len(report.empty_recipes)} empty)"
            )
        skipped = (
            f" · {len(report.skipped_recipes)} skipped"
            if report.skipped_recipes
            else ""
        )
        lines.append(
            f"Recipes: **{report.recipe_count}**{composition}{skipped}"
            + f" · 材料 {report.material_slots} slots ({report.material_linked} linked)"
            + f" · 调料 {report.seasoning_slots} slots ({report.seasoning_linked} linked,"
            + f" {report.seasoning_staples} staples)"
        )
    lines.append(
        f"Catalog: {report.catalog_rows} rows / {report.candidate_rows} candidates "
        f"({report.excluded_rows} area-excluded) · `{report.database}`"
    )
    lines.append(
        f"Stock: {report.stock_lines} lines / {report.stock_ids} joined ids · "
        f"`{report.pantry}`"
    )
    lines.append(f"Vault: `{report.vault}`")
    if report.skipped_recipes:
        lines.append(
            "Skipped (unreadable): " + ", ".join(report.skipped_recipes)
        )
    lines.append("")

    if report.mode == "item":
        lines.extend(_item_section(report))
        lines.extend(_unresolved_section(report, "## 2. Unresolved slots these items could fill"))
        lines.extend(_orphan_section(report, "## 3. Requested items with no recipe link"))
        return "\n".join(lines).rstrip() + "\n"

    if report.mode == "recipe":
        lines.extend(
            _unresolved_section(
                report, f"## 1. Unresolved slots in `{report.selected_recipe}`"
            )
        )
        return "\n".join(lines).rstrip() + "\n"

    lines.extend(_unresolved_section(report, "## 1. Unresolved recipe slots"))
    lines.extend(_orphan_section(report, "## 2. In-stock cooking items no recipe names"))
    return "\n".join(lines).rstrip() + "\n"


def _item_section(report: Report) -> list[str]:
    lines = [f"## 1. Requested catalog items — {len(report.items)}", ""]
    for item in report.items:
        if item.status == "unknown":
            lines.append(f"- **#{item.item_id}** — not found in `items`")
            continue
        family = f" (family {item.family})" if item.family else ""
        lines.append(
            f"- **#{item.item_id} {item.canonical_name}** — {item.category}{family} · "
            + ("in stock" if item.in_stock else "not in stock")
        )
        if item.area is not None:
            lines.append(f"  - area-excluded (`{item.area}`): not a candidate row")
        elif item.status in {"snack", "drink", "household", "non-food"}:
            lines.append(f"  - {item.status}: excluded from the cooking audit")
        elif item.status == "linked":
            lines.append(f"  - linked by: {_recipe_list(item.recipes)}")
        elif item.candidate_for:
            rendered = "; ".join(f"{name} ({source})" for name, source in item.candidate_for)
            lines.append(f"  - candidate for unresolved slots: {rendered}")
        elif item.status == "unlinked-not-in-stock":
            lines.append("  - no recipe link; not in stock, so nothing to act on")
        else:
            lines.append(
                "  - unlinked: no recipe names it and no unresolved slot is a "
                "plausible candidate"
            )
    lines.append("")
    return lines


def _orphan_section(report: Report, heading: str) -> list[str]:
    if not report.orphan_stock:
        return [heading, "", "_none_", ""]
    lines = [f"{heading} — {len(report.orphan_stock)}", ""]
    for row in report.orphan_stock:
        lines.append(f"- #{row.id} {row.canonical_name} ({row.category})")
    lines.append("")
    return lines


# --- JSON ---------------------------------------------------------------------


def _candidate_payload(candidate: Candidate) -> dict[str, Any]:
    return {
        "pantryItemId": candidate.item_id,
        "canonicalName": candidate.canonical_name,
        "category": candidate.category,
        "family": candidate.family,
        "relation": candidate.relation,
        "rejectedBy": list(candidate.rejected_by),
        "distance": candidate.distance,
        "inStock": candidate.in_stock,
    }


def render_json(report: Report) -> str:
    """The structured form, camel-cased to match the app's API vocabulary."""
    payload: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "mode": report.mode,
        "selectedRecipe": report.selected_recipe,
        "sources": {
            "vault": str(report.vault),
            "database": str(report.database),
            "pantry": str(report.pantry),
        },
        "recipes": {
            "count": report.recipe_count,
            "withSlots": report.recipe_count_with_slots,
            "empty": len(report.empty_recipes),
            "emptyNames": list(report.empty_recipes),
            "skipped": list(report.skipped_recipes),
            "materialSlots": report.material_slots,
            "materialLinked": report.material_linked,
            "seasoningSlots": report.seasoning_slots,
            "seasoningLinked": report.seasoning_linked,
            "seasoningStaples": report.seasoning_staples,
        },
        "catalog": {
            "rows": report.catalog_rows,
            "candidates": report.candidate_rows,
            "areaExcluded": report.excluded_rows,
        },
        "stock": {"lines": report.stock_lines, "joinedIds": report.stock_ids},
        "unresolved": [
            {
                "name": group.name,
                "source": group.source,
                "recipes": list(group.recipes),
                "recipeCount": len(group.recipes),
                "slots": group.slots,
                "rawValues": list(group.raw_values),
                "unparseable": group.unparseable,
                "misfiledStaple": group.misfiled_staple,
                "existingAlias": group.existing_alias,
                "candidates": [
                    _candidate_payload(candidate) for candidate in group.candidates
                ],
            }
            for group in report.unresolved
        ],
        "orphanStock": [
            {
                "pantryItemId": row.id,
                "canonicalName": row.canonical_name,
                "category": row.category,
                "family": row.family,
            }
            for row in report.orphan_stock
        ],
        "items": [
            {
                "pantryItemId": item.item_id,
                "status": item.status,
                "canonicalName": item.canonical_name,
                "category": item.category,
                "family": item.family,
                "area": item.area,
                "inStock": item.in_stock,
                "recipes": list(item.recipes),
                "candidateFor": [
                    {"name": name, "source": source}
                    for name, source in item.candidate_for
                ],
            }
            for item in report.items
        ],
        "unknownIds": list(report.unknown_ids),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


# --- CLI ----------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only audit of recipe→catalog ingredient links. Writes nothing; "
            "findings exit 0, an unreadable source exits 1, bad usage exits 2."
        )
    )
    parser.add_argument(
        "--vault",
        type=Path,
        default=DEFAULT_VAULT,
        help=f"Obsidian vault root (default: {DEFAULT_VAULT})",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"pantry_items.db, opened read-only (default: {DEFAULT_DATABASE})",
    )
    parser.add_argument(
        "--pantry",
        type=Path,
        default=None,
        help=f"Pantry note (default: <vault>/{PANTRY_RELATIVE})",
    )
    parser.add_argument(
        "--json", action="store_true", help="structured JSON instead of Markdown"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--item-ids",
        type=_parse_item_ids,
        default=None,
        metavar="ID[,ID…]",
        help="post-ingest mode: inspect these catalog ids",
    )
    mode.add_argument(
        "--recipe",
        default=None,
        metavar="NAME",
        help="post-add/edit mode: inspect this one recipe note",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        report = build_report(
            vault=args.vault,
            database=args.db,
            pantry=args.pantry,
            item_ids=args.item_ids,
            recipe=args.recipe,
        )
    except UnknownRecipe as exc:
        print(f"audit_unmatched: {exc}", file=sys.stderr)
        return 2
    except AuditError as exc:
        print(f"audit_unmatched: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(render_json(report) if args.json else render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
