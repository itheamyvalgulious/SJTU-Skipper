"""Central SQLite database (WAL mode) for multi-user identity, sessions, scopes, and credits."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Literal

from core.context import validate_user_id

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


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    canvas_user_id TEXT UNIQUE NOT NULL,
    login_id TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'canvas',
    is_admin INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS email_verifications (
    email TEXT PRIMARY KEY,
    code_hash TEXT NOT NULL,
    expires_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_sent_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS user_secrets (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    encrypted_canvas_token TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id);

CREATE TABLE IF NOT EXISTS user_scopes (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope_kind TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    PRIMARY KEY (user_id, scope_kind, scope_id)
);

CREATE INDEX IF NOT EXISTS idx_user_scopes_lookup ON user_scopes(scope_kind, scope_id);

CREATE TABLE IF NOT EXISTS credit_accounts (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    bucket TEXT NOT NULL CHECK (bucket IN ('stt', 'llm')),
    balance INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (user_id, bucket)
);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    bucket TEXT NOT NULL CHECK (bucket IN ('stt', 'llm')),
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    ref_key TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_credit_ledger_user ON credit_ledger(user_id, id DESC);
"""


def _validate_bucket(bucket: str) -> str:
    if bucket not in VALID_BUCKETS:
        raise ValueError(f"Unsupported credit bucket: {bucket!r}")
    return bucket


