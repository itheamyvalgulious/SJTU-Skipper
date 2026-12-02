from __future__ import annotations

from pathlib import Path

from plugins.learning.store import LearningStore


def test_learning_store_upsert_and_update_value(tmp_path: Path) -> None:
    store = LearningStore(tmp_path / "learning.db")
    created = store.upsert(["仿射簇", "affine variety"], "unknown")
    assert created["ok"]
    found = store.search(["仿射簇"])
    assert found[0]["value"] == "unknown"
    assert store.update_value(found[0]["id"], "understand")
    assert store.search(["仿射簇"])[0]["label"] == "肯定能看懂"
    replaced = store.upsert(
        ["different"], "proficient", mode="replace", entry_id=found[0]["id"]
    )
    assert replaced["ok"]
    rows = store.search(["仿射簇"])
    assert len(rows) == 1
    assert rows[0]["value"] == "proficient"
    assert store.upsert(["x"], "unknown", mode="replace")["ok"] is False
