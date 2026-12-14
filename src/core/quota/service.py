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

    def get_balances(self, user_id: str | None = None) -> dict[str, int]:
        uid = get_current_user_id() if user_id is None else user_id
        return self.db.get_balances(uid) if uid else {"stt": 0, "llm": 0}

    def get_balance(self, bucket: CreditBucket, user_id: str | None = None) -> int:
        uid = get_current_user_id() if user_id is None else user_id
        return self.db.get_balance(uid, bucket) if uid else 0

    def _settle(
        self,
        user_id: str | None,
        bucket: CreditBucket,
        amount: int,
        reason: str,
        ref_key: str,
    ) -> int:
        uid = get_current_user_id() if user_id is None else user_id
        if not uid:
            raise PermissionError("Missing usage owner")
        charged = self.db.debit_usage(
            uid, bucket, amount, reason=reason, ref_key=ref_key
        )
        if charged:
            self._notify(uid)
        return charged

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
        return self.get_balance("stt", user_id) >= max(1, int(min_seconds))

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
        seconds = max(1, math.ceil(float(duration_seconds) - 1e-6))
        return self._settle(user_id, "stt", seconds, "stt_transcribe", ref_key)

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
        balance = self.get_balance("llm", user_id)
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
        credits = self.compute_llm_credits(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
        return self._settle(user_id, "llm", credits, reason, ref_key)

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
                delta,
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
            balance,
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
