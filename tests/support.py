from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from core.agent_types import IPCMethod, RuntimeFrameType
from core.settings_spec import SettingsSpec

ScriptItem = dict[str, Any] | str | Callable[[dict[str, Any]], dict[str, Any]]


class FakeLLM:
    def __init__(self, script: Iterable[ScriptItem] | None = None) -> None:
        self.script: list[ScriptItem] = list(script or [])
        self.calls: list[tuple[IPCMethod, dict[str, Any]]] = []
        self.closed = False
        self._roles: dict[str, tuple[str, dict[str, Any]]] = {}
        for role in (
            "default",
            "compaction",
            "ask_instant",
            "ask_research",
            "note_chunk",
            "note_writer",
            "note_assistant",
            "note_review",
            "board_recognition",
        ):
            self.register_role(
                "fixture",
                role,
                role,
                input=("image",) if role == "board_recognition" else ("text",),
                default_selector="@note_writer" if role == "note_assistant" else None,
            )

    def list_roles(self):
        return [dict(descriptor) for _, descriptor in self._roles.values()]

    def register_role(
        self,
        owner: str,
        role: str,
        title: str,
        *,
        input: tuple[str, ...] = ("text",),
        default_selector: str | None = None,
    ) -> None:
        descriptor = {"id": role, "title": title, "input": list(input)}
        if default_selector is not None:
            descriptor["default_selector"] = default_selector
        self._roles[role] = (owner, descriptor)

    def unregister_roles(self, owner):
        self._roles = {
            role: entry for role, entry in self._roles.items() if entry[0] != owner
        }

    def _next(self, params: dict[str, Any]) -> dict[str, Any]:
        item = self.script.pop(0) if self.script else "done"
        if callable(item):
            return item(params)
        if isinstance(item, str):
            return {"content": item, "finish_reason": "stop", "model": "fake"}
        return item

    def stream(self, method: IPCMethod, *, on_sent=None, **params: Any):
        self.calls.append((method, params))
        if on_sent is not None:
            on_sent()
        if method == IPCMethod.GENERATE:
            result = self._next(params)
            yield {
                "type": RuntimeFrameType.EVENT,
                "name": "llm.delta",
                "data": {"text": result.get("content", "")},
            }
        elif method == IPCMethod.INFO:
            result = {"provider": "fake", "calls": len(self.calls)}
        else:
            result = {}
        yield {"type": RuntimeFrameType.RESULT, "result": result}

    def call(self, method: IPCMethod, **params: Any) -> dict[str, Any]:
        for message in self.stream(method, **params):
            if message["type"] == RuntimeFrameType.RESULT:
                return message["result"]
        raise RuntimeError("Fake runtime returned no result")

    def cancel(self, session_id: str) -> dict[str, Any]:
        return self.call(IPCMethod.CANCEL, session_id=session_id)

    def close(self) -> None:
        self.closed = True


class FakeSettings:
    def __init__(
        self,
        values: dict[str, Any] | None = None,
        *,
        specs: Iterable[SettingsSpec] = (),
    ) -> None:
        self.values = dict(values or {})
        self.specs_map: dict[str, SettingsSpec] = {}
        self.changes: list[tuple[str, Any, Any]] = []
        for spec in specs:
            self.register(spec)

    def register(self, spec: SettingsSpec, *, plugin_id: str = "") -> SettingsSpec:
        self.specs_map[spec.key] = spec
        if spec.key not in self.values:
            self.values[spec.key] = spec.default
        return spec

    def get(self, key: str) -> Any:
        if key in self.values:
            return self.values[key]
        spec = self.specs_map.get(key)
        return spec.default if spec is not None else None

    def set(self, key: str, value: Any) -> Any:
        old = self.get(key)
        self.values[key] = value
        self.changes.append((key, old, value))
        return value

    def reset(self, key: str) -> Any:
        """Drop a stored value so the spec default applies again."""

        old = self.get(key)
        self.values.pop(key, None)
        new = self.get(key)
        if old != new:
            self.changes.append((key, old, new))
        return new

    def set_many(self, values: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for key, value in values.items():
            out[key] = self.set(key, value)
        return out

    def all(self, *, public: bool = False) -> dict[str, Any]:
        return dict(self.values)

    def specs(self) -> list[SettingsSpec]:
        return sorted(self.specs_map.values(), key=lambda s: (s.group, s.order, s.key))


def plugin_context(tmp_path, plugin_id, *, services=None, llm=None):
    import logging

    from core.events import EventBus
    from core.meta import MetaRegistry
    from core.plugin import PluginContext
    from core.scheduler import SchedulerEngine
    from core.services import ServiceRegistry

    registry = ServiceRegistry()
    for name, service in (services or {}).items():
        registry.register(name, service)
    return PluginContext(
        plugin_id=plugin_id,
        data_dir=tmp_path,
        events=EventBus(),
        llm=llm or FakeLLM(),
        services=registry,
        meta=MetaRegistry(),
        logger=logging.getLogger(f"test.{plugin_id}"),
        scheduler=SchedulerEngine(tmp_path),
    )


TEST_MASTER_KEY = "skipper-test-master-key-32-bytes!!"


def seed_authenticated_client(
    runtime: Any,
    client: Any,
    *,
    user_id: str = "u-test-1",
    canvas_user_id: str = "10001",
    login_id: str = "student1",
    display_name: str = "Test Student",
    canvas_token: str = "test-canvas-token",
    is_admin: bool = False,
) -> str:
    """Seed a user & session in central_db and attach the session cookie to TestClient."""
    import secrets

    from core.auth import SESSION_COOKIE_NAME, hash_session_token

    auth = runtime.require_auth()
    encrypted = (
        auth.secret_box.encrypt(canvas_token, aad=f"canvas:{canvas_user_id}")
        if canvas_token
        else ""
    )
    user = runtime.central_db.upsert_canvas_user(
        canvas_user_id,
        login_id=login_id,
        display_name=display_name,
        encrypted_token=encrypted,
        initial_stt=runtime.config.initial_stt_credits,
        initial_llm=runtime.config.initial_llm_credits,
        is_admin=is_admin,
        explicit_user_id=user_id,
    )
    raw_session = secrets.token_urlsafe(32)
    runtime.central_db.create_session(
        hash_session_token(raw_session),
        user["id"],
        ttl_seconds=auth.session_ttl_seconds,
    )
    client.cookies.set(SESSION_COOKIE_NAME, raw_session)
    return str(user["id"])
