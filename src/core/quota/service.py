"""Two-bucket credit quota service (`stt` audio seconds + `llm` unified LLM/VLM credits)."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from core.context import get_current_user_id
from core.db.central import (
    CentralDB,
    CreditBucket,
    InsufficientCreditsError,
)


class QuotaExceededError(RuntimeError):
    """Raised when a user's `llm` or `stt` credit bucket is exhausted."""

    def __init__(self, bucket: str, balance: int = 0, message: str = "") -> None:
        self.bucket = bucket
        self.balance = balance
        super().__init__(
            message
            or f"{bucket.upper()} 额度已耗尽（当前余额 {balance}），请配置自有 BYOK 密钥或联系管理员增发额度。"
        )


class QuotaService:
    """Manages two-bucket (`stt`, `llm`) prechecks, usage settlement, BYOK exemption, and events."""

    def __init__(
        self,
        db: CentralDB,
        *,
        on_change: Callable[[str, dict[str, int]], None] | None = None,
    ) -> None:
        self.db = db
        self._on_change = on_change

    def _notify(self, user_id: str) -> dict[str, int]:
        balances = self.db.get_balances(user_id)
        if self._on_change is not None:
            self._on_change(user_id, balances)
        return balances

    def _has_account(self, user_id: str) -> bool:
        return self.db.get_user(user_id) is not None

    def get_balances(self, user_id: str | None = None) -> dict[str, int]:
        uid = user_id or get_current_user_id()
        if not uid or not self._has_account(uid):
            return {"stt": 0, "llm": 0}
        return self.db.get_balances(uid)

    def get_balance(self, bucket: CreditBucket, user_id: str | None = None) -> int:
        uid = user_id or get_current_user_id()
        if not uid or not self._has_account(uid):
            return 0
        return self.db.get_balance(uid, bucket)

    # -------------------------------------------------------------------- STT

    def check_stt_available(
        self,
        *,
        user_id: str | None = None,
        is_byok: bool = False,
        min_seconds: int = 1,
    ) -> bool:
        """Return True if STT may proceed, or False when `stt` quota is exhausted (triggering pure-visual degradation)."""
        if is_byok:
            return True
        uid = user_id or get_current_user_id()
        if not uid or not self._has_account(uid):
            # Unregistered synthetic user in isolated unit tests without central user row
            return True
        balance = self.db.get_balance(uid, "stt")
        return balance >= max(1, int(min_seconds))

    def charge_stt_seconds(
        self,
        duration_seconds: float,
        *,
        user_id: str | None = None,
        is_byok: bool = False,
        ref_key: str = "",
    ) -> int:
        """Deduct actual transcribed audio seconds from `stt` bucket after a chunk succeeds."""
        if is_byok or duration_seconds <= 0:
            return 0
        uid = user_id or get_current_user_id()
        if not uid or not self._has_account(uid):
            return 0
        seconds = max(1, int(math.ceil(float(duration_seconds) - 1e-6)))
        self.db.adjust_credits(
            uid,
            "stt",
            -seconds,
            reason="stt_transcribe",
            ref_key=ref_key,
            allow_clamp_zero=True,
        )
        self._notify(uid)
        return seconds

    # -------------------------------------------------------------- LLM / VLM

    def precheck_llm(
        self,
        *,
        user_id: str | None = None,
        is_byok: bool = False,
        min_credits: int = 1,
    ) -> None:
        """Raise :class:`QuotaExceededError` if a non-BYOK LLM/VLM call has insufficient credits."""
        if is_byok:
            return
        uid = user_id or get_current_user_id()
        if not uid or not self._has_account(uid):
            return
        balance = self.db.get_balance(uid, "llm")
        if balance < max(1, int(min_credits)):
            raise QuotaExceededError("llm", balance)

    @staticmethod
    def compute_llm_credits(
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
    ) -> int:
        """Convert real LLM/VLM token usage into integer `llm` credits (min 1 credit on success)."""
        tokens = max(
            int(total_tokens or 0),
            max(0, int(input_tokens or 0)) + max(0, int(output_tokens or 0)),
        )
        return max(1, tokens)

    def charge_llm_usage(
        self,
        *,
        user_id: str | None = None,
        is_byok: bool = False,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        reason: str = "llm_call",
        ref_key: str = "",
    ) -> int:
        """Deduct credits for a completed platform LLM/VLM call (never called on failure)."""
        if is_byok:
            return 0
        uid = user_id or get_current_user_id()
        if not uid or not self._has_account(uid):
            return 0
        credits = self.compute_llm_credits(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
        self.db.adjust_credits(
            uid,
            "llm",
            -credits,
            reason=reason,
            ref_key=ref_key,
            allow_clamp_zero=True,
        )
        self._notify(uid)
        return credits

    # ------------------------------------------------------------ Admin / CLI

    def grant(
        self,
        user_id: str,
        bucket: CreditBucket,
        delta: int,
        *,
        reason: str = "admin_adjust",
        ref_key: str = "admin",
    ) -> dict[str, int]:
        try:
            self.db.adjust_credits(
                user_id,
                bucket,
                int(delta),
                reason=reason,
                ref_key=ref_key,
                allow_clamp_zero=False,
            )
        except InsufficientCreditsError as exc:
            raise ValueError(str(exc)) from exc
        return self._notify(user_id)

    def set_balance(
        self,
        user_id: str,
        bucket: CreditBucket,
        balance: int,
        *,
        reason: str = "admin_set",
        ref_key: str = "admin",
    ) -> dict[str, int]:
        self.db.set_credits(
            user_id,
            bucket,
            int(balance),
            reason=reason,
            ref_key=ref_key,
        )
        return self._notify(user_id)

    def list_ledger(
        self,
        user_id: str,
        *,
        bucket: CreditBucket | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        return self.db.list_ledger(user_id, bucket=bucket, limit=limit)


__all__ = ["QuotaExceededError", "QuotaService"]
