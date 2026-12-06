"""Hermetic tests for `scripts/audit_unmatched.py`.

Everything here is built under `tmp_path`: a real SQLite `items` table with the
producer's schema, a few recipe notes, and a `Pantry.md` with numbered sections.
No test reads `/Users/syang/obsidian/syang`, the producer's live
`pantry_items.db`, or the live `recipes.sqlite3`.

The two invariants that matter most are asserted directly rather than inferred
from behaviour:

* **The catalog projection matches the app's.** `test_catalog_snapshot_matches_
  the_app_provider` builds the snapshot through both `PantryCatalog` and the
  script's own SELECT, so a column rename in `app/pantry/catalog.py` turns this
  red instead of silently making every item look unlinked.
* **Nothing is written.** `test_every_mode_writes_no_vault_db_or_mapping_file`
  hashes the whole vault tree and the catalog before and after a full run, an
  `--item-ids` run and a `--recipe` run. The script's read-only claim is a
  behaviour, not a docstring.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.pantry.catalog import PantryCatalog

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "audit_unmatched.py"

#: Mirrors `wholefoods-to-pantry`'s `items` schema, the same shape
#: `tests/conftest.py` seeds. The five columns the audit reads are the five the
#: app's own `_SELECT_ITEMS` names.
_ITEMS_SCHEMA = """
CREATE TABLE items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name TEXT NOT NULL UNIQUE,
    category       TEXT NOT NULL,
    variants       TEXT DEFAULT '[]',
    first_seen     TEXT,
    last_seen      TEXT,
    order_count    INTEGER DEFAULT 1,
    area           TEXT,
    last_price     REAL
)
"""

_ROWS: tuple[tuple[str, str, str | None], ...] = (
    ("娃娃菜 2-2.5 磅", "1.1", None),
    ("一路发 猪血糕 冷冻 16 盎司", "1.2m", None),
    ("Wang 熟白芝麻 227 克", "1.1c", None),
    ("双娇 辣条 300 克", "4", None),
    ("Shampoo", "1.1", "Shampoo"),
    ("宛禾 土豆粉螺蛳粉 436 克", "2", None),
    ("米醋 500 毫升", "1.1c", None),
    ("Air Purifier with Basil Scent", "skip", None),
)

_RECIPES: dict[str, str] = {
    "土豆菜.md": """---
tags:
  - Recipe
材料:
  - 土豆 2个
  - 娃娃菜
调料:
  - 盐
---
# 4 步骤
""",
    "芝麻菜.md": """---
tags:
  - Recipe
材料:
  - 熟白芝麻
  - /
调料:
  - 芝麻
---
""",
    "猪血糕菜.md": """---
tags:
  - Recipe
材料:
  - 猪血糕
调料: []
---
""",
    "蒜菜.md": """---
tags:
  - Recipe
材料:
  - 蒜
调料: []
---
""",
    "香料菜.md": """---
tags:
  - Recipe
材料:
  - 香料
调料: []
---
""",
    "空菜.md": """---
tags:
  - Recipe
材料: []
调料: []
---
""",
}

_PANTRY = """---
title: Pantry
---
# 1 冰箱

- [ ] 娃娃菜 2-2.5 磅 💵 $3.49 ➕ 2026-12-01
- [ ] 一路发 猪血糕 冷冻 16 盎司 💵 $4.99 ➕ 2026-12-01

# 2 干货

- [ ] 米醋 500 毫升 💵 $2.99 ➕ 2026-12-01

# 4 零食