class CentralDB:
    """Thread-safe WAL SQLite store for accounts, sessions, scope ownership, and credits."""

    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path),
            check_same_thread=False,
            isolation_level=None,
            timeout=15.0,
        )
        self._conn.row_factory = sqlite3.Row
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(_SCHEMA_SQL)
            columns = {
                str(row["name"])
                for row in self._conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "auth_mode" not in columns:
                self._conn.execute(
                    "ALTER TABLE users ADD COLUMN auth_mode TEXT NOT NULL DEFAULT 'canvas'"
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _next_user_id_locked(self) -> str:
        rows = self._conn.execute("SELECT id FROM users").fetchall()
        max_num = 0
        for row in rows:
            raw = str(row["id"])
            if raw.isdigit():
                max_num = max(max_num, int(raw))
        return str(max_num + 1)

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "canvas_user_id": str(row["canvas_user_id"]),
            "login_id": str(row["login_id"]),
            "display_name": str(row["display_name"]),
            "auth_mode": str(row["auth_mode"]) if "auth_mode" in row.keys() else "canvas",
            "is_admin": bool(row["is_admin"]),
            "status": str(row["status"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    # ------------------------------------------------------------------ users

    def upsert_canvas_user(
        self,
        canvas_user_id: str,
        *,
        login_id: str = "",
        display_name: str = "",
        encrypted_token: str = "",
        initial_stt: int = DEFAULT_INITIAL_STT_SECONDS,
        initial_llm: int = DEFAULT_INITIAL_LLM_CREDITS,
        is_admin: bool | None = None,
        explicit_user_id: str | None = None,
    ) -> dict[str, Any]:
        cid = str(canvas_user_id).strip()
        if not cid:
            raise ValueError("canvas_user_id must not be empty")
        now = time.time()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT * FROM users WHERE canvas_user_id = ?", (cid,)
                ).fetchone()
                if existing is None:
                    uid = (
                        validate_user_id(explicit_user_id)
                        if explicit_user_id is not None
                        else self._next_user_id_locked()
                    )
                    admin_flag = int(bool(is_admin)) if is_admin is not None else 0
                    self._conn.execute(
                        """
                        INSERT INTO users (
                            id, canvas_user_id, login_id, display_name,
                            is_admin, status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)
                        """,
                        (
                            uid,
                            cid,
                            login_id.strip(),
                            display_name.strip() or login_id.strip() or f"User {uid}",
                            admin_flag,
                            now,
                            now,
                        ),
                    )
                    for bucket, amount in (
                        ("stt", max(0, int(initial_stt))),
                        ("llm", max(0, int(initial_llm))),
                    ):
                        self._conn.execute(
                            """
                            INSERT INTO credit_accounts (user_id, bucket, balance, updated_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            (uid, bucket, amount, now),
                        )
                        self._conn.execute(
                            """
                            INSERT INTO credit_ledger (user_id, bucket, delta, reason, ref_key, created_at)
                            VALUES (?, ?, ?, 'initial_grant', 'signup', ?)
                            """,
                            (uid, bucket, amount, now),
                        )
                else:
                    uid = str(existing["id"])
                    next_login = login_id.strip() or str(existing["login_id"])
                    next_name = (
                        display_name.strip()
                        or str(existing["display_name"])
                        or next_login
                    )
                    admin_flag = (
                        int(bool(is_admin))
                        if is_admin is not None
                        else int(existing["is_admin"])
                    )
                    self._conn.execute(
                        """
                        UPDATE users
                        SET login_id = ?, display_name = ?, is_admin = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (next_login, next_name, admin_flag, now, uid),
                    )

                if encrypted_token:
                    self._conn.execute(
                        """
                        INSERT INTO user_secrets (user_id, encrypted_canvas_token, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET
                            encrypted_canvas_token = excluded.encrypted_canvas_token,
                            updated_at = excluded.updated_at
                        """,
                        (uid, encrypted_token, now),
                    )
                user_row = self._conn.execute(
                    "SELECT * FROM users WHERE id = ?", (uid,)
                ).fetchone()
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        assert user_row is not None
        return self._row_to_user(user_row)

    def upsert_email_user(
        self,
        email: str,
        *,
        display_name: str = "",
        initial_stt: int = DEFAULT_INITIAL_STT_SECONDS,
        initial_llm: int = DEFAULT_INITIAL_LLM_CREDITS,
        is_admin: bool | None = None,
    ) -> dict[str, Any]:
        normalized = str(email).strip().lower()
        if not normalized:
            raise ValueError("email must not be empty")
        cid = f"email:{normalized}"
        default_name = display_name.strip() or normalized.split("@", 1)[0]
        now = time.time()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT * FROM users WHERE canvas_user_id = ?", (cid,)
                ).fetchone()
                if existing is None:
                    uid = self._next_user_id_locked()
                    admin_flag = int(bool(is_admin)) if is_admin is not None else 0
                    self._conn.execute(
                        """
                        INSERT INTO users (
                            id, canvas_user_id, login_id, display_name,
                            auth_mode, is_admin, status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, 'email', ?, 'active', ?, ?)
                        """,
                        (uid, cid, normalized, default_name, admin_flag, now, now),
                    )
                    for bucket, amount in (
                        ("stt", max(0, int(initial_stt))),
                        ("llm", max(0, int(initial_llm))),
                    ):
                        self._conn.execute(
                            """
                            INSERT INTO credit_accounts (user_id, bucket, balance, updated_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            (uid, bucket, amount, now),
                        )
                        self._conn.execute(
                            """
                            INSERT INTO credit_ledger (user_id, bucket, delta, reason, ref_key, created_at)
                            VALUES (?, ?, ?, 'initial_grant', 'signup', ?)
                            """,
                            (uid, bucket, amount, now),
                        )
                else:
                    uid = str(existing["id"])
                    next_name = (
                        display_name.strip()
                        or str(existing["display_name"])
                        or default_name
                    )
                    admin_flag = (
                        int(bool(is_admin))
                        if is_admin is not None
                        else int(existing["is_admin"])
                    )
                    self._conn.execute(
                        """
                        UPDATE users
                        SET login_id = ?, display_name = ?, auth_mode = 'email',
                            is_admin = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (normalized, next_name, admin_flag, now, uid),
                    )
                user_row = self._conn.execute(
                    "SELECT * FROM users WHERE id = ?", (uid,)
                ).fetchone()
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        assert user_row is not None
        return self._row_to_user(user_row)

    def save_email_code(
        self,
        email: str,
        code_hash: str,
        *,
        expires_at: float,
        now: float | None = None,
    ) -> None:
        ts = time.time() if now is None else float(now)
        normalized = str(email).strip().lower()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO email_verifications (
                    email, code_hash, expires_at, attempts, last_sent_at, created_at
                ) VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT(email) DO UPDATE SET
                    code_hash = excluded.code_hash,
                    expires_at = excluded.expires_at,
                    attempts = 0,
                    last_sent_at = excluded.last_sent_at
                """,
                (normalized, code_hash, float(expires_at), ts, ts),
            )

    def get_email_code(self, email: str) -> dict[str, Any] | None:
        normalized = str(email).strip().lower()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM email_verifications WHERE email = ?", (normalized,)
            ).fetchone()
        if row is None:
            return None
        return {
            "email": str(row["email"]),
            "code_hash": str(row["code_hash"]),
            "expires_at": float(row["expires_at"]),
            "attempts": int(row["attempts"]),
            "last_sent_at": float(row["last_sent_at"]),
            "created_at": float(row["created_at"]),
        }

    def increment_email_code_attempts(self, email: str) -> int:
        normalized = str(email).strip().lower()
        with self._lock:
            self._conn.execute(
                "UPDATE email_verifications SET attempts = attempts + 1 WHERE email = ?",
                (normalized,),
            )
            row = self._conn.execute(
                "SELECT attempts FROM email_verifications WHERE email = ?",
                (normalized,),
            ).fetchone()
        return int(row["attempts"]) if row is not None else 0

    def delete_email_code(self, email: str) -> bool:
        normalized = str(email).strip().lower()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM email_verifications WHERE email = ?", (normalized,)
            )
            return cur.rowcount > 0

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE id = ?", (str(user_id),)
            ).fetchone()
        return self._row_to_user(row) if row is not None else None

    def find_user(self, identifier: str) -> dict[str, Any] | None:
        needle = str(identifier).strip()
        if not needle:
            return None
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM users
                WHERE id = ? OR canvas_user_id = ? OR login_id = ?
                ORDER BY id ASC LIMIT 1
                """,
                (needle, needle, needle),
            ).fetchone()
        return self._row_to_user(row) if row is not None else None

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM users ORDER BY created_at ASC, id ASC"
            ).fetchall()
            balances_rows = self._conn.execute(
                "SELECT user_id, bucket, balance FROM credit_accounts"
            ).fetchall()
        by_user: dict[str, dict[str, int]] = {}
        for brow in balances_rows:
            by_user.setdefault(str(brow["user_id"]), {})[str(brow["bucket"])] = int(
                brow["balance"]
            )
        result = []
        for row in rows:
            user = self._row_to_user(row)
            credits = by_user.get(user["id"], {})
            user["credits"] = {
                "stt": credits.get("stt", 0),
                "llm": credits.get("llm", 0),
            }
            result.append(user)
        return result

    def set_admin(self, user_id: str, is_admin: bool) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET is_admin = ?, updated_at = ? WHERE id = ?",
                (int(bool(is_admin)), now, str(user_id)),
            )
            if cur.rowcount == 0:
                raise KeyError(f"User not found: {user_id}")
            row = self._conn.execute(
                "SELECT * FROM users WHERE id = ?", (str(user_id),)
            ).fetchone()
        assert row is not None
        return self._row_to_user(row)

    def set_user_status(self, user_id: str, status: str) -> dict[str, Any]:
        if status not in {"active", "disabled"}:
            raise ValueError("status must be 'active' or 'disabled'")
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, str(user_id)),
            )
            if cur.rowcount == 0:
                raise KeyError(f"User not found: {user_id}")
            row = self._conn.execute(
                "SELECT * FROM users WHERE id = ?", (str(user_id),)
            ).fetchone()
        assert row is not None
        return self._row_to_user(row)

    def get_encrypted_canvas_token(self, user_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT encrypted_canvas_token FROM user_secrets WHERE user_id = ?",
                (str(user_id),),
            ).fetchone()
        return str(row["encrypted_canvas_token"]) if row is not None else None

    # --------------------------------------------------------------- sessions

    def create_session(
        self,
        token_hash: str,
        user_id: str,
        *,
        ttl_seconds: float = 7 * 86400.0,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        expires_at = ts + max(1.0, float(ttl_seconds))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO auth_sessions (token_hash, user_id, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (token_hash, str(user_id), expires_at, ts),
            )
        return {
            "token_hash": token_hash,
            "user_id": str(user_id),
            "expires_at": expires_at,
            "created_at": ts,
        }

    def get_session_user(
        self, token_hash: str, *, now: float | None = None
    ) -> dict[str, Any] | None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT s.expires_at, u.*
                FROM auth_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if float(row["expires_at"]) <= ts:
                self._conn.execute(
                    "DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,)
                )
                return None
            if str(row["status"]) != "active":
                return None
            return self._row_to_user(row)

    def delete_session(self, token_hash: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,)
            )
            return cur.rowcount > 0

    def delete_user_sessions(self, user_id: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM auth_sessions WHERE user_id = ?", (str(user_id),)
            )
            return cur.rowcount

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
        now = time.time()
        payload = json.dumps(meta or {}, ensure_ascii=False)
        with self._lock:
            user_exists = self._conn.execute(
                "SELECT 1 FROM users WHERE id = ?", (str(user_id),)
            ).fetchone()
            if user_exists is None:
                return
            self._conn.execute(
                """
                INSERT INTO user_scopes (user_id, scope_kind, scope_id, meta_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, scope_kind, scope_id) DO UPDATE SET
                    meta_json = excluded.meta_json
                """,
                (str(user_id), scope_kind, str(scope_id), payload, now),
            )

    def owns_scope(self, user_id: str, scope_kind: str, scope_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1 FROM user_scopes
                WHERE user_id = ? AND scope_kind = ? AND scope_id = ?
                """,
                (str(user_id), scope_kind, str(scope_id)),
            ).fetchone()
        return row is not None

    def scope_owned_by_others(
        self, user_id: str, scope_kind: str, scope_id: str
    ) -> bool:
        with self._lock:
            own = self._conn.execute(
                """
                SELECT 1 FROM user_scopes
                WHERE user_id = ? AND scope_kind = ? AND scope_id = ?
                """,
                (str(user_id), scope_kind, str(scope_id)),
            ).fetchone()
            if own is not None:
                return False
            other = self._conn.execute(
                """
                SELECT 1 FROM user_scopes
                WHERE scope_kind = ? AND scope_id = ? AND user_id != ?
                LIMIT 1
                """,
                (scope_kind, str(scope_id), str(user_id)),
            ).fetchone()
        return other is not None

    def list_scopes(
        self, user_id: str, *, scope_kind: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            if scope_kind:
                rows = self._conn.execute(
                    """
                    SELECT scope_kind, scope_id, meta_json, created_at
                    FROM user_scopes
                    WHERE user_id = ? AND scope_kind = ?
                    ORDER BY created_at ASC
                    """,
                    (str(user_id), scope_kind),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT scope_kind, scope_id, meta_json, created_at
                    FROM user_scopes
                    WHERE user_id = ?
                    ORDER BY created_at ASC
                    """,
                    (str(user_id),),
                ).fetchall()
        return [
            {
                "scope_kind": str(row["scope_kind"]),
                "scope_id": str(row["scope_id"]),
                "meta": json.loads(row["meta_json"] or "{}"),
                "created_at": float(row["created_at"]),
            }
            for row in rows
        ]

    def delete_scope(self, user_id: str, scope_kind: str, scope_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                """
                DELETE FROM user_scopes
                WHERE user_id = ? AND scope_kind = ? AND scope_id = ?
                """,
                (str(user_id), scope_kind, str(scope_id)),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------- credit & ledger

    def get_balances(self, user_id: str) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT bucket, balance FROM credit_accounts WHERE user_id = ?",
                (str(user_id),),
            ).fetchall()
        balances = {"stt": 0, "llm": 0}
        for row in rows:
            balances[str(row["bucket"])] = int(row["balance"])
        return balances

    def get_balance(self, user_id: str, bucket: str) -> int:
        _validate_bucket(bucket)
        with self._lock:
            row = self._conn.execute(
                "SELECT balance FROM credit_accounts WHERE user_id = ? AND bucket = ?",
                (str(user_id), bucket),
            ).fetchone()
        return int(row["balance"]) if row is not None else 0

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
        delta_int = int(delta)
        now = time.time()
        uid = str(user_id)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT balance FROM credit_accounts WHERE user_id = ? AND bucket = ?",
                    (uid, bucket),
                ).fetchone()
                if row is None:
                    user_exists = self._conn.execute(
                        "SELECT 1 FROM users WHERE id = ?", (uid,)
                    ).fetchone()
                    if user_exists is None:
                        raise KeyError(f"User not found: {uid}")
                    current = 0
                    self._conn.execute(
                        """
                        INSERT INTO credit_accounts (user_id, bucket, balance, updated_at)
                        VALUES (?, ?, 0, ?)
                        """,
                        (uid, bucket, now),
                    )
                else:
                    current = int(row["balance"])

                effective_delta = delta_int
                if current + effective_delta < 0:
                    if allow_clamp_zero:
                        effective_delta = -current
                    else:
                        raise InsufficientCreditsError(bucket, current, -delta_int)

                new_balance = current + effective_delta
                if effective_delta != 0:
                    self._conn.execute(
                        """
                        UPDATE credit_accounts
                        SET balance = ?, updated_at = ?
                        WHERE user_id = ? AND bucket = ?
                        """,
                        (new_balance, now, uid, bucket),
                    )
                    self._conn.execute(
                        """
                        INSERT INTO credit_ledger (
                            user_id, bucket, delta, reason, ref_key, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (uid, bucket, effective_delta, reason, ref_key, now),
                    )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return new_balance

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
        target = int(target_balance)
        if target < 0:
            raise ValueError("Target credit balance cannot be negative")
        now = time.time()
        uid = str(user_id)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT balance FROM credit_accounts WHERE user_id = ? AND bucket = ?",
                    (uid, bucket),
                ).fetchone()
                if row is None:
                    user_exists = self._conn.execute(
                        "SELECT 1 FROM users WHERE id = ?", (uid,)
                    ).fetchone()
                    if user_exists is None:
                        raise KeyError(f"User not found: {uid}")
                    current = 0
                    self._conn.execute(
                        """
                        INSERT INTO credit_accounts (user_id, bucket, balance, updated_at)
                        VALUES (?, ?, 0, ?)
                        """,
                        (uid, bucket, now),
                    )
                else:
                    current = int(row["balance"])
                delta = target - current
                self._conn.execute(
                    """
                    UPDATE credit_accounts
                    SET balance = ?, updated_at = ?
                    WHERE user_id = ? AND bucket = ?
                    """,
                    (target, now, uid, bucket),
                )
                self._conn.execute(
                    """
                    INSERT INTO credit_ledger (
                        user_id, bucket, delta, reason, ref_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (uid, bucket, delta, reason, ref_key, now),
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return target

    def list_ledger(
        self,
        user_id: str,
        *,
        bucket: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if bucket is not None:
            _validate_bucket(bucket)
        cap = max(1, min(1000, int(limit)))
        with self._lock:
            if bucket is not None:
                rows = self._conn.execute(
                    """
                    SELECT id, user_id, bucket, delta, reason, ref_key, created_at
                    FROM credit_ledger
                    WHERE user_id = ? AND bucket = ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (str(user_id), bucket, cap),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, user_id, bucket, delta, reason, ref_key, created_at
                    FROM credit_ledger
                    WHERE user_id = ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (str(user_id), cap),
                ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "user_id": str(row["user_id"]),
                "bucket": str(row["bucket"]),
                "delta": int(row["delta"]),
                "reason": str(row["reason"]),
                "ref_key": str(row["ref_key"]),
                "created_at": float(row["created_at"]),
            }
            for row in rows
        ]


__all__ = [
    "CentralDB",
    "CreditBucket",
    "DEFAULT_INITIAL_LLM_CREDITS",
    "DEFAULT_INITIAL_STT_SECONDS",
    "InsufficientCreditsError",
    "VALID_BUCKETS",
]
