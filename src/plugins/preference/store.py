from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Integer, Text, column, delete, select, update
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from core.db.sqlite import create_sqlite_engine, transaction


class _Base(DeclarativeBase):
    pass


class _PreferenceRow(_Base):
    __tablename__ = "preferences"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class _SuggestionRow(_Base):
    __tablename__ = "suggestions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    target: Mapped[str] = mapped_column(Text)
    before: Mapped[str | None] = mapped_column(Text)
    after: Mapped[str | None] = mapped_column(Text)


_ROWID = column("rowid", Integer)


class Scope(StrEnum):
    ASK = "ask"
    NOTES = "notes"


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
        self._engine = create_sqlite_engine(path)
        _Base.metadata.create_all(self._engine)

    def close(self) -> None:
        self._engine.dispose()

    def items(self) -> list[tuple[str, Preference]]:
        with transaction(self._engine) as session:
            return self._items(session)

    def suggestions(self) -> list[Suggestion]:
        with transaction(self._engine) as session:
            return self._suggestions(session)

    def snapshot(self) -> tuple[list[tuple[str, Preference]], list[Suggestion]]:
        with transaction(self._engine) as session:
            return self._items(session), self._suggestions(session)

    @staticmethod
    def _items(session: Session) -> list[tuple[str, Preference]]:
        query = select(_PreferenceRow.id, _PreferenceRow.value).order_by(_ROWID)
        return [
            (key, Preference.decode(value)) for key, value in session.execute(query)
        ]

    @staticmethod
    def _suggestions(session: Session) -> list[Suggestion]:
        query = select(
            _SuggestionRow.id, _SuggestionRow.before, _SuggestionRow.after
        ).order_by(_ROWID)
        return [
            Suggestion(
                key,
                Preference.decode(before) if before is not None else None,
                Preference.decode(after) if after is not None else None,
            )
            for key, before, after in session.execute(query)
        ]

    def save(self, value: Preference, key: str = "") -> None:
        with transaction(self._engine, write=True) as session:
            if not key:
                session.add(_PreferenceRow(id=uuid4().hex, value=value.encode()))
                return
            updated = session.scalar(
                update(_PreferenceRow)
                .where(_PreferenceRow.id == key)
                .values(value=value.encode())
                .returning(_PreferenceRow.id)
            )
            if updated is None:
                raise ValueError("偏好已删除．")

    def remove(self, key: str) -> None:
        with transaction(self._engine, write=True) as session:
            removed = session.scalar(
                delete(_PreferenceRow)
                .where(_PreferenceRow.id == key)
                .returning(_PreferenceRow.id)
            )
            if removed is None:
                raise ValueError("偏好已删除．")

    def propose(
        self,
        operation: Operation,
        after: Preference | None,
        *,
        target: str,
        visible_scope: Scope,
    ) -> str:
        if (operation is Operation.REMOVE) != (after is None):
            raise ValueError("Invalid preference operation")
        with transaction(self._engine, write=True) as session:
            before = None
            if operation is Operation.ADD:
                target = uuid4().hex
            else:
                before = session.scalar(
                    select(_PreferenceRow.value).where(_PreferenceRow.id == target)
                )
                if (
                    before is None
                    or visible_scope not in Preference.decode(before).scopes
                ):
                    raise ValueError("找不到该角色可见的偏好．")
            next_value = after.encode() if after is not None else None
            if before == next_value:
                raise ValueError("建议没有修改偏好．")
            key = uuid4().hex
            session.add(
                _SuggestionRow(id=key, target=target, before=before, after=next_value)
            )
        return key

    def resolve(self, key: str, *, accept: bool, allow_delete: bool = True) -> None:
        with transaction(self._engine, write=True) as session:
            suggestion = session.get(_SuggestionRow, key)
            if suggestion is None:
                raise ValueError("该建议已处理．")
            if accept:
                current = session.get(_PreferenceRow, suggestion.target)
                snapshot = current.value if current is not None else None
                if snapshot != suggestion.before:
                    raise ValueError("偏好已修改或删除．请拒绝这条建议．")
                if current is None:
                    session.add(
                        _PreferenceRow(id=suggestion.target, value=suggestion.after)
                    )
                elif suggestion.after is None:
                    if not allow_delete:
                        raise PermissionError("preference.entry.delete")
                    session.delete(current)
                else:
                    current.value = suggestion.after
            session.delete(suggestion)
