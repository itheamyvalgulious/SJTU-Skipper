from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from core.file_access import path_lock


@dataclass(frozen=True, slots=True)
class UsageTotal:
    role: str = ""
    provider: str = ""
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float | None = None
    has_unknown_price: bool = False
    counted_calls: int = 0
    has_uncounted_calls: bool = False

    def add(self, other: UsageTotal) -> UsageTotal:
        cost = self.cost_usd
        if other.cost_usd is not None:
            cost = (cost or 0.0) + other.cost_usd
        return replace(
            self,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            cost_usd=cost,
            has_unknown_price=self.has_unknown_price or other.has_unknown_price,
            counted_calls=self.counted_calls + other.counted_calls,
            has_uncounted_calls=self.has_uncounted_calls or other.has_uncounted_calls,
        )


class UsageStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "llm-usage"

    @staticmethod
    def _read(path: Path) -> list[UsageTotal]:
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        for record in records:
            if "counted_calls" not in record:
                record["has_uncounted_calls"] = True
        return [UsageTotal(**record) for record in records]

    def record(self, frame: Mapping[str, Any]) -> None:
        class_id = frame["class_id"]
        name = (
            f"class-{quote(class_id, safe='')}"
            if class_id is not None
            else "unassigned"
        )
        path = self.path / f"{name}.json"
        usage = UsageTotal(
            role=frame["role"],
            provider=frame["provider"],
            model=frame["model"],
            input_tokens=frame["input_tokens"],
            output_tokens=frame["output_tokens"],
            cache_read_tokens=frame["cache_read_tokens"],
            cache_write_tokens=frame["cache_write_tokens"],
            cost_usd=frame["cost_usd"],
            has_unknown_price=frame["cost_usd"] is None,
            counted_calls=1,
        )
        with path_lock(path):
            totals = self._read(path)
            for index, total in enumerate(totals):
                if (total.role, total.provider, total.model) == (
                    usage.role,
                    usage.provider,
                    usage.model,
                ):
                    totals[index] = total.add(usage)
                    break
            else:
                totals.append(usage)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            try:
                temporary.write_text(
                    json.dumps([asdict(total) for total in totals]), encoding="utf-8"
                )
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)

    def totals(self) -> list[tuple[str | None, list[UsageTotal]]]:
        groups = [
            (unquote(path.stem.removeprefix("class-")), self._read(path))
            for path in sorted(self.path.glob("class-*.json"), reverse=True)
        ]
        if unassigned := self._read(self.path / "unassigned.json"):
            groups.append((None, unassigned))
        return groups
