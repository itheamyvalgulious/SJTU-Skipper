"""Central SQLite database for users, scope ownership, and credits."""

from __future__ import annotations

import hmac
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    delete,
    or_,
    select,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from core.context import validate_scope_id, validate_user_id
from core.db.sqlite import create_sqlite_engine, transaction
from core.permissions import RoleConflict, validate_role_name

CreditBucket = Literal["stt", "llm"]
VALID_BUCKETS: frozenset[str] = frozenset({"stt", "llm"})
DEFAULT_INITIAL_STT_SECONDS = 36000
DEFAULT_INITIAL_LLM_CREDITS = 1_000_000


class InsufficientCreditsError(RuntimeError):
    """Raised when a credit bucket lacks sufficient balance for a deduction."""

    def __init__(self, bucket: str, balance: int, required: int) -> None:
        self.bucket = bucket
        self.balance = balance
        self.required = required
        super().__init__(
            f"{bucket.upper()} 额度不足：当前余额 {balance}，需要 {required}"
        )


class _Base(DeclarativeBase):
    pass


class _User(_Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("canvas_base_url", "canvas_user_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    canvas_base_url: Mapped[str] = mapped_column(Text)
    canvas_user_id: Mapped[str] = mapped_column(Text)
    login_id: Mapped[str] = mapped_column(Text, server_default="")
    display_name: Mapped[str] = mapped_column(Text, server_default="")
    auth_mode: Mapped[str] = mapped_column(Text, server_default="canvas")
    created_at: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[float] = mapped_column(Float)


class _UserRole(_Base):
    __tablename__ = "user_roles"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, primary_key=True, index=True)


class _EmailVerification(_Base):
    __tablename__ = "email_verifications"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    code_hash: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[float] = mapped_column(Float)
    attempts: Mapped[int] = mapped_column(default=0)
    last_sent_at: Mapped[float] = mapped_column(Float)
    created_at: Mapped[float] = mapped_column(Float)


class _CanvasCredential(_Base):
    __tablename__ = "canvas_credentials"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    canvas_token: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[float] = mapped_column(Float)


class _UserScope(_Base):
    __tablename__ = "user_scopes"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    scope_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    scope_id: Mapped[str] = mapped_column(Text, primary_key=True)
    meta_json: Mapped[dict[str, Any]] = mapped_column(JSON, server_default="{}")
    created_at: Mapped[float] = mapped_column(Float)

    __table_args__ = (Index("idx_user_scopes_lookup", scope_kind, scope_id),)


class _CreditAccount(_Base):
    __tablename__ = "credit_accounts"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    bucket: Mapped[str] = mapped_column(Text, primary_key=True)
    balance: Mapped[int] = mapped_column()
    updated_at: Mapped[float] = mapped_column(Float)

    __table_args__ = (CheckConstraint(bucket.in_(sorted(VALID_BUCKETS))),)


class _CreditEntry(_Base):
    __tablename__ = "credit_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    bucket: Mapped[str] = mapped_column(Text)
    delta: Mapped[int] = mapped_column()
    reason: Mapped[str] = mapped_column(Text)
    ref_key: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[float] = mapped_column(Float)

    __table_args__ = (
        CheckConstraint(bucket.in_(sorted(VALID_BUCKETS))),
        Index("idx_credit_ledger_user", user_id, id.desc()),
        {"sqlite_autoincrement": True},
    )


def _validate_bucket(bucket: str) -> None:
    if bucket not in VALID_BUCKETS:
        raise ValueError(f"Unsupported credit bucket: {bucket!r}")


def _credit_amount(value: int) -> int:
    if type(value) is not int or not 0 <= value < 1 << 63:
        raise ValueError("Invalid credit balance")
    return value


class CentralDB:
    """Use one transaction per operation, with SQLite serializing writers."""

    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self._engine = create_sqlite_engine(self.path, wal=True)
        _Base.metadata.create_all(self._engine)

    def close(self) -> None:
        self._engine.dispose()

    @staticmethod
    def _next_user_id(session: Session) -> str:
        ids = session.scalars(select(_User.id))
        return str(max((int(uid) for uid in ids if uid.isdigit()), default=0) + 1)

    @staticmethod
    def _roles(session: Session, uid: str) -> list[str]:
        return list(
            session.scalars(
                select(_UserRole.role)
                .where(_UserRole.user_id == uid)
                .order_by(_UserRole.role)
            )
        )

    @staticmethod
    def _row_to_user(row: _User, roles: list[str]) -> dict[str, Any]:
        return {
            "id": row.id,
            "canvas_user_id": row.canvas_user_id,
            "login_id": row.login_id,
            "display_name": row.display_name,
            "auth_mode": row.auth_mode or "canvas",
            "roles": roles,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    @staticmethod
    def _require_user(session: Session, user_id: str) -> _User:
        user = session.get(_User, str(user_id))
        if user is None:
            raise KeyError(f"User not found: {user_id}")
        return user

    # ------------------------------------------------------------------ users

    def upsert_canvas_user(
        self,
        canvas_user_id: str,
        *,
        login_id: str = "",
        display_name: str = "",
        canvas_base_url: str,
        canvas_token: str = "",
        initial_stt: int = DEFAULT_INITIAL_STT_SECONDS,
        initial_llm: int = DEFAULT_INITIAL_LLM_CREDITS,
        explicit_user_id: str | None = None,
        authorize: Callable[[frozenset[str]], None] | None = None,
    ) -> dict[str, Any]:
        cid = str(canvas_user_id).strip()
        if not cid:
            raise ValueError("canvas_user_id must not be empty")
        login = login_id.strip()
        name = display_name.strip()
        with transaction(self._engine, write=True) as session:
            now = time.time()
            user = session.scalar(
                select(_User).where(
                    _User.canvas_base_url == canvas_base_url,
                    _User.canvas_user_id == cid,
                )
            )
            if user is None:
                uid = (
                    validate_user_id(explicit_user_id)
                    if explicit_user_id is not None
                    else self._next_user_id(session)
                )
                user = _User(
                    id=uid,
                    canvas_base_url=canvas_base_url,
                    canvas_user_id=cid,
                    login_id=login,
                    display_name=name or login or f"User {uid}",
                    created_at=now,
                    updated_at=now,
                )
                session.add(user)
                session.flush()
                session.add(_UserRole(user_id=uid, role="user"))
                roles = ["user"]
                for bucket, initial in (("stt", initial_stt), ("llm", initial_llm)):
                    amount = _credit_amount(max(0, int(initial)))
                    session.add(
                        _CreditAccount(
                            user_id=uid, bucket=bucket, balance=amount, updated_at=now
                        )
                    )
                    session.add(
                        _CreditEntry(
                            user_id=uid,
                            bucket=bucket,
                            delta=amount,
                            reason="initial_grant",
                            ref_key="signup",
                            created_at=now,
                        )
                    )
            else:
                user.login_id = login or user.login_id
                user.display_name = name or user.display_name or user.login_id
                roles = self._roles(session, user.id)
                user.updated_at = now

            if authorize is not None:
                authorize(frozenset(roles))
            if canvas_token:
                stmt = insert(_CanvasCredential).values(
                    user_id=user.id,
                    canvas_token=canvas_token,
                    updated_at=now,
                )
                session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=[_CanvasCredential.user_id],
                        set_={
                            _CanvasCredential.canvas_token: stmt.excluded.canvas_token,
                            _CanvasCredential.updated_at: stmt.excluded.updated_at,
                        },
                    )
                )
            return self._row_to_user(user, roles)

    def upsert_email_user(
        self,
        email: str,
        *,
        display_name: str = "",
        initial_stt: int = DEFAULT_INITIAL_STT_SECONDS,
        initial_llm: int = DEFAULT_INITIAL_LLM_CREDITS,
        authorize: Callable[[frozenset[str]], None] | None = None,
    ) -> dict[str, Any]:
        normalized = str(email).strip().lower()
        if not normalized:
            raise ValueError("email must not be empty")
        cid = f"email:{normalized}"
        default_name = display_name.strip() or normalized.split("@", 1)[0]
        with transaction(self._engine, write=True) as session:
            now = time.time()
            user = session.scalar(
                select(_User).where(
                    _User.canvas_base_url == "email",
                    _User.canvas_user_id == cid,
                )
            )
            if user is None:
                uid = self._next_user_id(session)
                user = _User(
                    id=uid,
                    canvas_base_url="email",
                    canvas_user_id=cid,
                    login_id=normalized,
                    display_name=default_name,
                    auth_mode="email",
                    created_at=now,
                    updated_at=now,
                )
                session.add(user)
                session.flush()
                session.add(_UserRole(user_id=uid, role="user"))
                roles = ["user"]
                for bucket, initial in (("stt", initial_stt), ("llm", initial_llm)):
                    amount = _credit_amount(max(0, int(initial)))
                    session.add(
                        _CreditAccount(
                            user_id=uid, bucket=bucket, balance=amount, updated_at=now
                        )
                    )
                    session.add(
                        _CreditEntry(
                            user_id=uid,
                            bucket=bucket,
                            delta=amount,
                            reason="initial_grant",
                            ref_key="signup",
                            created_at=now,
                        )
                    )
            else:
                user.login_id = normalized
                user.display_name = (
                    display_name.strip() or user.display_name or default_name
                )
                user.auth_mode = "email"
                roles = self._roles(session, user.id)
                user.updated_at = now
            if authorize is not None:
                authorize(frozenset(roles))
            return self._row_to_user(user, roles)

    def save_email_code(
        self,
        email: str,
        code_hash: str,
        *,
        expires_at: float,
        now: float,
        cooldown: float,
    ) -> bool:
        with transaction(self._engine, write=True) as session:
            row = session.get(_EmailVerification, email)
            if row is not None and now - row.last_sent_at < cooldown:
                return False
            if row is None:
                row = _EmailVerification(email=email, created_at=now)
                session.add(row)
            row.code_hash = code_hash
            row.expires_at = expires_at
            row.last_sent_at = now
            row.attempts = 0
            return True

    def cancel_email_delivery(self, email: str, code_hash: str, sent_at: float) -> None:
        with transaction(self._engine, write=True) as session:
            session.execute(
                delete(_EmailVerification).where(
                    _EmailVerification.email == email,
                    _EmailVerification.code_hash == code_hash,
                    _EmailVerification.last_sent_at == sent_at,
                )
            )

    def consume_email_code(
        self, email: str, code_hash: str, *, now: float, max_attempts: int
    ) -> bool:
        with transaction(self._engine, write=True) as session:
            row = session.get(_EmailVerification, email)
            if row is None or now >= row.expires_at or row.attempts >= max_attempts:
                return False
            if not hmac.compare_digest(row.code_hash, code_hash):
                row.attempts += 1
                return False
            # Retain the delivery time to enforce the resend interval after login.
            row.expires_at = now
            row.code_hash = ""
            return True

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with transaction(self._engine) as session:
            user = session.get(_User, str(user_id))
            if user is None:
                return None
            return self._row_to_user(user, self._roles(session, user.id))

    def find_user(self, identifier: str) -> dict[str, Any] | None:
        needle = str(identifier).strip()
        if not needle:
            return None
        with transaction(self._engine) as session:
            user = session.get(_User, needle)
            if user is None:
                matches = session.scalars(
                    select(_User)
                    .where(
                        or_(_User.canvas_user_id == needle, _User.login_id == needle)
                    )
                    .limit(2)
                ).all()
                if len(matches) != 1:
                    return None
                user = matches[0]
            return self._row_to_user(user, self._roles(session, user.id))

    def list_users(self) -> list[dict[str, Any]]:
        with transaction(self._engine) as session:
            users = {
                user.id: self._row_to_user(user, []) | {"credits": {"stt": 0, "llm": 0}}
                for user in session.scalars(
                    select(_User).order_by(_User.created_at, _User.id)
                )
            }
            for uid, role in session.execute(
                select(_UserRole.user_id, _UserRole.role).order_by(_UserRole.role)
            ):
                users[uid]["roles"].append(role)
            for uid, bucket, balance in session.execute(
                select(
                    _CreditAccount.user_id,
                    _CreditAccount.bucket,
                    _CreditAccount.balance,
                )
            ):
                users[uid]["credits"][bucket] = balance
            return list(users.values())

    def assigned_roles(self) -> set[str]:
        with transaction(self._engine) as session:
            return set(session.scalars(select(_UserRole.role).distinct()))

    def set_user_roles(
        self, user_id: str, roles: set[str], *, before: set[str] | None = None
    ) -> dict[str, Any]:
        for role in roles:
            validate_role_name(role)
        with transaction(self._engine, write=True) as session:
            user = self._require_user(session, user_id)
            current = set(self._roles(session, user.id))
            if before is not None and current != before:
                raise RoleConflict("User roles changed")
            if removed := current - roles:
                session.execute(
                    delete(_UserRole).where(
                        _UserRole.user_id == user.id, _UserRole.role.in_(removed)
                    )
                )
            for role in roles - current:
                session.add(_UserRole(user_id=user.id, role=role))
            if roles != current:
                user.updated_at = time.time()
            return self._row_to_user(user, sorted(roles))

    def get_canvas_credentials(self, user_id: str) -> tuple[str, str] | None:
        with transaction(self._engine) as session:
            row = session.execute(
                select(_User.canvas_base_url, _CanvasCredential.canvas_token)
                .join(_CanvasCredential)
                .where(_User.id == user_id)
            ).one_or_none()
            return tuple(row) if row else None

    # --------------------------------------------------------- scope registry

    def register_scope(
        self,
        user_id: str,
        scope_kind: str,
        scope_id: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        if scope_kind not in {"class", "course"}:
            raise ValueError(f"Unsupported scope_kind: {scope_kind!r}")
        validate_scope_id(scope_id)
        with transaction(self._engine, write=True) as session:
            uid = str(user_id)
            if session.scalar(select(_User.id).where(_User.id == uid)) is not None:
                self._register_scope(session, uid, scope_kind, scope_id, meta)

    @staticmethod
    def _register_scope(
        session: Session,
        user_id: str,
        scope_kind: str,
        scope_id: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        existing_meta = session.scalar(
            select(_UserScope.meta_json).where(
                _UserScope.user_id == str(user_id),
                _UserScope.scope_kind == scope_kind,
                _UserScope.scope_id == str(scope_id),
            )
        )
        merged: dict[str, Any] = (
            dict(existing_meta) if isinstance(existing_meta, dict) else {}
        )
        if meta:
            for key, value in meta.items():
                if (value is not None and value != "") or key not in merged:
                    merged[key] = value
        stmt = insert(_UserScope).values(
            user_id=str(user_id),
            scope_kind=scope_kind,
            scope_id=str(scope_id),
            meta_json=merged,
            created_at=time.time(),
        )
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[
                    _UserScope.user_id,
                    _UserScope.scope_kind,
                    _UserScope.scope_id,
                ],
                set_={_UserScope.meta_json: stmt.excluded.meta_json},
            )
        )

    def owns_scope(self, user_id: str, scope_kind: str, scope_id: str) -> bool:
        with transaction(self._engine) as session:
            owner = session.scalar(
                select(_UserScope.user_id).where(
                    _UserScope.user_id == str(user_id),
                    _UserScope.scope_kind == scope_kind,
                    _UserScope.scope_id == str(scope_id),
                )
            )
            return owner is not None

    def scope_owned_by_others(
        self, user_id: str, scope_kind: str, scope_id: str
    ) -> bool:
        # Prefer the caller's own registration when a scope has several owners.
        own = _UserScope.user_id == str(user_id)
        stmt = (
            select(own)
            .where(
                _UserScope.scope_kind == scope_kind,
                _UserScope.scope_id == str(scope_id),
            )
            .order_by(own.desc())
            .limit(1)
        )
        with transaction(self._engine) as session:
            return session.scalar(stmt) is False

    def list_scopes(
        self, user_id: str, *, scope_kind: str | None = None
    ) -> list[dict[str, Any]]:
        stmt = select(_UserScope).where(_UserScope.user_id == str(user_id))
        if scope_kind:
            stmt = stmt.where(_UserScope.scope_kind == scope_kind)
        with transaction(self._engine) as session:
            return [
                {
                    "scope_kind": scope.scope_kind,
                    "scope_id": scope.scope_id,
                    "meta": scope.meta_json,
                    "created_at": scope.created_at,
                }
                for scope in session.scalars(stmt.order_by(_UserScope.created_at))
            ]

    def delete_scope(self, user_id: str, scope_kind: str, scope_id: str) -> bool:
        with transaction(self._engine, write=True) as session:
            res = session.execute(
                delete(_UserScope).where(
                    _UserScope.user_id == str(user_id),
                    _UserScope.scope_kind == scope_kind,
                    _UserScope.scope_id == str(scope_id),
                )
            )
            return res.rowcount > 0

    # ------------------------------------------------------- credit & ledger

    def get_balances(self, user_id: str) -> dict[str, int]:
        with transaction(self._engine) as session:
            balances = {"stt": 0, "llm": 0}
            for bucket, balance in session.execute(
                select(_CreditAccount.bucket, _CreditAccount.balance).where(
                    _CreditAccount.user_id == str(user_id)
                )
            ):
                balances[bucket] = balance
            return balances

    def get_balance(self, user_id: str, bucket: str) -> int:
        _validate_bucket(bucket)
        with transaction(self._engine) as session:
            return (
                session.scalar(
                    select(_CreditAccount.balance).where(
                        _CreditAccount.user_id == str(user_id),
                        _CreditAccount.bucket == bucket,
                    )
                )
                or 0
            )

    @staticmethod
    def _change_balance(
        session: Session,
        uid: str,
        bucket: str,
        amount: int,
        *,
        absolute: bool,
        reason: str,
        ref_key: str,
        allow_clamp_zero: bool = False,
    ) -> tuple[int, int]:
        account = session.get(_CreditAccount, (uid, bucket))
        now = time.time()
        if account is None:
            CentralDB._require_user(session, uid)
            account = _CreditAccount(
                user_id=uid, bucket=bucket, balance=0, updated_at=now
            )
            session.add(account)

        current = account.balance
        delta = amount - current if absolute else amount
        if current + delta < 0:
            if not allow_clamp_zero:
                raise InsufficientCreditsError(bucket, current, -delta)
            delta = -current
        if absolute or delta:
            account.balance = _credit_amount(current + delta)
            account.updated_at = now
            session.add(
                _CreditEntry(
                    user_id=uid,
                    bucket=bucket,
                    delta=delta,
                    reason=reason,
                    ref_key=ref_key,
                    created_at=now,
                )
            )
        return account.balance, delta

    def adjust_credits(
        self,
        user_id: str,
        bucket: str,
        delta: int,
        *,
        reason: str,
        ref_key: str = "",
        allow_clamp_zero: bool = False,
    ) -> int:
        _validate_bucket(bucket)
        with transaction(self._engine, write=True) as session:
            if type(delta) is not int:
                raise ValueError("Credits must be integers")
            balance, _ = self._change_balance(
                session,
                str(user_id),
                bucket,
                delta,
                absolute=False,
                reason=reason,
                ref_key=ref_key,
                allow_clamp_zero=allow_clamp_zero,
            )
            return balance

    def debit_usage(
        self,
        user_id: str,
        bucket: CreditBucket,
        amount: int,
        *,
        reason: str,
        ref_key: str,
    ) -> int:
        _validate_bucket(bucket)
        if amount <= 0:
            raise ValueError("Usage must be positive")
        with transaction(self._engine, write=True) as session:
            _, delta = self._change_balance(
                session,
                user_id,
                bucket,
                -amount,
                absolute=False,
                reason=reason,
                ref_key=ref_key,
                allow_clamp_zero=True,
            )
            return -delta

    def set_credits(
        self,
        user_id: str,
        bucket: str,
        target_balance: int,
        *,
        reason: str,
        ref_key: str = "",
    ) -> int:
        _validate_bucket(bucket)
        target = _credit_amount(target_balance)
        with transaction(self._engine, write=True) as session:
            balance, _ = self._change_balance(
                session,
                str(user_id),
                bucket,
                target,
                absolute=True,
                reason=reason,
                ref_key=ref_key,
            )
            return balance

    def list_ledger(
        self,
        user_id: str,
        *,
        bucket: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        stmt = select(_CreditEntry).where(_CreditEntry.user_id == str(user_id))
        if bucket is not None:
            _validate_bucket(bucket)
            stmt = stmt.where(_CreditEntry.bucket == bucket)
        cap = max(1, min(1000, int(limit)))
        stmt = stmt.order_by(_CreditEntry.id.desc()).limit(cap)
        with transaction(self._engine) as session:
            return [
                {
                    "id": entry.id,
                    "user_id": entry.user_id,
                    "bucket": entry.bucket,
                    "delta": entry.delta,
                    "reason": entry.reason,
                    "ref_key": entry.ref_key,
                    "created_at": entry.created_at,
                }
                for entry in session.scalars(stmt)
            ]


__all__ = [
    "DEFAULT_INITIAL_LLM_CREDITS",
    "DEFAULT_INITIAL_STT_SECONDS",
    "VALID_BUCKETS",
    "CentralDB",
    "CreditBucket",
    "InsufficientCreditsError",
]
