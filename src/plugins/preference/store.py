from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from uuid import uuid4


class Scope(StrEnum):
    ASK = "ask"
    NOTES = "notes"
    TEACHING = "teaching"


class Operation(StrEnum):
    ADD = "add"
    UPDATE = "update"
    REMOVE = "remove"


@dataclass(frozen=True, slots=True)
class Preference:
    text: str
    scopes: frozenset[Scope]

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("请输入偏好正文．")
        if not self.scopes:
            raise ValueError("请选择适用范围．")

    def encode(self) -> str:
        return json.dumps([self.text, sorted(self.scopes)], ensure_ascii=False)

    @classmethod
    def decode(cls, value: str) -> Preference:
        text, scopes = json.loads(value)
        return cls(text, frozenset(map(Scope, scopes)))


@dataclass(frozen=True, slots=True)
class Suggestion:
    id: str
    before: Preference | None
    after: Preference | None


class PreferenceStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS preferences (
                    id TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS suggestions (
                    id TEXT PRIMARY KEY,
                    target TEXT NOT NULL,
                    before TEXT,
                    after TEXT
                );
                """)

    @contextmanager
    def _connection(self, *, write: bool = False):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn

    def items(self) -> list[tuple[str, Preference]]:
        with self._connection() as conn:
            return [
                (key, Preference.decode(value))
                for key, value in conn.execute(
                    "SELECT id, value FROM preferences ORDER BY rowid"
                )
            ]

    def suggestions(self) -> list[Suggestion]:
        with self._connection() as conn:
            return [
                Suggestion(
                    key,
                    Preference.decode(before) if before is not None else None,
                    Preference.decode(after) if after is not None else None,
                )
                for key, before, after in conn.execute(
                    "SELECT id, before, after FROM suggestions ORDER BY rowid"
                )
            ]

    def save(self, value: Preference, key: str = "") -> None:
        with self._connection(write=True) as conn:
            if key:
                result = conn.execute(
                    "UPDATE preferences SET value = ? WHERE id = ?",
                    (value.encode(), key),
                )
                if not result.rowcount:
                    raise ValueError("偏好已删除．")
            else:
                conn.execute(
                    "INSERT INTO preferences VALUES (?, ?)",
                    (uuid4().hex, value.encode()),
                )

    def remove(self, key: str) -> None:
        with self._connection(write=True) as conn:
            if not conn.execute(
                "DELETE FROM preferences WHERE id = ?", (key,)
            ).rowcount:
                raise ValueError("偏好已删除．")

    def propose(
        self,
        operation: Operation,
        after: Preference | None,
        *,
        target: str,
        visible_scope: Scope,
    ) -> str:
        with self._connection(write=True) as conn:
            before = None
            if operation is Operation.ADD:
                target = uuid4().hex
            else:
                before = self._value(conn, target)
                if (
                    before is None
                    or visible_scope not in Preference.decode(before).scopes
                ):
                    raise ValueError("找不到该角色可见的偏好．")
            next_value = after.encode() if after is not None else None
            if before == next_value:
                raise ValueError("建议没有修改偏好．")
            key = uuid4().hex
            conn.execute(
                "INSERT INTO suggestions VALUES (?, ?, ?, ?)",
                (key, target, before, next_value),
            )
        return key

    def resolve(self, key: str, *, accept: bool) -> None:
        with self._connection(write=True) as conn:
            row = conn.execute(
                "SELECT target, before, after FROM suggestions WHERE id = ?", (key,)
            ).fetchone()
            if row is None:
                raise ValueError("该建议已处理．")
            if accept:
                target, before, after = row
                if self._value(conn, target) != before:
                    raise ValueError("偏好已修改或删除．请拒绝这条建议．")
                if after is None:
                    conn.execute("DELETE FROM preferences WHERE id = ?", (target,))
                elif before is None:
                    conn.execute(
                        "INSERT INTO preferences VALUES (?, ?)", (target, after)
                    )
                else:
                    conn.execute(
                        "UPDATE preferences SET value = ? WHERE id = ?", (after, target)
                    )
            conn.execute("DELETE FROM suggestions WHERE id = ?", (key,))

    @staticmethod
    def _value(conn: sqlite3.Connection, key: str) -> str | None:
        row = conn.execute(
            "SELECT value FROM preferences WHERE id = ?", (key,)
        ).fetchone()
        return row[0] if row is not None else None