- [ ] 双娇 辣条 300 克 💵 $1.99 ➕ 2026-12-01
"""


@pytest.fixture(scope="module")
def module() -> Any:
    """The script, imported for its pure functions and `main()`.

    `spec_from_file_location` rather than `import scripts.audit_unmatched`:
    `scripts/` is not a package, and this is the pattern
    `tests/pantry/test_snapshot_script.py` already uses.
    """
    spec = importlib.util.spec_from_file_location("audit_unmatched", _SCRIPT)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


@pytest.fixture
def tree(tmp_path: Path) -> dict[str, Path]:
    """A tmp vault, a 7-row catalog, and a Pantry note with one of each class."""
    vault = tmp_path / "vault"
    recipes = vault / "Hobbies" / "做饭" / "Recipes"
    recipes.mkdir(parents=True)
    for name, text in _RECIPES.items():
        (recipes / name).write_text(text, encoding="utf-8")
    pantry_dir = vault / "Logistics" / "库存"
    pantry_dir.mkdir(parents=True)
    pantry = pantry_dir / "Pantry.md"
    pantry.write_text(_PANTRY, encoding="utf-8")

    database = tmp_path / "pantry_items.db"
    connection = sqlite3.connect(database)
    try:
        connection.execute(_ITEMS_SCHEMA)
        connection.executemany(
            "INSERT INTO items (canonical_name, category, variants, area)"
            " VALUES (?, ?, '[]', ?)",
            _ROWS,
        )
        connection.commit()
    finally:
        connection.close()

    return {
        "root": tmp_path,
        "vault": vault,
        "database": database,
        "pantry": pantry,
        "recipes": recipes,
    }


def _build(module: Any, tree: dict[str, Path], **kwargs: Any) -> Any:
    return module.build_report(
        vault=tree["vault"],
        database=tree["database"],
        pantry=tree["pantry"],
        **kwargs,
    )


def _run(module: Any, tree: dict[str, Path], *argv: str) -> int:
    return module.main(
        [
            "--vault",
            str(tree["vault"]),
            "--db",
            str(tree["database"]),
            "--pantry",
            str(tree["pantry"]),
            *argv,
        ]
    )


def _hash_tree(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# --- 1. The full audit --------------------------------------------------------


def test_counts_and_catalog_shape(module: Any, tree: dict[str, Path]) -> None:
    report = _build(module, tree)
    assert report.mode == "audit"
    assert report.recipe_count == 6
    assert report.recipe_count_with_slots == 5
    assert report.empty_recipes == ("空菜",)
    assert report.skipped_recipes == ()
    assert report.catalog_rows == 8
    assert report.candidate_rows == 7
    assert report.excluded_rows == 1
    assert report.stock_lines == 3  # `# 4 零食` is skipped by the Stock Join
    assert report.stock_ids == 3
    assert report.material_slots == 7
    assert report.material_linked == 3
    assert report.seasoning_slots == 2
    assert report.seasoning_linked == 1
    assert report.seasoning_staples == 1


def test_unresolved_groups_merge_recipes_and_keep_sources_apart(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree)
    keys = {(group.source, group.name) for group in report.unresolved}
    assert keys == {
        ("材料", "土豆"),
        ("材料", "/"),
        ("材料", "蒜"),
        ("材料", "香料"),
    }
    potato = next(group for group in report.unresolved if group.name == "土豆")
    assert potato.recipes == ("土豆菜",)
    assert potato.slots == 1
    assert potato.existing_alias == "Potato"
    assert [candidate.item_id for candidate in potato.candidates] == [6]


def test_candidate_carries_relation_and_guard_that_refused_it(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree)
    potato = next(group for group in report.unresolved if group.name == "土豆")
    candidate = potato.candidates[0]
    assert candidate.canonical_name == "宛禾 土豆粉螺蛳粉 436 克"
    assert candidate.category == "2"
    assert candidate.family == "2"
    assert candidate.relation == "token_contains"
    assert "segment_boundary" in candidate.rejected_by
    assert candidate.in_stock is False


def test_unparseable_slot_is_its_own_group_and_names_the_raw_value(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree)
    group = next(group for group in report.unresolved if group.name == "/")
    assert group.unparseable is True
    assert group.existing_alias is None
    assert group.raw_values == ("/",)
    assert group.recipes == ("芝麻菜",)


def test_misfiled_staple_is_flagged_not_silently_resolved(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree)
    garlic = next(group for group in report.unresolved if group.name == "蒜")
    assert garlic.misfiled_staple is True
    assert garlic.existing_alias == "Garlic"


def test_non_food_rows_are_never_alias_candidates(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree)
    spice = next(group for group in report.unresolved if group.name == "香料")
    assert spice.existing_alias == "Basil"
    assert spice.candidates == ()


def test_seasoning_staples_are_counted_and_not_reported_unresolved(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree)
    names = {group.name for group in report.unresolved}
    assert "盐" not in names  # tier 7: assumed on hand
    assert report.seasoning_staples == 1


def test_orphan_stock_excludes_snacks_area_and_linked_items(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree)
    assert [row.id for row in report.orphan_stock] == [7]
    assert report.orphan_stock[0].canonical_name == "米醋 500 毫升"
    assert report.orphan_stock[0].family == "1.1"


def test_markdown_names_the_three_sections_and_never_lists_a_snack(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(module, tree) == 0
    text = capsys.readouterr().out
    assert "## 1. Unresolved recipe slots" in text
    assert "## 2. In-stock cooking items no recipe names" in text
    assert "双娇 辣条" not in text
    assert "米醋 500 毫升" in text
    assert "unparseable value" in text


# --- 2. --item-ids ------------------------------------------------------------


def test_item_ids_classify_linked_candidate_excluded_and_unknown(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree, item_ids=(1, 2, 3, 4, 5, 6, 7, 8, 999))
    statuses = {item.item_id: item.status for item in report.items}
    assert statuses == {
        1: "linked",
        2: "linked",
        3: "linked",
        4: "snack",
        5: "area-excluded",
        6: "candidate",
        7: "unlinked",
        8: "non-food",
        999: "unknown",
    }
    assert report.unknown_ids == (999,)
    by_id = {item.item_id: item for item in report.items}
    assert by_id[1].recipes == ("土豆菜",)
    assert by_id[3].recipes == ("芝麻菜",)
    assert by_id[4].in_stock is False
    assert by_id[5].area == "Shampoo"
    assert by_id[6].candidate_for == (("土豆", "材料"),)
    assert by_id[8].candidate_for == ()


def test_item_ids_filter_both_the_unresolved_and_orphan_sections(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree, item_ids=(6, 7))
    assert [group.name for group in report.unresolved] == ["土豆"]
    assert [row.id for row in report.orphan_stock] == [7]
    rendered = module.render_markdown(report)
    assert "## 2. Unresolved slots these items could fill" in rendered
    assert "## 3. Requested items with no recipe link — 1" in rendered
    assert "#7 米醋 500 毫升" in rendered


def test_item_ids_markdown_explains_snack_and_area_exclusions(
    module: Any, tree: dict[str, Path]
) -> None:
    report = _build(module, tree, item_ids=(4, 5))
    rendered = module.render_markdown(report)
    assert "snack: excluded from the cooking audit" in rendered
    assert "area-excluded (`Shampoo`): not a candidate row" in rendered


def test_item_ids_accept_whitespace_and_reject_junk(module: Any) -> None:
    assert module._parse_item_ids(" 250, 251,,253 ") == (250, 251, 253)
    with pytest.raises(SystemExit) as excinfo:
        module.parse_args(["--item-ids", "250,nope"])
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        module.parse_args(["--item-ids", "0"])
    assert excinfo.value.code == 2


# --- 3. --recipe --------------------------------------------------------------


def test_recipe_mode_limits_the_report_to_one_note(module: Any, tree: dict[str, Path]) -> None:
    report = _build(module, tree, recipe="土豆菜")
    assert report.mode == "recipe"
    assert report.selected_recipe == "土豆菜"
    assert report.recipe_count == 1
    assert report.material_slots == 2
    assert report.material_linked == 1
    assert [group.name for group in report.unresolved] == ["土豆"]
    assert report.orphan_stock == ()


def test_recipe_mode_can_select_an_empty_note(module: Any, tree: dict[str, Path]) -> None:
    report = _build(module, tree, recipe="空菜")
    assert report.recipe_count == 1
    assert report.unresolved == ()
    rendered = module.render_markdown(report)
    assert "## 1. Unresolved slots in `空菜`" in rendered
    assert "_none_" in rendered


def test_unknown_recipe_exits_2_and_suggests_a_close_name(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(module, tree, "--recipe", "土豆茶") == 2
    error = capsys.readouterr().err
    assert "no recipe named" in error
    assert "土豆菜" in error


# --- 4. JSON ------------------------------------------------------------------


def test_json_is_structured_and_keeps_chinese_unescaped(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(module, tree, "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schemaVersion"] == 1
    assert payload["mode"] == "audit"
    assert payload["recipes"]["count"] == 6
    assert payload["recipes"]["withSlots"] == 5
    assert payload["recipes"]["empty"] == 1
    assert payload["catalog"] == {"rows": 8, "candidates": 7, "areaExcluded": 1}
    assert payload["stock"] == {"lines": 3, "joinedIds": 3}
    potato = next(group for group in payload["unresolved"] if group["name"] == "土豆")
    assert potato["existingAlias"] == "Potato"
    assert potato["candidates"][0]["pantryItemId"] == 6
    assert potato["candidates"][0]["relation"] == "token_contains"
    assert payload["orphanStock"] == [
        {
            "pantryItemId": 7,
            "canonicalName": "米醋 500 毫升",
            "category": "1.1c",
            "family": "1.1",
        }
    ]
    assert payload["unknownIds"] == []


def test_json_item_mode_carries_candidate_for(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(module, tree, "--json", "--item-ids", "6,999") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "item"
    assert payload["unknownIds"] == [999]
    item = next(entry for entry in payload["items"] if entry["pantryItemId"] == 6)
    assert item["status"] == "candidate"
    assert item["candidateFor"] == [{"name": "土豆", "source": "材料"}]
    assert [group["name"] for group in payload["unresolved"]] == ["土豆"]


# --- 5. Fail-closed sources ---------------------------------------------------


def test_missing_database_exits_1_and_creates_nothing(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tree["root"] / "missing.db"
    assert (
        module.main(
            [
                "--vault",
                str(tree["vault"]),
                "--db",
                str(missing),
                "--pantry",
                str(tree["pantry"]),
            ]
        )
        == 1
    )
    assert "missing pantry catalog" in capsys.readouterr().err
    assert not missing.exists()


def test_missing_pantry_exits_1(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tree["root"] / "no-such-Pantry.md"
    assert (
        module.main(
            [
                "--vault",
                str(tree["vault"]),
                "--db",
                str(tree["database"]),
                "--pantry",
                str(missing),
            ]
        )
        == 1
    )
    assert "cannot read Pantry.md" in capsys.readouterr().err


def test_unparseable_pantry_exits_1(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tree["root"] / "Broken.md"
    broken.write_bytes(b"\xff\xfe\x00not utf-8")
    assert (
        module.main(
            [
                "--vault",
                str(tree["vault"]),
                "--db",
                str(tree["database"]),
                "--pantry",
                str(broken),
            ]
        )
        == 1
    )
    assert "cannot parse Pantry.md" in capsys.readouterr().err


# --- 6. Read-only and app parity ---------------------------------------------


def test_every_mode_writes_no_vault_db_or_mapping_file(
    module: Any, tree: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    before = _hash_tree(tree["vault"])
    database_before = hashlib.sha256(tree["database"].read_bytes()).hexdigest()

    assert _run(module, tree) == 0
    assert _run(module, tree, "--json", "--item-ids", "1,6,999") == 0
    assert _run(module, tree, "--recipe", "土豆菜") == 0
    capsys.readouterr()

    assert _hash_tree(tree["vault"]) == before
    assert hashlib.sha256(tree["database"].read_bytes()).hexdigest() == database_before
    assert list(tree["root"].rglob("recipes.sqlite3")) == []


def test_catalog_snapshot_matches_the_app_provider(module: Any, tree: dict[str, Path]) -> None:
    snapshot, raw = module._catalog(tree["database"])
    (tree["root"] / "data").mkdir()
    settings = Settings.from_mapping(
        {
            "OBSIDIAN_VAULT_PATH": str(tree["vault"]),
            "APP_DATA_DIR": str(tree["root"] / "data"),
            "PANTRY_ITEMS_DB": str(tree["database"]),
            "PUBLIC_ORIGIN": "https://recipes.test.invalid",
            "TAILSCALE_OWNER_LOGIN": "owner@test.invalid",
        }
    )
    provider = PantryCatalog(settings)
    try:
        theirs = provider.snapshot()
    finally:
        provider.close()
    assert snapshot.rows == theirs.rows
    assert snapshot.catalog_revision == theirs.catalog_revision
    assert snapshot.total_row_count == theirs.total_row_count
    assert snapshot.excluded_row_count == theirs.excluded_row_count
    assert set(raw) == {row.id for row in snapshot.rows} | {5}
