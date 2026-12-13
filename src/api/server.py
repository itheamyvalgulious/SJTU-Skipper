from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from config import SHUTDOWN_TIMEOUT
from core.events import Event
from core.runtime import Runtime
from core.services import ServiceNotFound

from .schemas import (
    AgentLogResponse,
    AgentLogSession,
    AgentMessageRequest,
    AskRequest,
    BootstrapResponse,
    ClassDocumentsResponse,
    CollapseRequest,
    CourseTreeResponse,
    DocumentContentResponse,
    LearningUpsertRequest,
    LLMCatalogResponse,
    LLMConfigurationRequest,
    LLMCredentialsRequest,
    LLMDiscoverResponse,
    LLMLoginRequest,
    LLMLoginResponse,
    LLMModelsRequest,
    LLMProviderRequest,
    LLMRoleRequest,
    ManualSourceRequest,
    NoteGenerateRequest,
    PreferenceCreateRequest,
    PreferenceResolveRequest,
    ProviderSaveRequest,
    ReorderPhasesRequest,
    SchedulerState,
    SettingsResponse,
    SettingsUpdateRequest,
    StartClassRequest,
    STTFeedResponse,
    VLMFeedResponse,
)

logger = logging.getLogger("lecture_agent.server")
_MEDIA_HOST_SUFFIXES = (".sjtu.edu.cn",)
_MEDIA_HOSTS = {"sjtu.edu.cn", "live.sjtu.edu.cn", "oc.sjtu.edu.cn"}
_MEDIA_PASSTHROUGH_HEADERS = (
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "last-modified",
    "etag",
    "cache-control",
)


def _safe_component(value: str) -> str:
    if (
        not value
        or value in {".", ".."}
        or "/" in value
        or "\\" in value
        or "\0" in value
    ):
        raise HTTPException(status_code=404, detail="file not found")
    return value


def _allowed_media_url(src: str) -> str:
    parsed = urlsplit(src)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(status_code=400, detail="unsupported media URL")
    if host not in _MEDIA_HOSTS and not host.endswith(_MEDIA_HOST_SUFFIXES):
        raise HTTPException(status_code=400, detail="media host not allowed")
    return src


def _stop_runtime(runtime: Runtime, timeout: float = SHUTDOWN_TIMEOUT) -> None:
    done = threading.Event()

    def stop() -> None:
        try:
            runtime.stop()
        except Exception:
            logger.exception("runtime stop failed")
        finally:
            done.set()

    threading.Thread(target=stop, daemon=True).start()
    if not done.wait(timeout):
        logger.warning("runtime stop still running after %ss", timeout)


def _call(service: Any, method: str, *args: Any, **kwargs: Any) -> Any:
    func = getattr(service, method, None)
    if func is None:
        raise HTTPException(
            status_code=501, detail=f"service method unavailable: {method}"
        )
    try:
        return func(*args, **kwargs)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _service(runtime: Runtime, name: str) -> Any:
    try:
        return runtime.services.require(name)
    except ServiceNotFound as exc:
        raise HTTPException(
            status_code=503, detail=f"service unavailable: {name}"
        ) from exc


