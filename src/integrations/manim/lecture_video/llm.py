"""Standard-library OpenAI-compatible transport; no provider-specific parameters."""

import base64
import json
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path

from .progress import activity, report
from .storage import digest, read, write

DEFAULT_MAX_CALLS = 35


@dataclass
class Settings:
    mock: bool = False
    base_url: str = ""
    model: str = ""
    timeout: int = 180
    retries: int = 2
    max_calls: int = DEFAULT_MAX_CALLS
    max_tokens: int = 65536
    reasoning_effort: str | None = None
    auto_recover: bool = False
    workers: int | str = 1
    budget_policy: str = "fixed"
    max_execution_repairs: int = 8

    def __post_init__(self):
        if self.budget_policy not in ("fixed", "delivery"):
            raise ValueError("Unknown budget policy")
        if self.max_calls <= 0 or self.max_execution_repairs < 0:
            raise ValueError("Invalid call or execution repair budget")

    def generation_config(self):
        return {
            key: getattr(self, key)
            for key in ("mock", "base_url", "model", "max_tokens", "reasoning_effort")
        }

    @classmethod
    def environment(cls, **kwargs):
        return cls(
            base_url=os.getenv("DEEPSEEK_BASE_URL", ""),
            model=os.getenv("DEEPSEEK_MODEL", ""),
            **kwargs,
        )


class IncompleteResponse(RuntimeError):
    def __init__(self, message, reason):
        super().__init__(message)
        self.reason = reason


class BudgetExceeded(RuntimeError):
    pass


class OptionalBudgetSkipped(RuntimeError):
    """Optional review was skipped; this must not prevent mechanical delivery."""


class TransientAPIError(RuntimeError):
    """Transport/rate/service failure eligible for worker-level checkpoint retry."""


class GenerationTimeout(TransientAPIError):
    """The application runtime's deadline expired before a full reply."""

    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(f"模型请求超过 {seconds:g} 秒。")


def optional_work_allowed(settings, ledger, reserve=0):
    return (
        settings.budget_policy == "fixed" or len(ledger) + reserve < settings.max_calls
    )


