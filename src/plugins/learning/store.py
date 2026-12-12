"""Store student learning assessments and derived vectors."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Level(StrEnum):
    UNFAMILIAR = "unfamiliar"
    IMPRESSION = "impression"
    UNDERSTAND = "understand"
    PROFICIENT = "proficient"


LEVEL_LABELS = {
    Level.UNFAMILIAR: "不了解",
    Level.IMPRESSION: "能说出用途，细节不清楚",
    Level.UNDERSTAND: "看得懂给出的推导",
    Level.PROFICIENT: "能独立运用",
}


class LearningError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Assessment:
    topic: str
    level: Level
    evidence: str


@dataclass(frozen=True, slots=True)
class Record:
    id: int
    assessment: Assessment


@dataclass(frozen=True, slots=True)
class VectorSpace:
    endpoint: str
    request_model: str
    response_model: str
    dimensions: int

    def key(self) -> tuple[str, str, str, int]:
        return self.endpoint, self.request_model, self.response_model, self.dimensions


def _assessment(row: sqlite3.Row) -> Assessment:
    return Assessment(row["topic"], Level(row["level"]), row["evidence"])


def _norm_topic(topic: str) -> str:
    return " ".join(topic.lower().split())


class LearningStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._index_generation = 0

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            try:
                conn.executescript("""
                    PRAGMA foreign_keys = ON;
                    DROP TABLE IF EXISTS suggestions;
                    CREATE TABLE IF NOT EXISTS assessments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        topic TEXT NOT NULL,
                        level TEXT NOT NULL,
                        evidence TEXT NOT NULL,
                        revision INTEGER NOT NULL DEFAULT 1
                    );
                    CREATE TABLE IF NOT EXISTS vectors (
                        record_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
                        endpoint TEXT NOT NULL,
                        request_model TEXT NOT NULL,
                        response_model TEXT NOT NULL,
                        dimensions INTEGER NOT NULL,
                        data BLOB NOT NULL,
                        PRIMARY KEY (record_id, endpoint, request_model, response_model, dimensions)
                    ) WITHOUT ROWID;
                    """)
            except sqlite3.Error:
                conn.close()
                raise
            self._conn = conn
        return self._conn

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connection()
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @staticmethod
    def _find(conn: sqlite3.Connection, record_id: int) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM assessments WHERE id = ?", (record_id,)
        ).fetchone()
        if row is None:
            raise LearningError("学情记录已删除．")
        return row

    @staticmethod
    def _insert(conn: sqlite3.Connection, assessment: Assessment) -> int:
        return int(
            conn.execute(
                "INSERT INTO assessments (topic, level, evidence) VALUES (?, ?, ?)",
                (
                    assessment.topic.strip(),
                    assessment.level,
                    assessment.evidence.strip(),
                ),
            ).lastrowid
        )

    @staticmethod
    def _update(
        conn: sqlite3.Connection, row: sqlite3.Row, assessment: Assessment
    ) -> None:
        cleaned = Assessment(
            assessment.topic.strip(),
            assessment.level,
            assessment.evidence.strip(),
        )
        if _assessment(row) == cleaned:
            return
        conn.execute(
            """UPDATE assessments SET topic = ?, level = ?, evidence = ?,
               revision = revision + 1 WHERE id = ?""",
            (cleaned.topic, cleaned.level, cleaned.evidence, row["id"]),
        )
        if row["topic"] != cleaned.topic:
            conn.execute("DELETE FROM vectors WHERE record_id = ?", (row["id"],))

    def create(self, assessment: Assessment) -> int:
        with self._write() as conn:
            return self._insert(conn, assessment)

    def update(self, record_id: int, assessment: Assessment) -> None:
        with self._write() as conn:
            self._update(conn, self._find(conn, record_id), assessment)

    def upsert(
        self, assessment: Assessment, *, record_id: int | None = None
    ) -> tuple[int, bool]:
        """Directly insert or update an assessment without manual confirmation.

        When ``record_id`` is given, updates that exact row. Otherwise merges
        into an existing row whose normalized topic matches, or inserts a new row.
        Returns ``(record_id, created)``.
        """
        with self._write() as conn:
            if record_id is not None:
                row = self._find(conn, record_id)
                self._update(conn, row, assessment)
                return int(row["id"]), False
            target_norm = _norm_topic(assessment.topic)
            for row in conn.execute("SELECT * FROM assessments ORDER BY id"):
                if _norm_topic(row["topic"]) == target_norm:
                    self._update(conn, row, assessment)
                    return int(row["id"]), False
            return self._insert(conn, assessment), True

    def remove(self, record_id: int) -> None:
        with self._write() as conn:
            if not conn.execute(
                "DELETE FROM assessments WHERE id = ?", (record_id,)
            ).rowcount:
                raise LearningError("学情记录已删除．")

    def _records(self) -> list[Record]:
        return [
            Record(row["id"], _assessment(row))
            for row in self._connection().execute(
                "SELECT * FROM assessments ORDER BY id"
            )
        ]

    def records(self) -> list[Record]:
        with self._lock:
            return self._records()

    def begin_search(self) -> int | None:
        with self._lock:
            if (
                self._connection()
                .execute("SELECT 1 FROM assessments LIMIT 1")
                .fetchone()
            ):
                return self._index_generation
            return None

    def _check_generation(self, generation: int) -> None:
        if generation != self._index_generation:
            raise LearningError("搜索期间已重建索引．")

    def all_records(self, generation: int) -> list[Record]:
        with self._lock:
            self._check_generation(generation)
            return self._records()

    def indexed_records(
        self, space: VectorSpace, generation: int
    ) -> list[tuple[Record, bytes | None]]:
        with self._lock:
            self._check_generation(generation)
            return [
                (Record(row["id"], _assessment(row)), row["data"])
                for row in self._connection().execute(
                    """SELECT a.*, v.data FROM assessments a LEFT JOIN vectors v
                       ON v.record_id = a.id AND v.endpoint = ? AND v.request_model = ?
                       AND v.response_model = ? AND v.dimensions = ? ORDER BY a.id""",
                    space.key(),
                )
            ]

    def save_vectors(
        self,
        space: VectorSpace,
        generation: int,
        vectors: Iterable[tuple[int, str, bytes]],
    ) -> None:
        key = space.key()
        with self._write() as conn:
            # A search that starts before a rebuild must not restore discarded vectors.
            self._check_generation(generation)
            conn.executemany(
                """INSERT INTO vectors (record_id, endpoint, request_model, response_model,
                                        dimensions, data)
                   SELECT id, ?, ?, ?, ?, ? FROM assessments WHERE id = ? AND topic = ?
                   ON CONFLICT DO NOTHING""",
                ((*key, data, record_id, topic) for record_id, topic, data in vectors),
            )

    def clear_vectors(self) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM vectors")
            self._index_generation += 1
