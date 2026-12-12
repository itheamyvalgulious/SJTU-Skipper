"""Thread-safe BoardStore with 3-way hybrid recall and normalized LaTeX dedup."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .fusion import chalk_grid_similarity
from .prompts import markdown_units

_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+|[A-Za-z]{3,}|[\u4e00-\u9fff]{2,}")
_WS_AROUND_OP_RE = re.compile(r"\s*([=+\-*/^_{}(),<>|])\s*")


def normalize_board_unit(unit: str) -> str:
    """Canonicalize whitespace in a Markdown/LaTeX board unit while preserving
    every math symbol, sign, subscript, superscript, and digit."""
    collapsed = " ".join(unit.strip().split())
    return _WS_AROUND_OP_RE.sub(r"\1", collapsed)


def _transcript_overlap_score(hint_lower: str, board_text: str) -> float:
    tokens = set(_LATEX_CMD_RE.findall(board_text.lower()))
    if not tokens:
        return 0.0
    hits = sum(tok.lstrip("\\") in hint_lower for tok in tokens)
    return hits / len(tokens)


@dataclass(frozen=True, slots=True)
class BoardEntry:
    entry_id: int
    start: float
    end: float
    text: str
    units: tuple[str, ...]
    norm_units: frozenset[str]
    grid_features: np.ndarray | None = None


class BoardStore:
    """Maintains session blackboard history for hybrid recall and dedup.

    Safe for concurrent non-blocking ``recall()`` calls from parallel VLM
    worker threads while the watermark sealer appends new entries via
    ``record()``.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: list[BoardEntry] = []
        self._next_id = 1

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._next_id = 1

    def entries(self) -> list[BoardEntry]:
        with self._lock:
            return list(self._entries)

    def load_from_jsonl(self, path: Path) -> None:
        """Rehydrate previously persisted board entries for gap-fill sessions."""
        if not path.is_file():
            return
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        with self._lock:
            if self._entries:
                return
            for line in lines:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                text = str(row.get("text") or "").strip()
                if not text or row.get("error"):
                    continue
                self.record(row.get("start") or 0.0, row.get("end") or 0.0, text)

    def recall(
        self,
        start: float,
        *,
        grid_features: np.ndarray | None = None,
        transcript_hint: str = "",
        top_k: int = 8,
    ) -> list[str]:
        """Recall top-K board entries via 3-way RRF:
        1. Blackboard graphical patch matching (chalk-grid HOG cosine)
        2. Temporal recency relative to ``start``
        3. Non-blocking opportunistic transcript symbol/term match
        """
        if top_k <= 0:
            return []
        with self._lock:
            candidates = [e for e in self._entries if e.start <= start + 1e-6]
            if not candidates:
                candidates = list(self._entries)
        if not candidates:
            return []

        n = len(candidates)

        def ranks(scores):
            order = np.argsort(-scores, kind="stable")
            rank = np.empty(n, dtype=np.float64)
            rank[order] = np.arange(n, dtype=np.float64)
            return rank

        recency = np.array(
            [1.0 / (1.0 + max(0.0, start - e.end) / 180.0) for e in candidates],
            dtype=np.float64,
        )
        rrf = 1.0 / (30.0 + ranks(recency))
        if grid_features is not None:
            visual = np.array(
                [
                    chalk_grid_similarity(grid_features, e.grid_features)
                    for e in candidates
                ],
                dtype=np.float64,
            )
            if np.any(visual > 0.05):
                rrf += np.where(visual > 0.05, 1.5 / (25.0 + ranks(visual)), 0.0)

        if transcript_hint.strip():
            hint = transcript_hint.lower()
            overlap = np.array(
                [_transcript_overlap_score(hint, e.text) for e in candidates],
                dtype=np.float64,
            )
            if np.any(overlap > 0.0):
                rrf += np.where(overlap > 0.0, 0.9 / (35.0 + ranks(overlap)), 0.0)

        top_indices = np.argsort(-rrf, kind="stable")[:top_k]
        selected = sorted(
            (candidates[int(idx)] for idx in top_indices),
            key=lambda e: (e.start, e.entry_id),
        )

        seen_norm: set[str] = set()
        recalled_units: list[str] = []
        for entry in selected:
            for unit in entry.units:
                norm = normalize_board_unit(unit)
                if norm not in seen_norm:
                    seen_norm.add(norm)
                    recalled_units.append(unit)
        return recalled_units

    def deduplicate(
        self,
        text: str,
        *,
        recent_window_limit: int = 8,
        recalled_units: Sequence[str] = (),
    ) -> str:
        """Remove units already present in recent windows or recalled board context."""
        if recent_window_limit <= 0 and not recalled_units:
            return "\n\n".join(dict.fromkeys(markdown_units(text)))

        seen_norm: set[str] = {normalize_board_unit(u) for u in recalled_units if u}
        if recent_window_limit > 0:
            with self._lock:
                recent = self._entries[-recent_window_limit:]
            for entry in recent:
                seen_norm.update(entry.norm_units)

        kept: list[str] = []
        for unit in markdown_units(text):
            norm = normalize_board_unit(unit)
            if norm and norm not in seen_norm:
                seen_norm.add(norm)
                kept.append(unit)
        return "\n\n".join(kept)

    def record(
        self,
        start: float,
        end: float,
        text: str,
        *,
        grid_features: np.ndarray | None = None,
    ) -> BoardEntry | None:
        units = tuple(markdown_units(text))
        if not units:
            return None
        with self._lock:
            entry = BoardEntry(
                entry_id=self._next_id,
                start=float(start),
                end=float(end),
                text=text,
                units=units,
                norm_units=frozenset(normalize_board_unit(u) for u in units),
                grid_features=(
                    grid_features.copy() if grid_features is not None else None
                ),
            )
            self._entries.append(entry)
            self._next_id += 1
            return entry