class Client:
    ledger_lock = threading.RLock()

    def __init__(self, settings, cache, ledger, save, *, transport=None):
        self.settings, self.cache, self.ledger, self.save = (
            settings,
            cache,
            ledger,
            save,
        )
        self.transport = transport
        if not settings.mock and transport is None:
            if not all(
                (settings.base_url, settings.model, os.getenv("DEEPSEEK_API_KEY"))
            ):
                raise RuntimeError(
                    "Missing DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL; use --mock for offline plumbing only"
                )
            if not settings.base_url.startswith("https://"):
                raise RuntimeError("API endpoint must use HTTPS")

    def request(self, payload):
        if self.transport is not None:
            return self.transport(payload, timeout=self.settings.timeout)
        request = urllib.request.Request(
            self.settings.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + os.environ["DEEPSEEK_API_KEY"],
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=self.settings.timeout) as response:
            return json.load(response)

    def call(self, stage, system, data, images=None):
        # JSON is a named data envelope, not a prompt formatting/interpolation engine.
        user_content = json.dumps(data, ensure_ascii=False)
        if images:
            blocks = [{"type": "text", "text": user_content}]
            for item in images:
                raw = Path(item["path"]).read_bytes()
                if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("Review images must be actual PNG files")
                blocks.extend(
                    [
                        {"type": "text", "text": item["label"]},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64,"
                                + base64.b64encode(raw).decode(),
                                "detail": "high",
                            },
                        },
                    ]
                )
            user_content = blocks
        payload = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": self.settings.max_tokens,
        }
        if len(json.dumps(payload).encode()) > 47 * 1024 * 1024:
            raise ValueError("Multimodal request exceeds local 47 MiB limit")
        if self.settings.reasoning_effort is not None:
            payload["reasoning_effort"] = self.settings.reasoning_effort
        key = digest(
            {
                "protocol": 1,
                "stage": stage,
                "settings": self.settings.generation_config(),
                "payload": payload,
            }
        )
        path = self.cache / (key + ".json")
        if path.exists():
            cached = json.loads(read(path))
            if digest(cached["text"].encode()) == cached["hash"]:
                report(f"API {stage}: cache hit")
                return cached["text"]
        for attempt in range(self.settings.retries + 1):
            with self.ledger_lock:
                used = len(self.ledger)
                extension = None
                limit = self.settings.max_calls
                if used >= limit:
                    if self.settings.budget_policy == "fixed":
                        raise BudgetExceeded(
                            "Run call budget exhausted; increase --max-calls explicitly to resume"
                        )
                    if stage == "visual-review":
                        raise OptionalBudgetSkipped(
                            "Soft budget reached; additional visual review skipped to prioritize delivery"
                        )
                    limit += ((used - limit) // 10 + 1) * 10
                    if (used - self.settings.max_calls) % 10 == 0:
                        extension = {
                            "previous": limit - 10,
                            "current": limit,
                            "stage": stage,
                        }
                        report(
                            f"Automatic delivery allowance: {limit - 10} -> {limit}; no user action required"
                        )
                record = {
                    "stage": stage,
                    "attempt": attempt,
                    "mode": "mock" if self.settings.mock else "live",
                    "status": "started",
                    "max_tokens": self.settings.max_tokens,
                    "reasoning_effort": self.settings.reasoning_effort,
                    "started_at": datetime.now().astimezone().isoformat(),
                }
                if extension:
                    record["budget_extension"] = extension
                entry = dict(record)
                self.ledger.append(entry)
                self.save()  # Record attempted requests even if interrupted.
            start = time.monotonic()
            retryable = False
            try:
                if self.settings.mock:
                    from .mock import reply

                    content = reply(stage, data)
                else:
                    with activity(
                        f"API {stage} call {len(self.ledger)}/{limit} (timeout {self.settings.timeout}s)"
                    ):
                        body = self.request(payload)
                    choice = body["choices"][0]
                    reason = choice.get("finish_reason")
                    record["usage"] = body.get("usage", {})
                    record["finish_reason"] = reason
                    record["response_id"] = body.get("id")
                    content = choice.get("message", {}).get("content")
                    if reason != "stop":
                        diagnostic = (
                            self.cache
                            / "incomplete"
                            / f"{key}-{len(self.ledger):04}.json"
                        )
                        # Retain only the answer and diagnostics, never reasoning_content or request credentials.
                        write(
                            diagnostic,
                            {
                                "stage": stage,
                                "finish_reason": reason,
                                "usage": record["usage"],
                                "response_id": record["response_id"],
                                "partial_content": content,
                            },
                        )
                        record["diagnostic_file"] = str(diagnostic)
                        hint = (
                            "Generation/context limit reached; increase --max-tokens or adjust --reasoning-effort."
                            if reason == "length"
                            else "Inspect the recorded finish_reason; token increases may not help."
                        )
                        if reason == "length" and stage in (
                            "manim-generation",
                            "error-repair",
                        ):
                            hint = (
                                "Generation/context limit reached; use render --scene ID --code-max-tokens N "
                                "to raise only this scene budget, preserving approved planning settings."
                            )
                        raise IncompleteResponse(
                            f"Incomplete model response at {stage}: finish_reason={reason!r}, "
                            f"max_tokens={self.settings.max_tokens}. {hint} See {diagnostic}",
                            reason,
                        )
                if not isinstance(content, str) or not content.strip():
                    raise RuntimeError("Empty model response")
                record["status"] = "complete"
                write(path, {"text": content, "hash": digest(content.encode())})
                return content
            except GenerationTimeout as exc:
                stage_label = {
                    "course-understanding": "课程大纲",
                    "concise-director": "精简分镜",
                }.get(stage, stage)
                message = f"{stage_label}阶段的模型请求超过 {exc.seconds:g} 秒。已保存成功的阶段，可继续生成。"
                record["error"] = message
                raise TransientAPIError(message) from exc
            except urllib.error.HTTPError as exc:
                record["error"] = f"HTTP {exc.code}"
                retryable = exc.code in (408, 429, 500, 502, 503, 504)
            except (
                urllib.error.URLError,
                TimeoutError,
                ConnectionError,
                IncompleteRead,
                RemoteDisconnected,
            ) as exc:
                record["error"] = (
                    f"Transport interrupted ({type(exc).__name__}); incomplete response not cached"
                )
                retryable = True
            except (RuntimeError, ValueError, KeyError, IndexError, TypeError) as exc:
                record["error"] = str(exc)
                if isinstance(exc, IncompleteResponse):
                    raise
                raise RuntimeError(record["error"]) from exc
            finally:
                record["finished_at"] = datetime.now().astimezone().isoformat()
                record["elapsed_seconds"] = round(time.monotonic() - start, 3)
                if record["status"] != "complete":
                    record["status"] = "failed"
                with self.ledger_lock:
                    entry.update(record)
                    self.save()
            if not retryable or attempt == self.settings.retries:
                error = TransientAPIError if retryable else RuntimeError
                raise error(record.get("error", "API request failed"))
            report(
                f"API {stage}: retrying transient failure ({attempt + 1}/{self.settings.retries}); total call cap applies"
            )
            time.sleep(min(2**attempt, 8))
