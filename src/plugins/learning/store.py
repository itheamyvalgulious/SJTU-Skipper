"""Store student learning assessments and derived vectors."""

from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from itertools import batched
from pathlib import Path
from typing import ClassVar

from sqlalchemy import Engine, ForeignKey, LargeBinary, Text, and_, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from core.db.sqlite import create_sqlite_engine, transaction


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


class _Base(DeclarativeBase):
    pass


class _AssessmentRow(_Base):
    __tablename__ = "assessments"
    __table_args__: ClassVar[dict[str, bool]] = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    topic: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(server_default="1")

    def record(self) -> Record:
        return Record(self.id, Assessment(self.topic, Level(self.level), self.evidence))


class _VectorRow(_Base):
    __tablename__ = "vectors"
    __table_args__: ClassVar[dict[str, bool]] = {"sqlite_with_rowid": False}

    record_id: Mapped[int] = mapped_column(
        ForeignKey("assessments.id", ondelete="CASCADE"), primary_key=True
    )
    endpoint: Mapped[str] = mapped_column(Text, primary_key=True)
    request_model: Mapped[str] = mapped_column(Text, primary_key=True)
    response_model: Mapped[str] = mapped_column(Text, primary_key=True)
    dimensions: Mapped[int] = mapped_column(primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


def _fields(assessment: Assessment) -> tuple[str, str, str]:
    return assessment.topic.strip(), assessment.level.value, assessment.evidence.strip()


def _norm_topic(topic: str) -> str:
    return " ".join(topic.lower().split())


def _validate_id(record_id: int) -> None:
    if type(record_id) is not int or not 1 <= record_id < 1 << 63:
        raise LearningError("记录 ID 无效．")


class LearningStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._engine: Engine | None = None
        self._index_generation = 0

    def _get_engine(self) -> Engine:
        if self._engine is None:
            engine = create_sqlite_engine(self._path)
            _Base.metadata.create_all(engine)
            self._engine = engine
        return self._engine

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None

    @staticmethod
    def _find(session: Session, record_id: int) -> _AssessmentRow:
        _validate_id(record_id)
        row = session.get(_AssessmentRow, record_id)
        if row is None:
            raise LearningError("学情记录已删除．")
        return row

    @staticmethod
    def _insert(session: Session, assessment: Assessment) -> int:
        topic, level, evidence = _fields(assessment)
        row = _AssessmentRow(topic=topic, level=level, evidence=evidence)
        session.add(row)
        session.flush()
        return row.id

    def _update(self, session: Session, record_id: int, assessment: Assessment) -> None:
        row = self._find(session, record_id)
        topic, level, evidence = _fields(assessment)
        if row.topic != topic:
            session.execute(delete(_VectorRow).where(_VectorRow.record_id == record_id))
        elif row.level == level and row.evidence == evidence:
            return
        row.topic = topic
        row.level = level
        row.evidence = evidence
        row.revision += 1

    def create(self, assessment: Assessment) -> int:
        with self._lock, transaction(self._get_engine(), write=True) as session:
            return self._insert(session, assessment)

    def update(self, record_id: int, assessment: Assessment) -> None:
        with self._lock, transaction(self._get_engine(), write=True) as session:
            self._update(session, record_id, assessment)

    def upsert(
        self, assessment: Assessment, *, record_id: int | None = None
    ) -> tuple[int, bool]:
        """Directly insert or update an assessment without manual confirmation.

        When ``record_id`` is given, updates that exact row. Otherwise merges
        into an existing row whose normalized topic matches, or inserts a new row.
        Returns ``(record_id, created)``.
        """
        with self._lock, transaction(self._get_engine(), write=True) as session:
            if record_id is None:
                target = _norm_topic(assessment.topic)
                candidates = select(_AssessmentRow.id, _AssessmentRow.topic).order_by(
                    _AssessmentRow.id
                )
                for candidate_id, topic in session.execute(candidates):
                    if _norm_topic(topic) == target:
                        record_id = candidate_id
                        break
                else:
                    return self._insert(session, assessment), True
            self._update(session, record_id, assessment)
            return record_id, False

    def remove(self, record_id: int) -> None:
        _validate_id(record_id)
        with self._lock, transaction(self._get_engine(), write=True) as session:
            removal = (
                delete(_AssessmentRow)
                .where(_AssessmentRow.id == record_id)
                .returning(_AssessmentRow.id)
            )
            if session.scalar(removal) is None:
                raise LearningError("学情记录已删除．")

    @staticmethod
    def _records(session: Session) -> list[Record]:
        rows = session.scalars(select(_AssessmentRow).order_by(_AssessmentRow.id))
        return [row.record() for row in rows]

    def records(self) -> list[Record]:
        with self._lock, transaction(self._get_engine()) as session:
            return self._records(session)

    def begin_search(self) -> int | None:
        with self._lock, transaction(self._get_engine()) as session:
            if session.scalar(select(_AssessmentRow.id).limit(1)) is None:
                return None
            return self._index_generation

    def _check_generation(self, generation: int) -> None:
        if generation != self._index_generation:
            raise LearningError("搜索期间已重建索引．")

    def all_records(self, generation: int) -> list[Record]:
        with self._lock, transaction(self._get_engine()) as session:
            self._check_generation(generation)
            return self._records(session)

    def indexed_records(
        self, space: VectorSpace, generation: int
    ) -> list[tuple[Record, bytes | None]]:
        with self._lock, transaction(self._get_engine()) as session:
            self._check_generation(generation)
            indexed = (
                select(_AssessmentRow, _VectorRow.data)
                .outerjoin(
                    _VectorRow,
                    and_(
                        _VectorRow.record_id == _AssessmentRow.id,
                        _VectorRow.endpoint == space.endpoint,
                        _VectorRow.request_model == space.request_model,
                        _VectorRow.response_model == space.response_model,
                        _VectorRow.dimensions == space.dimensions,
                    ),
                )
                .order_by(_AssessmentRow.id)
            )
            return [(row.record(), data) for row, data in session.execute(indexed)]

    def save_vectors(
        self,
        space: VectorSpace,
        generation: int,
        vectors: Iterable[tuple[int, str, bytes]],
    ) -> None:
        with self._lock, transaction(self._get_engine(), write=True) as session:
            self._check_generation(generation)
            save = (
                insert(_VectorRow)
                .values(
                    endpoint=space.endpoint,
                    request_model=space.request_model,
                    response_model=space.response_model,
                    dimensions=space.dimensions,
                )
                .on_conflict_do_nothing()
            )
            for batch in batched(vectors, 500):
                ids = [record_id for record_id, _, _ in batch]
                current = select(_AssessmentRow.id, _AssessmentRow.topic).where(
                    _AssessmentRow.id.in_(ids)
                )
                topics = {key: topic for key, topic in session.execute(current)}
                rows = [
                    {"record_id": record_id, "data": data}
                    for record_id, topic, data in batch
                    if topics.get(record_id) == topic
                ]
                if rows:
                    session.execute(save, rows)

    def clear_vectors(self) -> None:
        with self._lock:
            with transaction(self._get_engine(), write=True) as session:
                session.execute(delete(_VectorRow))
            self._index_generation += 1