def create_app(runtime: Runtime) -> FastAPI:
    clients: set[WebSocket] = set()
    event_loop: asyncio.AbstractEventLoop | None = None

    def publish(event: Event) -> None:
        if event_loop is None:
            return

        async def send() -> None:
            if not clients:
                return
            data = (
                event.get("state")
                if event.type == "scheduler.updated"
                else event.payload
            )
            payload = {"type": event.type, "payload": jsonable_encoder(data)}
            for ws in tuple(clients):
                try:
                    await ws.send_json(payload)
                except (WebSocketDisconnect, OSError, RuntimeError):
                    clients.discard(ws)

        asyncio.run_coroutine_threadsafe(send(), event_loop)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        nonlocal event_loop
        event_loop = asyncio.get_running_loop()
        owns = not runtime.started
        app.state.media_client = httpx2.AsyncClient(
            follow_redirects=True,
            timeout=httpx2.Timeout(30, read=120),
            headers={"User-Agent": "sjtu-skipper/0.1"},
        )
        if owns:
            runtime.start()
        subscriptions = [
            runtime.bus.on(topic, publish, plugin_id="server")
            for topic in (
                "scheduler.updated",
                "scheduler.progress",
                "agent.log.updated",
                "reader.updated",
                "stt.updated",
                "vlm.updated",
                "settings.updated",
                "toast",
            )
        ]
        try:
            yield
        finally:
            for sub in subscriptions:
                try:
                    sub.cancel()
                except Exception:
                    logger.exception("Cannot cancel a server event subscription")
            client = app.state.media_client
            await client.aclose()
            if owns:
                _stop_runtime(runtime)
            event_loop = None

    app = FastAPI(title="Lecture Agent", version="0.2.0", lifespan=lifespan)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "started": runtime.started}

    @app.get("/api/bootstrap", response_model=BootstrapResponse)
    def bootstrap() -> Any:
        inp = runtime.services.get("input")
        classes = _call(inp, "get_classes") if inp else []
        return {
            "plugins": list(runtime.plugins.loaded),
            "classes": classes,
            "scheduler": jsonable_encoder(runtime.scheduler.snapshot()),
        }

    @app.get("/api/scheduler/state", response_model=SchedulerState)
    def scheduler_state() -> Any:
        return runtime.scheduler.snapshot()

    @app.post("/api/scheduler/phases/reorder", response_model=SchedulerState)
    def reorder(req: ReorderPhasesRequest) -> Any:
        return _call(runtime.scheduler, "reorder_phases", req.order)

    @app.post("/api/scheduler/phases/{class_id}/{phase}/cancel")
    def cancel_phase(class_id: str, phase: str) -> Any:
        return _call(runtime.scheduler, "cancel_phase", class_id, phase)

    @app.delete("/api/scheduler/classes/{class_id}/phases/{phase}/output")
    def clear_output(class_id: str, phase: str) -> dict[str, bool]:
        _safe_component(class_id)
        _safe_component(phase)
        try:
            runtime.scheduler.clear_phase_output(class_id, phase)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.get(
        "/api/input/tree",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
    )
    def input_tree() -> Any:
        return _call(_service(runtime, "input"), "get_tree")

    @app.post(
        "/api/input/refresh",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
    )
    def input_refresh() -> Any:
        return _call(_service(runtime, "input"), "refresh_tree")

    @app.get(
        "/api/input/courses/{course_id}/classes",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
    )
    def input_course_classes(course_id: str) -> Any:
        return _call(_service(runtime, "input"), "get_course_classes", course_id)

    @app.get("/api/input/classes/{class_id}")
    def input_class(class_id: str, resolve_media: bool = True) -> Any:
        _safe_component(class_id)
        return _call(_service(runtime, "input"), "get_class", class_id, resolve_media)

    @app.get("/api/input/classes/{class_id}/media")
    def input_local_media(class_id: str, part: int = 0) -> FileResponse:
        _safe_component(class_id)
        path = runtime.data_dir / "classes" / class_id / "meta.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Class not found")
        sources = json.loads(path.read_text("utf-8")).get("sources", [])
        if part < 0 or part >= len(sources):
            raise HTTPException(status_code=404, detail="Media part not found")
        source = str(sources[part])
        if source.startswith(("http://", "https://")):
            raise HTTPException(status_code=404, detail="No local media file")
        media = Path(source).expanduser().resolve()
        if not media.is_file():
            raise HTTPException(status_code=404, detail="Media file not found")
        return FileResponse(media)

    @app.post("/api/prepare/classes/{class_id}/start")
    def prepare_start(class_id: str, req: StartClassRequest) -> Any:
        _safe_component(class_id)
        return _call(
            _service(runtime, "prepare"), "start_class", class_id, req.auto_note
        )

    @app.post("/api/prepare/manual")
    def prepare_manual(req: ManualSourceRequest) -> Any:
        return _call(_service(runtime, "prepare"), "create_manual", **req.model_dump())

    @app.get(
        "/api/reader/documents/{class_id}",
        response_model=ClassDocumentsResponse,
        response_model_exclude_none=True,
    )
    def documents(class_id: str) -> Any:
        return _call(_service(runtime, "reader"), "list_documents", class_id)

    @app.get("/api/reader/content", response_model=DocumentContentResponse)
    def content(
        class_id: str,
        source_kind: str,
        phase: str,
        path: str,
        step_id: str | None = None,
    ) -> Any:
        return _call(
            _service(runtime, "reader"),
            "get_content",
            class_id,
            source_kind,
            phase,
            path,
            step_id=step_id,
        )

    @app.post("/api/notes/{class_id}/generate")
    def generate_notes(class_id: str, req: NoteGenerateRequest) -> Any:
        return _call(
            _service(runtime, "notes"), "generate", class_id, **req.model_dump()
        )

    @app.post("/api/ask/{class_id}")
    def ask(class_id: str, req: AskRequest) -> Any:
        return _call(_service(runtime, "ask"), "ask", class_id, req.model_dump())

    @app.post("/api/ask/{class_id}/{qa_id}/collapse")
    def collapse(class_id: str, qa_id: str, req: CollapseRequest) -> Any:
        return _call(
            _service(runtime, "ask"),
            "toggle_collapse",
            class_id,
            qa_id,
            req.collapsed,
        )

    @app.delete("/api/ask/{class_id}/{qa_id}")
    def delete_qa(class_id: str, qa_id: str) -> Any:
        return _call(_service(runtime, "ask"), "delete_qa", class_id, qa_id)

    @app.get("/api/stt/{class_id}", response_model=STTFeedResponse)
    def stt_feed(class_id: str) -> Any:
        return _call(_service(runtime, "stt"), "get_feed", class_id)

    @app.get("/api/vlm/{class_id}", response_model=VLMFeedResponse)
    def vlm_feed(class_id: str) -> Any:
        return _call(_service(runtime, "vlm"), "get_feed", class_id)

    @app.get("/api/settings", response_model=SettingsResponse)
    def settings_get() -> Any:
        settings = _service(runtime, "settings")
        groups: dict[str, list[dict[str, Any]]] = {}
        for item in _call(settings, "schema"):
            groups.setdefault(item["group"], []).append(item)
        return {
            "groups": [
                {"name": name, "items": items} for name, items in groups.items()
            ],
            "values": _call(settings, "all", public=True),
        }

    @app.put("/api/settings", response_model=SettingsResponse)
    def settings_put(req: SettingsUpdateRequest) -> Any:
        _call(_service(runtime, "settings"), "update_values", req.values)
        return settings_get()

    @app.get(
        "/api/llm/catalog",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
    )
    def llm_catalog() -> Any:
        return _call(_service(runtime, "llm"), "catalog")

    @app.put(
        "/api/llm/configuration",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
    )
    def llm_configure(req: LLMConfigurationRequest) -> Any:
        return _call(_service(runtime, "llm"), "configure", req.models, req.roles)

    @app.post(
        "/api/llm/providers",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
    )
    def llm_provider_save(req: ProviderSaveRequest) -> Any:
        definition = req.model_dump(exclude_unset=True, exclude={"id"})
        _call(_service(runtime, "llm"), "set_provider", req.id, **definition)
        return llm_catalog()

    @app.delete(
        "/api/llm/providers/{provider_id}",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
    )
    def llm_provider_remove(provider_id: str) -> Any:
        _call(_service(runtime, "llm"), "remove_provider", provider_id)
        return llm_catalog()

    @app.post(
        "/api/llm/discover",
        response_model=LLMDiscoverResponse,
        response_model_exclude_unset=True,
    )
    def llm_discover(req: LLMProviderRequest) -> Any:
        return _call(_service(runtime, "llm"), "discover", req.provider)

    @app.put(
        "/api/llm/models",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
    )
    def llm_models(req: LLMModelsRequest) -> Any:
        models = [model.model_dump(exclude_unset=True) for model in req.models]
        _call(_service(runtime, "llm"), "set_models", req.provider, models)
        return llm_catalog()

    @app.put(
        "/api/llm/roles",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
    )
    def llm_roles(req: LLMRoleRequest) -> Any:
        _call(_service(runtime, "llm"), "set_role", req.role, req.selector)
        return llm_catalog()

    @app.post("/api/llm/credentials")
    def llm_credentials(req: LLMCredentialsRequest) -> Any:
        return _call(
            _service(runtime, "llm"), "set_credentials", req.provider, req.api_key
        )

    @app.delete("/api/llm/credentials/{provider}")
    def llm_credentials_delete(provider: str) -> Any:
        return _call(_service(runtime, "llm"), "delete_credentials", provider)

    @app.post("/api/llm/opencode/login", response_model=LLMLoginResponse)
    def llm_login(req: LLMLoginRequest) -> Any:
        return _call(
            _service(runtime, "llm"),
            "opencode_login",
            req.provider,
            force=req.force,
        )

    @app.delete("/api/llm/opencode/login", response_model=LLMLoginResponse)
    def llm_login_cancel() -> Any:
        return _call(_service(runtime, "llm"), "opencode_cancel")

    @app.get("/api/learning")
    def learning_get(q: str = "") -> Any:
        service = _service(runtime, "learning")
        if q.strip():
            return _call(service, "search", q)
        return [
            {
                "id": record.id,
                "topic": record.assessment.topic,
                "level": record.assessment.level.value,
                "evidence": record.assessment.evidence,
            }
            for record in _call(service, "records")
        ]

    @app.post("/api/learning")
    def learning_put(req: LearningUpsertRequest) -> Any:
        return _call(_service(runtime, "learning"), "upsert", **req.model_dump())

    @app.delete("/api/learning/{record_id}")
    def learning_delete(record_id: str) -> Any:
        return _call(_service(runtime, "learning"), "delete", record_id)

    @app.post("/api/learning/rebuild")
    def learning_rebuild() -> Any:
        return _call(_service(runtime, "learning"), "rebuild")

    @app.get("/api/preferences")
    def preferences_get() -> Any:
        return _call(_service(runtime, "preference"), "list_all")

    @app.post("/api/preferences")
    def preferences_post(req: PreferenceCreateRequest) -> Any:
        return _call(_service(runtime, "preference"), "create", **req.model_dump())

    @app.post("/api/preferences/{pref_id}/resolve")
    def preferences_resolve(pref_id: str, req: PreferenceResolveRequest) -> Any:
        return _call(_service(runtime, "preference"), "resolve", pref_id, req.accept)

    @app.delete("/api/preferences/{pref_id}")
    def preferences_delete(pref_id: str) -> Any:
        return _call(_service(runtime, "preference"), "delete", pref_id)

    @app.get("/api/agent/logs", response_model=list[AgentLogSession])
    def agent_logs() -> Any:
        return _call(_service(runtime, "agent"), "list_logs")

    @app.get(
        "/api/agent/logs/{session_id}",
        response_model=AgentLogResponse,
        response_model_exclude_none=True,
    )
    def agent_log(session_id: str) -> Any:
        _safe_component(session_id)
        return _call(_service(runtime, "agent"), "get_log", session_id)

    @app.post("/api/agent/logs/{session_id}/message")
    def agent_message(session_id: str, req: AgentMessageRequest) -> Any:
        _safe_component(session_id)
        return _call(
            _service(runtime, "agent"),
            "send_message",
            session_id,
            req.agent_id,
            req.message,
        )

    @app.api_route("/api/media", methods=["GET", "HEAD"])
    async def media(src: str, request: Request) -> StreamingResponse:
        client = request.app.state.media_client
        headers = {
            k: request.headers[k] for k in ("range", "if-range") if k in request.headers
        }
        try:
            upstream = await client.send(
                client.build_request(
                    request.method, _allowed_media_url(src), headers=headers
                ),
                stream=True,
            )
        except httpx2.HTTPError as exc:
            raise HTTPException(status_code=502, detail="media relay failed") from exc
        passthrough = {
            k: upstream.headers[k]
            for k in _MEDIA_PASSTHROUGH_HEADERS
            if k in upstream.headers
        }
        if request.method == "HEAD":
            await upstream.aclose()
            return StreamingResponse(
                iter(()), status_code=upstream.status_code, headers=passthrough
            )
        return StreamingResponse(
            upstream.aiter_bytes(),
            status_code=upstream.status_code,
            headers=passthrough,
            background=BackgroundTask(upstream.aclose),
        )

    @app.get("/api/files/{class_id}/{phase}/{subpath:path}")
    def files(
        class_id: str, phase: str, subpath: str, step_id: str | None = None
    ) -> Response:
        _safe_component(class_id)
        _safe_component(phase)
        if (
            any(part in {"", ".", ".."} for part in Path(subpath).parts)
            or "\\" in subpath
            or "\0" in subpath
        ):
            raise HTTPException(status_code=404, detail="file not found")
        relative = Path(subpath)
        graph = (
            phase == "note"
            and relative.parent == Path("tikz-graphs")
            and relative.suffix == ".svg"
        )
        headers = None
        if graph:
            headers = {
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            }
        if step_id:
            data = runtime.scheduler.read_draft(class_id, phase, step_id, subpath)
            if data is None:
                raise HTTPException(status_code=404, detail="draft not found")
            return Response(
                data,
                media_type="image/svg+xml" if graph else "application/octet-stream",
                headers=headers,
            )
        root = (runtime.data_dir / "classes" / class_id / "phases" / phase).resolve()
        path = (root / subpath).resolve()
        if not str(path).startswith(str(root) + "/") or not path.is_file():
            raise HTTPException(status_code=404, detail="file not found")
        return FileResponse(
            path, media_type="image/svg+xml" if graph else None, headers=headers
        )

    @app.websocket("/ws")
    async def websocket(ws: WebSocket) -> None:
        await ws.accept()
        clients.add(ws)
        try:
            await ws.send_json(
                {
                    "type": "scheduler.updated",
                    "payload": jsonable_encoder(runtime.scheduler.snapshot()),
                }
            )
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            clients.discard(ws)

    return app
