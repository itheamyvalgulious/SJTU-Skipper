from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2
from fastapi import (
    Depends,
    FastAPI,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette._utils import get_route_path
from starlette.background import BackgroundTask
from starlette.requests import HTTPConnection

from config import SHUTDOWN_TIMEOUT
from core.auth import (
    SESSION_COOKIE_NAME,
    AuthError,
    ScopeForbiddenError,
)
from core.config_store import ConfigConflict
from core.context import (
    require_user_id,
    user_classes_dir,
    user_context,
    user_root_dir,
    user_scope_dir,
)
from core.db import CreditBucket
from core.events import Event
from core.permissions import RoleConflict
from core.quota import QuotaExceededError
from core.runtime import Runtime
from core.scheduler import PhaseKey, Scope
from core.services import ServiceNotFound
from core.workspace import checked_path
from plugins.input.plugin import owned_upload
from plugins.telemetry.config import TelemetryConfig

from .schemas import (
    AdminCreditAdjustRequest,
    AgentLogResponse,
    AgentLogSession,
    AgentMessageRequest,
    AskRequest,
    AuthLoginRequest,
    AuthSessionResponse,
    BootstrapResponse,
    CanvasSyncMaterialsRequest,
    ClassDocumentsResponse,
    CollapseRequest,
    CourseTreeResponse,
    CreditBalances,
    DocumentContentResponse,
    EmailCodeRequest,
    EmailCodeResponse,
    EmailLoginRequest,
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
    PlatformLLMUpdateRequest,
    PreferenceCreateRequest,
    PreferenceResolveRequest,
    ProviderSaveRequest,
    ReorderPhasesRequest,
    RoleMatrixRequest,
    SchedulerState,
    SemesterReviewRequest,
    SettingsResponse,
    SettingsUpdateRequest,
    StartClassRequest,
    STTFeedResponse,
    UserInfo,
    UserRolesRequest,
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
_PUBLIC_API_PATHS = frozenset(
    {
        "/api/health",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/email/send-code",
        "/api/auth/email/login",
    }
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


def _http_url(src: str) -> httpx2.URL:
    try:
        url = httpx2.URL(src)
    except httpx2.InvalidURL as exc:
        raise HTTPException(400, detail="Invalid media URL") from exc
    if url.scheme not in {"http", "https"} or not url.host or url.userinfo:
        raise HTTPException(400, detail="Invalid media URL")
    return url


def _allowed_media_url(src: str) -> httpx2.URL:
    url = _http_url(src)
    if url.host not in _MEDIA_HOSTS and not url.host.endswith(_MEDIA_HOST_SUFFIXES):
        raise HTTPException(400, detail="Media host not allowed")
    return url


def _data_path(root: Path, path: Path) -> Path:
    try:
        return checked_path(root, path)
    except ValueError as exc:
        raise HTTPException(404, detail="File not found") from exc


def _filter_phase(phase: dict[str, Any], granted: frozenset[str]) -> None:
    if phase.get("phase") != "prepare" or "input.media.read" in granted:
        return
    meta = phase.get("meta", {})
    for key in ("sources", "videos", "live_id", "stream_parts", "parts"):
        meta.pop(key, None)


def _scheduler_state(snapshot: Any, granted: frozenset[str]) -> dict[str, Any]:
    state = snapshot.model_dump(mode="json")
    for phase in state["phases"]:
        _filter_phase(phase, granted)
        for group in phase.get("groups") or ():
            for step in group.get("steps") or ():
                step["reads"] = []
                step["writes"] = []
    return state


def _prepare_result(result: dict[str, Any], request: Request) -> dict[str, Any]:
    if "scheduler.state.read" not in request.state.permissions:
        result.pop("phase", None)
    elif "phase" in result:
        _filter_phase(result["phase"], request.state.permissions)
    return result


@dataclass(slots=True)
class _Client:
    uid: str
    expires: int
    revision: int = -1
    granted: frozenset[str] = frozenset()
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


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
    except (ScopeForbiddenError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except QuotaExceededError as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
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


def _assert_scope(runtime: Runtime, scope_kind: str, scope_id: str) -> str:
    uid = require_user_id()
    auth = runtime.auth
    try:
        auth.assert_scope_access(uid, scope_kind, scope_id)
    except ScopeForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return uid


def create_app(runtime: Runtime) -> FastAPI:
    auth = runtime.auth
    clients: dict[WebSocket, _Client] = {}
    event_loop: asyncio.AbstractEventLoop | None = None
    topics = {
        "scheduler.updated": "scheduler.state.read",
        "scheduler.progress": "scheduler.state.read",
        "agent.log.updated": "agent.log.read",
        "manim.log.updated": "manim_video.lecture.read",
        "reader.updated": "reader.document.read",
        "stt.updated": "stt.transcript.read",
        "vlm.updated": "vlm.board.read",
        "settings.updated": "settings.personal.read",
        "quota.updated": "account.quota.read",
        "toast": "account.login",
        "access.updated": "account.login",
    }

    async def authorized(ws: WebSocket, client: _Client) -> bool:
        if ws not in clients:
            return False
        if time.time() >= client.expires:
            clients.pop(ws, None)
            await ws.close(code=4401)
            return False
        with policy.lock:
            if client.revision != policy.revision:
                user = runtime.central_db.get_user(client.uid)
                client.granted = (
                    policy.granted(frozenset(user["roles"])) if user else frozenset()
                )
                client.revision = policy.revision
        if "account.login" not in client.granted:
            clients.pop(ws, None)
            await ws.close(code=4403)
            return False
        return True

    async def send(event: Event) -> None:
        data = dict(event.payload)
        target = data.pop("user_id", None)
        if target is None and event.type not in {
            "access.updated",
            "settings.updated",
            "scheduler.updated",
        }:
            return
        payload = (
            jsonable_encoder(data)
            if target
            and event.type
            not in {"access.updated", "scheduler.updated", "settings.updated"}
            else {}
        )
        snapshots = {}
        for ws, client in list(clients.items()):
            uid = client.uid
            if target is not None and target != uid:
                continue
            try:
                async with client.lock:
                    if (
                        not await authorized(ws, client)
                        or topics[event.type] not in client.granted
                    ):
                        continue
                    if event.type == "scheduler.updated":
                        key = (uid, client.revision)
                        if key not in snapshots:
                            snapshots[key] = await asyncio.to_thread(
                                lambda u=uid, g=client.granted: _scheduler_state(
                                    runtime.scheduler.user_snapshot(u), g
                                )
                            )
                        payload = snapshots[key]
                    await ws.send_json({"type": event.type, "payload": payload})
            except (WebSocketDisconnect, OSError, RuntimeError):
                clients.pop(ws, None)

    def publish(event: Event) -> None:
        if event_loop is not None:
            asyncio.run_coroutine_threadsafe(send(event), event_loop)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        nonlocal event_loop
        event_loop = asyncio.get_running_loop()
        owns = not runtime.started
        app.state.media_client = httpx2.AsyncClient(
            timeout=httpx2.Timeout(30, read=120),
            headers={"User-Agent": "sjtu-skipper/0.2"},
        )
        if owns:
            runtime.start()
        subscriptions = [
            runtime.bus.on(topic, publish, plugin_id="server") for topic in topics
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

    policy = runtime.permissions
    guards = set()

    def require_permissions(*names: str):
        required = frozenset(names)

        async def check(request: Request) -> None:
            if not required <= request.state.permissions:
                raise HTTPException(403)
            request.state.required = required

        guards.add(check)
        return check

    async def check_declaration(connection: HTTPConnection) -> None:
        if connection.scope["type"] != "http":
            return
        route = connection.scope["route"]
        if route.path in _PUBLIC_API_PATHS or not route.path.startswith("/api"):
            return
        if not any(dep.dependency in guards for dep in route.dependencies):
            raise HTTPException(403)

    app = FastAPI(
        title="Lecture Agent",
        version="0.2.0",
        lifespan=lifespan,
        dependencies=[Depends(check_declaration)],
    )
    app.add_middleware(
        GZipMiddleware,
        minimum_size=1024,
        compresslevel=6,
        exclude_content_types=("text/event-stream", "video/*", "audio/*"),
    )

    @app.exception_handler(ConfigConflict)
    @app.exception_handler(RoleConflict)
    async def conflict(request: Request, exc: ConfigConflict | RoleConflict):
        return JSONResponse({"detail": "配置已变更．"}, status_code=409)

    @contextmanager
    def editing(request: Request):
        with policy.lock:
            operator = runtime.central_db.get_user(request.state.user["id"])
            if not operator or not request.state.required.union(
                {"account.login"}
            ) <= policy.granted(frozenset(operator["roles"])):
                raise HTTPException(403)
            try:
                yield
            except ValueError as exc:
                raise HTTPException(422, detail=str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(404) from exc
            except OSError as exc:
                raise HTTPException(500) from exc

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = get_route_path(request.scope)
        if not path.startswith("/api") or path in _PUBLIC_API_PATHS:
            return await call_next(request)
        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
        with policy.lock:
            user = auth.authenticate_token(raw_token)
            granted = policy.granted(frozenset(user["roles"])) if user else frozenset()
        if user is None:
            return JSONResponse(
                {"detail": "未登录或会话已过期，请使用 Canvas Token 登录。"},
                status_code=401,
            )
        if "account.login" not in granted:
            response = JSONResponse({"detail": "无登录权限．"}, status_code=403)
            response.delete_cookie(SESSION_COOKIE_NAME)
            return response
        request.state.permissions = granted
        request.state.user = user
        with user_context(user["id"]):
            return await call_next(request)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True}

    # ----------------------------------------------------------- Auth & Quota

    @app.post("/api/auth/login", response_model=AuthSessionResponse)
    def auth_login(req: AuthLoginRequest, response: Response) -> Any:
        try:
            raw_session, data = auth.login(
                req.canvas_token,
                canvas_base_url=req.canvas_base_url,
            )
        except AuthError as exc:
            if exc.status_code == 403:
                denied = JSONResponse({"detail": str(exc)}, status_code=403)
                denied.delete_cookie(SESSION_COOKIE_NAME)
                return denied
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        inputs = runtime.services.get("input")
        if inputs is not None:
            inputs.reset_account(data["user"]["id"])

        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=raw_session,
            max_age=auth.session_ttl_seconds,
            httponly=True,
            secure=bool(runtime.config.cookie_secure),
            samesite="lax",
            path="/",
        )
        return data

    @app.post("/api/auth/email/send-code", response_model=EmailCodeResponse)
    def auth_email_send_code(req: EmailCodeRequest) -> Any:
        try:
            return auth.send_email_code(req.email)
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/auth/email/login", response_model=AuthSessionResponse)
    def auth_email_login(req: EmailLoginRequest, response: Response) -> Any:
        try:
            raw_session, data = auth.login_with_email(req.email, req.code)
        except AuthError as exc:
            if exc.status_code == 403:
                denied = JSONResponse({"detail": str(exc)}, status_code=403)
                denied.delete_cookie(SESSION_COOKIE_NAME)
                return denied
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        inputs = runtime.services.get("input")
        if inputs is not None:
            inputs.reset_account(data["user"]["id"])

        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=raw_session,
            max_age=auth.session_ttl_seconds,
            httponly=True,
            secure=bool(runtime.config.cookie_secure),
            samesite="lax",
            path="/",
        )
        return data

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            httponly=True,
            secure=bool(runtime.config.cookie_secure),
            samesite="lax",
            path="/",
        )
        return {"ok": True}

    @app.get(
        "/api/auth/me",
        response_model=AuthSessionResponse,
        dependencies=[Depends(require_permissions("account.login"))],
    )
    def auth_me(request: Request) -> Any:
        user = request.state.user
        granted = request.state.permissions
        return {
            "user": user,
            "permissions": sorted(granted),
            "credits": runtime.quota.get_balances(user["id"])
            if "account.quota.read" in granted
            else None,
        }

    @app.get(
        "/api/quota",
        response_model=CreditBalances,
        dependencies=[Depends(require_permissions("account.quota.read"))],
    )
    def quota_get() -> Any:
        uid = require_user_id()
        return runtime.quota.get_balances(uid)

    @app.get(
        "/api/admin/settings",
        response_model=SettingsResponse,
        dependencies=[
            Depends(require_permissions("admin.panel.open", "admin.settings.read"))
        ],
    )
    def admin_settings_get(request: Request) -> Any:
        settings = _service(runtime, "settings")
        groups: dict[str, list[dict[str, Any]]] = {}
        for item in _call(settings, "schema", scope="server"):
            groups.setdefault(item["group"], []).append(item)
        return {
            "groups": [
                {"name": name, "items": items} for name, items in groups.items()
            ],
            "values": _call(settings, "all", scope="server"),
        }

    @app.put(
        "/api/admin/settings",
        response_model=SettingsResponse,
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open", "admin.settings.read", "admin.settings.write"
                )
            )
        ],
    )
    def admin_settings_put(req: SettingsUpdateRequest, request: Request) -> Any:
        with editing(request):
            try:
                _call(_service(runtime, "settings"), "update_server_values", req.values)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return admin_settings_get(request)

    @app.get(
        "/api/admin/platform-llm",
        dependencies=[
            Depends(require_permissions("admin.panel.open", "admin.llm.read"))
        ],
    )
    def admin_platform_llm_get(request: Request) -> Any:
        return _call(_service(runtime, "llm"), "get_platform_llm")

    @app.put(
        "/api/admin/platform-llm",
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open", "admin.llm.read", "admin.llm.write"
                )
            )
        ],
    )
    def admin_platform_llm_put(req: PlatformLLMUpdateRequest, request: Request) -> Any:
        with editing(request):
            try:
                payload = req.model_dump(exclude_none=True)
                return _call(_service(runtime, "llm"), "update_platform_llm", payload)
            except (ValueError, KeyError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get(
        "/api/admin/users",
        dependencies=[
            Depends(require_permissions("admin.panel.open", "admin.users.read"))
        ],
    )
    def admin_list_users(request: Request) -> Any:
        return {"users": runtime.central_db.list_users()}

    @app.post(
        "/api/admin/users/{target_user_id}/credits",
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open", "admin.users.read", "admin.credits.adjust"
                )
            )
        ],
    )
    def admin_adjust_credits(
        target_user_id: str, req: AdminCreditAdjustRequest, request: Request
    ) -> Any:
        with editing(request):
            user = runtime.central_db.get_user(target_user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="User not found")
            uid = user["id"]
            if (req.delta is None) == (req.balance is None):
                raise HTTPException(
                    status_code=400, detail="Provide exactly one of delta or balance"
                )
            try:
                if req.balance is not None:
                    credits = runtime.quota.set_balance(
                        uid, req.bucket, req.balance, reason=req.reason
                    )
                else:
                    assert req.delta is not None
                    credits = runtime.quota.grant(
                        uid, req.bucket, req.delta, reason=req.reason
                    )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"ok": True, "user_id": uid, "credits": credits}

    @app.get(
        "/api/admin/users/{target_user_id}/ledger",
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open", "admin.users.read", "admin.ledger.read"
                )
            )
        ],
    )
    def admin_user_ledger(
        target_user_id: str,
        request: Request,
        bucket: CreditBucket | None = None,
        limit: int = 100,
    ) -> Any:
        user = runtime.central_db.get_user(target_user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        try:
            entries = runtime.quota.list_ledger(
                user["id"],
                bucket=bucket,
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        for entry in entries:
            created_at = entry.get("created_at") if isinstance(entry, dict) else None
            if isinstance(created_at, (int, float)):
                entry["created_at"] = (
                    datetime.fromtimestamp(created_at, UTC)
                    .isoformat(timespec="seconds")
                    .replace("+00:00", "Z")
                )
        return {"user_id": user["id"], "entries": entries}

    @app.get(
        "/api/admin/roles",
        dependencies=[
            Depends(require_permissions("admin.panel.open", "admin.roles.read"))
        ],
    )
    def admin_matrix():
        return policy.matrix()

    @app.put(
        "/api/admin/roles",
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open", "admin.roles.read", "admin.roles.write"
                )
            )
        ],
    )
    def admin_matrix_put(request: Request, req: RoleMatrixRequest):
        with editing(request):
            return policy.update(req.before, req.roles)

    @app.put(
        "/api/admin/users/{target_user_id}/roles",
        response_model=UserInfo,
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open",
                    "admin.users.read",
                    "admin.roles.read",
                    "admin.roles.assign",
                )
            )
        ],
    )
    def admin_member_put(request: Request, target_user_id: str, req: UserRolesRequest):
        with editing(request):
            if not req.roles <= policy.roles.keys():
                raise HTTPException(422)
            user = runtime.central_db.set_user_roles(
                target_user_id, req.roles, before=req.before
            )
            policy.notify(target_user_id)
            return user

    @app.get(
        "/api/admin/users/{target_user_id}/permissions",
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open", "admin.users.read", "admin.roles.read"
                )
            )
        ],
    )
    def admin_explain(target_user_id: str):
        with policy.lock:
            user = runtime.central_db.get_user(target_user_id)
            if not user:
                raise HTTPException(404)
            return policy.explain(user)

    @app.get(
        "/api/admin/telemetry",
        dependencies=[
            Depends(require_permissions("admin.panel.open", "admin.settings.read"))
        ],
    )
    def admin_telemetry_get() -> TelemetryConfig:
        return _service(runtime, "telemetry").config()

    @app.put(
        "/api/admin/telemetry",
        dependencies=[
            Depends(
                require_permissions(
                    "admin.panel.open", "admin.settings.read", "admin.settings.write"
                )
            )
        ],
    )
    def admin_telemetry_put(request: Request, req: TelemetryConfig) -> TelemetryConfig:
        with editing(request):
            service = _service(runtime, "telemetry")
            if (
                req.export_interval_seconds < 1
                or not req.service_name.strip()
                or urlsplit(req.endpoint).scheme not in ("http", "https")
                or not urlsplit(req.endpoint).hostname
            ):
                raise HTTPException(422)
            data = asdict(req)
            runtime.config.save_section("telemetry", data)
            service.reconfigure(req)
            return service.config()

    # -------------------------------------------------- Bootstrap & Scheduler

    @app.get(
        "/api/bootstrap",
        response_model=BootstrapResponse,
        dependencies=[Depends(require_permissions("account.login"))],
    )
    def bootstrap(request: Request) -> Any:
        user = request.state.user
        uid = user["id"]
        inp = runtime.services.get("input")
        classes = (
            _call(inp, "get_classes")
            if inp and "input.course.read" in request.state.permissions
            else []
        )
        courses = (
            _call(inp, "list_courses")
            if inp and "input.course.read" in request.state.permissions
            else []
        )
        return {
            "plugins": list(runtime.plugins.loaded),
            "classes": classes,
            "courses": courses,
            "scheduler": _scheduler_state(
                runtime.scheduler.user_snapshot(uid), request.state.permissions
            )
            if "scheduler.state.read" in request.state.permissions
            else SchedulerState(),
            **auth_me(request),
        }

    @app.get(
        "/api/scheduler/state",
        response_model=SchedulerState,
        dependencies=[Depends(require_permissions("scheduler.state.read"))],
    )
    def scheduler_state(request: Request) -> Any:
        return _scheduler_state(
            runtime.scheduler.user_snapshot(require_user_id()),
            request.state.permissions,
        )

    @app.post(
        "/api/scheduler/phases/reorder",
        response_model=SchedulerState,
        dependencies=[
            Depends(
                require_permissions("scheduler.state.read", "scheduler.queue.reorder")
            )
        ],
    )
    def reorder(request: Request, req: ReorderPhasesRequest) -> Any:
        uid = require_user_id()
        order = [
            PhaseKey(user_id=uid, scope=item.scope, phase=item.phase)
            for item in req.order
        ]
        return _scheduler_state(
            _call(runtime.scheduler, "reorder_phases", order), request.state.permissions
        )

    @app.post(
        "/api/scheduler/phases/{class_id}/{phase}/cancel",
        dependencies=[
            Depends(
                require_permissions("scheduler.state.read", "scheduler.phase.cancel")
            )
        ],
    )
    def cancel_phase(request: Request, class_id: str, phase: str) -> Any:
        _safe_component(class_id)
        _safe_component(phase)
        _assert_scope(runtime, "class", class_id)
        record = _call(runtime.scheduler, "cancel_phase", class_id, phase).model_dump(
            mode="json"
        )
        _filter_phase(record, request.state.permissions)
        return record

    @app.post(
        "/api/scheduler/scopes/{scope_kind}/{scope_id}/phases/{phase}/cancel",
        dependencies=[
            Depends(
                require_permissions("scheduler.state.read", "scheduler.phase.cancel")
            )
        ],
    )
    def cancel_scoped_phase(
        request: Request, scope_kind: str, scope_id: str, phase: str
    ) -> Any:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(scope_id)
        _safe_component(phase)
        _assert_scope(runtime, scope_kind, scope_id)
        record = _call(
            runtime.scheduler,
            "cancel_phase",
            Scope(kind=scope_kind, id=scope_id),
            phase,
        ).model_dump(mode="json")
        _filter_phase(record, request.state.permissions)
        return record

    @app.delete(
        "/api/scheduler/classes/{class_id}/phases/{phase}/output",
        dependencies=[
            Depends(
                require_permissions("scheduler.state.read", "scheduler.output.clear")
            )
        ],
    )
    def clear_output(class_id: str, phase: str) -> dict[str, bool]:
        _safe_component(class_id)
        _safe_component(phase)
        _assert_scope(runtime, "class", class_id)
        try:
            runtime.scheduler.clear_phase_output(class_id, phase)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.delete(
        "/api/scheduler/scopes/{scope_kind}/{scope_id}/phases/{phase}/output",
        dependencies=[
            Depends(
                require_permissions("scheduler.state.read", "scheduler.output.clear")
            )
        ],
    )
    def clear_scoped_output(
        scope_kind: str, scope_id: str, phase: str
    ) -> dict[str, bool]:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(scope_id)
        _safe_component(phase)
        _assert_scope(runtime, scope_kind, scope_id)
        try:
            runtime.scheduler.clear_phase_output(
                Scope(kind=scope_kind, id=scope_id), phase
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    # ------------------------------------------------------------------ Input

    @app.get(
        "/api/input/tree",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
        dependencies=[Depends(require_permissions("input.course.read"))],
    )
    def input_tree() -> Any:
        return _call(_service(runtime, "input"), "get_tree")

    @app.post(
        "/api/input/refresh",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
        dependencies=[
            Depends(require_permissions("input.course.read", "input.course.refresh"))
        ],
    )
    def input_refresh() -> Any:
        return _call(_service(runtime, "input"), "refresh_tree")

    @app.get(
        "/api/input/courses/{course_id}/classes",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
        dependencies=[Depends(require_permissions("input.course.read"))],
    )
    def input_course_classes(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _call(_service(runtime, "input"), "get_course_classes", course_id)

    @app.get(
        "/api/input/classes/{class_id}",
        dependencies=[Depends(require_permissions("input.course.read"))],
    )
    def input_class(class_id: str, resolve_media: bool = True) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _call(_service(runtime, "input"), "get_class", class_id, resolve_media)

    @app.get(
        "/api/input/classes/{class_id}/media",
        dependencies=[Depends(require_permissions("input.media.read"))],
    )
    def input_local_media(class_id: str, part: int = 0) -> FileResponse:
        _safe_component(class_id)
        uid = _assert_scope(runtime, "class", class_id)
        path = _data_path(
            runtime.data_dir,
            user_classes_dir(runtime.data_dir, uid) / class_id / "meta.json",
        )
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Class not found")
        sources = json.loads(path.read_text("utf-8")).get("sources", [])
        if part < 0 or part >= len(sources):
            raise HTTPException(status_code=404, detail="Media part not found")
        source = str(sources[part])
        if source.startswith(("http://", "https://")):
            raise HTTPException(status_code=404, detail="No local media file")
        try:
            media = owned_upload(runtime.data_dir, uid, source)
        except PermissionError as exc:
            raise HTTPException(403) from exc
        _data_path(runtime.data_dir.resolve(), media)
        if not media.is_file():
            raise HTTPException(status_code=404, detail="Media file not found")
        return FileResponse(
            media,
            headers={
                "Content-Security-Policy": "sandbox",
                "Cache-Control": "private, no-store",
            },
        )

    @app.post(
        "/api/prepare/classes/{class_id}/start",
        dependencies=[Depends(require_permissions("prepare.run"))],
    )
    def prepare_start(request: Request, class_id: str, req: StartClassRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _prepare_result(
            _call(_service(runtime, "prepare"), "start_class", class_id, req.auto_note),
            request,
        )

    @app.post(
        "/api/prepare/manual",
        dependencies=[
            Depends(require_permissions("prepare.source.add", "prepare.run"))
        ],
    )
    def prepare_manual(request: Request, req: ManualSourceRequest) -> Any:
        source = req.source.strip()
        if not source.startswith(("http://", "https://")):
            raise HTTPException(400, detail="Expected a remote recording URL")
        _http_url(source)
        data = req.model_dump()
        data["source"] = source
        return _prepare_result(
            _call(_service(runtime, "prepare"), "create_manual", **data),
            request,
        )

    @app.post(
        "/api/input/upload",
        dependencies=[
            Depends(require_permissions("input.recording.upload", "prepare.run"))
        ],
    )
    async def input_upload(
        request: Request,
        file: UploadFile,
        title: str = Form(""),
        auto_note: bool = Form(True),
        course_id: str = Form(""),
    ) -> Any:
        uid = require_user_id()
        raw_name = Path(file.filename or "video.mp4").name
        safe_name = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", raw_name).strip("._")
        if not safe_name:
            safe_name = "video.mp4"
        uploads_dir = _data_path(
            runtime.data_dir, user_root_dir(runtime.data_dir, uid) / "uploads"
        )
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = (uploads_dir / f"{uuid4().hex}_{safe_name}").absolute()
        total_bytes = 0
        try:
            with dest.open("xb") as out:
                while True:
                    chunk = await file.read(1 << 20)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    out.write(chunk)
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        finally:
            await file.close()
        if total_bytes == 0:
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="上传的视频文件为空。")
        effective_title = title.strip() or Path(raw_name).stem or "本地视频"
        return _prepare_result(
            _call(
                _service(runtime, "prepare"),
                "create_manual",
                effective_title,
                str(dest),
                kind="recording",
                auto_note=auto_note,
                course_id=course_id.strip(),
            ),
            request,
        )

    @app.delete(
        "/api/input/courses/{course_id}",
        dependencies=[Depends(require_permissions("input.course.delete"))],
    )
    def input_delete_course(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _call(_service(runtime, "input"), "delete_course", course_id)

    # ---------------------------------------------- Reader / Notes / Ask / Feeds

    @app.get(
        "/api/reader/documents/{class_id}",
        response_model=ClassDocumentsResponse,
        response_model_exclude_none=True,
        dependencies=[Depends(require_permissions("reader.document.read"))],
    )
    def documents(class_id: str, scope_kind: str = "class") -> Any:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(class_id)
        _assert_scope(runtime, scope_kind, class_id)
        return _call(
            _service(runtime, "reader"),
            "list_documents",
            class_id,
            scope_kind=scope_kind,
        )

    @app.get(
        "/api/reader/content",
        response_model=DocumentContentResponse,
        dependencies=[Depends(require_permissions("reader.document.read"))],
    )
    def content(
        class_id: str,
        source_kind: str,
        phase: str,
        path: str,
        step_id: str | None = None,
        scope_kind: str = "class",
    ) -> Any:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(class_id)
        _assert_scope(runtime, scope_kind, class_id)
        return _call(
            _service(runtime, "reader"),
            "get_content",
            class_id,
            source_kind,
            phase,
            path,
            step_id=step_id,
            scope_kind=scope_kind,
        )

    @app.get(
        "/api/manim",
        dependencies=[Depends(require_permissions("manim_video.lecture.read"))],
    )
    def manim_lectures() -> Any:
        return _call(_service(runtime, "manim-video"), "list_lectures")

    @app.post(
        "/api/manim/{lecture_id}/generate",
        dependencies=[Depends(require_permissions("manim_video.lecture.generate"))],
    )
    def manim_generate(lecture_id: str) -> Any:
        return _call(_service(runtime, "manim-video"), "start", lecture_id)

    @app.get(
        "/api/manim/{lecture_id}/log",
        dependencies=[
            Depends(require_permissions("manim_video.lecture.read", "agent.log.read"))
        ],
    )
    def manim_log(lecture_id: str, run_id: str, after: int = 0) -> Any:
        return _call(
            _service(runtime, "manim-video"), "get_log", lecture_id, run_id, after
        )

    @app.get(
        "/api/manim/{lecture_id}/media/{name}",
        dependencies=[Depends(require_permissions("manim_video.lecture.read"))],
    )
    def manim_media(lecture_id: str, name: str) -> FileResponse:
        path = _call(_service(runtime, "manim-video"), "media", lecture_id, name)
        media_type = "text/vtt" if name == "subtitles.vtt" else "video/mp4"
        return FileResponse(path, media_type=media_type)

    @app.post(
        "/api/notes/{class_id}/generate",
        dependencies=[Depends(require_permissions("notes.generate"))],
    )
    def generate_notes(class_id: str, req: NoteGenerateRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _call(
            _service(runtime, "notes"), "generate", class_id, **req.model_dump()
        )

    @app.post(
        "/api/ask/{class_id}",
        dependencies=[
            Depends(require_permissions("ask.question.read", "ask.question.create"))
        ],
    )
    def ask(class_id: str, req: AskRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _call(_service(runtime, "ask"), "ask", class_id, req.model_dump())

    @app.post(
        "/api/ask/{class_id}/{qa_id}/collapse",
        dependencies=[
            Depends(require_permissions("ask.question.read", "ask.question.collapse"))
        ],
    )
    def collapse(class_id: str, qa_id: str, req: CollapseRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _call(
            _service(runtime, "ask"),
            "toggle_collapse",
            class_id,
            qa_id,
            req.collapsed,
        )

    @app.delete(
        "/api/ask/{class_id}/{qa_id}",
        dependencies=[
            Depends(require_permissions("ask.question.read", "ask.question.delete"))
        ],
    )
    def delete_qa(class_id: str, qa_id: str) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _call(_service(runtime, "ask"), "delete_qa", class_id, qa_id)

    @app.get(
        "/api/stt/{class_id}",
        response_model=STTFeedResponse,
        dependencies=[Depends(require_permissions("stt.transcript.read"))],
    )
    def stt_feed(class_id: str) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _call(_service(runtime, "stt"), "get_feed", class_id)

    @app.get(
        "/api/vlm/{class_id}",
        response_model=VLMFeedResponse,
        dependencies=[Depends(require_permissions("vlm.board.read"))],
    )
    def vlm_feed(class_id: str) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _call(_service(runtime, "vlm"), "get_feed", class_id)

    # --------------------------------------------- Semester Review & Materials

    @app.post(
        "/api/courses/{course_id}/semester-review",
        dependencies=[Depends(require_permissions("semester.review.generate"))],
    )
    def start_semester_review(
        course_id: str, req: SemesterReviewRequest | None = None
    ) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _call(
            _service(runtime, "semester"),
            "generate",
            course_id,
            instruction=req.instruction if req is not None else None,
            class_ids=req.class_ids if req is not None else None,
            start_date=req.start_date.to_date()
            if req is not None and req.start_date is not None
            else None,
            end_date=req.end_date.to_date()
            if req is not None and req.end_date is not None
            else None,
            auto_sync_canvas=req.auto_sync_canvas if req is not None else True,
        )

    @app.get(
        "/api/courses/{course_id}/semester-review",
        dependencies=[Depends(require_permissions("semester.review.read"))],
    )
    def get_semester_review_status(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _call(_service(runtime, "semester"), "status", course_id)

    @app.get(
        "/api/courses/{course_id}/materials",
        dependencies=[Depends(require_permissions("semester.material.read"))],
    )
    def list_course_materials(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _call(_service(runtime, "semester"), "list_materials", course_id)

    @app.post(
        "/api/courses/{course_id}/materials/sync-canvas",
        dependencies=[Depends(require_permissions("semester.material.upload"))],
    )
    def sync_canvas_course_materials(
        course_id: str, req: CanvasSyncMaterialsRequest | None = None
    ) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        file_ids = req.file_ids if req is not None else None
        return _call(
            _service(runtime, "semester"),
            "sync_canvas_materials",
            course_id,
            file_ids=file_ids,
        )

    @app.post(
        "/api/courses/{course_id}/materials",
        dependencies=[Depends(require_permissions("semester.material.upload"))],
    )
    async def upload_course_material(course_id: str, file: UploadFile) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        raw_bytes = await file.read()
        filename = file.filename or "material.txt"
        return _call(
            _service(runtime, "semester"),
            "upload_material",
            course_id,
            filename,
            raw_bytes,
        )

    @app.delete(
        "/api/courses/{course_id}/materials/{filename}",
        dependencies=[Depends(require_permissions("semester.material.delete"))],
    )
    def delete_course_material(course_id: str, filename: str) -> Any:
        _safe_component(course_id)
        _safe_component(filename)
        _assert_scope(runtime, "course", course_id)
        return _call(
            _service(runtime, "semester"),
            "delete_material",
            course_id,
            filename,
        )

    # ------------------------------------------------------------ Settings/LLM

    @app.get(
        "/api/settings",
        response_model=SettingsResponse,
        dependencies=[Depends(require_permissions("settings.personal.read"))],
    )
    def settings_get() -> Any:
        settings = _service(runtime, "settings")
        groups: dict[str, list[dict[str, Any]]] = {}
        for item in _call(settings, "schema", scope="user"):
            groups.setdefault(item["group"], []).append(item)
        return {
            "groups": [
                {"name": name, "items": items} for name, items in groups.items()
            ],
            "values": _call(settings, "all", scope="user"),
        }

    @app.put(
        "/api/settings",
        response_model=SettingsResponse,
        dependencies=[
            Depends(
                require_permissions("settings.personal.read", "settings.personal.write")
            )
        ],
    )
    def settings_put(req: SettingsUpdateRequest, request: Request) -> Any:
        if any(
            key.startswith("llm.")
            and (
                key != "llm.use_personal"
                or "llm.configuration.write" not in request.state.permissions
            )
            for key in req.values
        ):
            raise HTTPException(403)
        try:
            _call(
                _service(runtime, "settings"), "update_values", req.values, scope="user"
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return settings_get()

    @app.get(
        "/api/llm/catalog",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
        dependencies=[Depends(require_permissions("llm.catalog.read"))],
    )
    def llm_catalog() -> Any:
        return _call(_service(runtime, "llm"), "catalog")

    @app.put(
        "/api/llm/configuration",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
        dependencies=[
            Depends(require_permissions("llm.catalog.read", "llm.configuration.write"))
        ],
    )
    def llm_configure(req: LLMConfigurationRequest) -> Any:
        return _call(_service(runtime, "llm"), "configure", req.models, req.roles)

    @app.post(
        "/api/llm/providers",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
        dependencies=[
            Depends(require_permissions("llm.catalog.read", "llm.configuration.write"))
        ],
    )
    def llm_provider_save(req: ProviderSaveRequest) -> Any:
        definition = req.model_dump(exclude_unset=True, exclude={"id"})
        _call(_service(runtime, "llm"), "set_provider", req.id, **definition)
        return llm_catalog()

    @app.delete(
        "/api/llm/providers/{provider_id}",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
        dependencies=[
            Depends(require_permissions("llm.catalog.read", "llm.configuration.write"))
        ],
    )
    def llm_provider_remove(provider_id: str) -> Any:
        _call(_service(runtime, "llm"), "remove_provider", provider_id)
        return llm_catalog()

    @app.post(
        "/api/llm/discover",
        response_model=LLMDiscoverResponse,
        response_model_exclude_unset=True,
        dependencies=[Depends(require_permissions("llm.configuration.write"))],
    )
    def llm_discover(req: LLMProviderRequest) -> Any:
        return _call(_service(runtime, "llm"), "discover", req.provider)

    @app.put(
        "/api/llm/models",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
        dependencies=[
            Depends(require_permissions("llm.catalog.read", "llm.configuration.write"))
        ],
    )
    def llm_models(req: LLMModelsRequest) -> Any:
        models = [model.model_dump(exclude_unset=True) for model in req.models]
        _call(_service(runtime, "llm"), "set_models", req.provider, models)
        return llm_catalog()

    @app.put(
        "/api/llm/roles",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
        dependencies=[
            Depends(require_permissions("llm.catalog.read", "llm.configuration.write"))
        ],
    )
    def llm_roles(req: LLMRoleRequest) -> Any:
        _call(_service(runtime, "llm"), "set_role", req.role, req.selector)
        return llm_catalog()

    @app.post(
        "/api/llm/credentials",
        dependencies=[Depends(require_permissions("llm.credentials.write"))],
    )
    def llm_credentials(req: LLMCredentialsRequest) -> Any:
        return _call(
            _service(runtime, "llm"), "set_credentials", req.provider, req.api_key
        )

    @app.delete(
        "/api/llm/credentials/{provider}",
        dependencies=[Depends(require_permissions("llm.credentials.write"))],
    )
    def llm_credentials_delete(provider: str) -> Any:
        return _call(_service(runtime, "llm"), "delete_credentials", provider)

    @app.post(
        "/api/llm/opencode/login",
        response_model=LLMLoginResponse,
        dependencies=[
            Depends(require_permissions("admin.panel.open", "llm.opencode.manage"))
        ],
    )
    def llm_login(req: LLMLoginRequest, request: Request) -> Any:
        return _call(
            _service(runtime, "llm"),
            "opencode_login",
            req.provider,
            force=req.force,
        )

    @app.delete(
        "/api/llm/opencode/login",
        response_model=LLMLoginResponse,
        dependencies=[
            Depends(require_permissions("admin.panel.open", "llm.opencode.manage"))
        ],
    )
    def llm_login_cancel(request: Request) -> Any:
        return _call(_service(runtime, "llm"), "opencode_cancel")

    # ------------------------------------------------- Learning & Preferences

    @app.get(
        "/api/learning",
        dependencies=[Depends(require_permissions("learning.record.read"))],
    )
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

    @app.post(
        "/api/learning",
        dependencies=[Depends(require_permissions("learning.record.write"))],
    )
    def learning_put(req: LearningUpsertRequest) -> Any:
        return _call(_service(runtime, "learning"), "upsert", **req.model_dump())

    @app.delete(
        "/api/learning/{record_id}",
        dependencies=[Depends(require_permissions("learning.record.delete"))],
    )
    def learning_delete(record_id: int) -> Any:
        return _call(_service(runtime, "learning"), "delete", record_id)

    @app.post(
        "/api/learning/rebuild",
        dependencies=[Depends(require_permissions("learning.index.rebuild"))],
    )
    def learning_rebuild() -> Any:
        return _call(_service(runtime, "learning"), "rebuild")

    @app.get(
        "/api/preferences",
        dependencies=[Depends(require_permissions("preference.entry.read"))],
    )
    def preferences_get() -> Any:
        return _call(_service(runtime, "preference"), "list_all")

    @app.post(
        "/api/preferences",
        dependencies=[Depends(require_permissions("preference.entry.write"))],
    )
    def preferences_post(req: PreferenceCreateRequest) -> Any:
        return _call(_service(runtime, "preference"), "create", **req.model_dump())

    @app.post(
        "/api/preferences/{pref_id}/resolve",
        dependencies=[Depends(require_permissions("preference.entry.write"))],
    )
    def preferences_resolve(pref_id: str, req: PreferenceResolveRequest) -> Any:
        return _call(_service(runtime, "preference"), "resolve", pref_id, req.accept)

    @app.delete(
        "/api/preferences/{pref_id}",
        dependencies=[Depends(require_permissions("preference.entry.delete"))],
    )
    def preferences_delete(pref_id: str) -> Any:
        return _call(_service(runtime, "preference"), "delete", pref_id)

    # ---------------------------------------------------- Agent Logs & Media

    @app.get(
        "/api/agent/logs",
        response_model=list[AgentLogSession],
        dependencies=[Depends(require_permissions("agent.log.read"))],
    )
    def agent_logs() -> Any:
        return _call(_service(runtime, "agent"), "list_logs")

    @app.get(
        "/api/agent/logs/{session_id}",
        response_model=AgentLogResponse,
        response_model_exclude_none=True,
        dependencies=[Depends(require_permissions("agent.log.read"))],
    )
    def agent_log(session_id: str) -> Any:
        _safe_component(session_id)
        return _call(_service(runtime, "agent"), "get_log", session_id)

    @app.post(
        "/api/agent/logs/{session_id}/message",
        dependencies=[Depends(require_permissions("agent.message.send"))],
    )
    def agent_message(session_id: str, req: AgentMessageRequest) -> Any:
        _safe_component(session_id)
        return _call(
            _service(runtime, "agent"),
            "send_message",
            session_id,
            req.agent_id,
            req.message,
        )

    @app.api_route(
        "/api/media",
        methods=["GET", "HEAD"],
        dependencies=[Depends(require_permissions("input.media.read"))],
    )
    async def media(src: str, request: Request) -> StreamingResponse:
        client = request.app.state.media_client
        headers = {
            k: request.headers[k] for k in ("range", "if-range") if k in request.headers
        }
        url = _allowed_media_url(src)
        try:
            for _ in range(10):
                outgoing = client.build_request(request.method, url, headers=headers)
                outgoing.headers.pop("cookie", None)
                upstream = await client.send(
                    outgoing, stream=True, follow_redirects=False
                )
                if upstream.next_request is None:
                    break
                await upstream.aclose()
                url = _allowed_media_url(str(upstream.next_request.url))
            else:
                raise HTTPException(502, detail="Too many media redirects")
        except httpx2.HTTPError as exc:
            raise HTTPException(status_code=502, detail="media relay failed") from exc
        passthrough = {
            k: upstream.headers[k]
            for k in _MEDIA_PASSTHROUGH_HEADERS
            if k in upstream.headers
        }
        passthrough["cache-control"] = "private, no-store"
        passthrough["content-security-policy"] = "sandbox"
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

    @app.get(
        "/api/files/{class_id}/{phase}/{subpath:path}",
        dependencies=[Depends(require_permissions("account.login"))],
    )
    def files(
        request: Request,
        class_id: str,
        phase: str,
        subpath: str,
        step_id: str | None = None,
        scope_kind: str = "class",
    ) -> Response:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(class_id)
        _safe_component(phase)
        uid = _assert_scope(runtime, scope_kind, class_id)
        if (
            any(part in {"", ".", ".."} for part in subpath.split("/"))
            or "\\" in subpath
            or "\0" in subpath
        ):
            raise HTTPException(status_code=404, detail="file not found")
        relative = Path(subpath)
        if relative.parts[0] == ".drafts":
            raise HTTPException(404)
        key = {
            "note": "reader.document.read",
            "ask": "ask.question.read",
            "semester": "semester.review.read",
            "manim": "manim_video.lecture.read",
        }.get(phase)
        if phase == "prepare":
            key = {
                "transcript.jsonl": "stt.transcript.read",
                "visual.jsonl": "vlm.board.read",
            }.get(subpath)
            if relative.parts[0] == "chunks" and relative.suffix == ".md":
                key = "reader.document.read"
        if key is None:
            raise HTTPException(404)
        if key not in request.state.permissions:
            raise HTTPException(403)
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
        if step_id is not None:
            _safe_component(step_id)
            try:
                data = runtime.scheduler.read_draft(
                    Scope(kind=scope_kind, id=class_id),
                    phase,
                    step_id,
                    subpath,
                    user_id=uid,
                )
            except ValueError as exc:
                raise HTTPException(404) from exc
            if data is None and graph and scope_kind == "class" and step_id == "write":
                root = user_scope_dir(runtime.data_dir, scope_kind, class_id, uid)
                saved = _data_path(
                    runtime.data_dir, root / "phases/note/.drafts/write" / relative
                )
                if saved.is_file():
                    return FileResponse(saved, media_type="image/svg+xml", headers=headers)
            if data is None:
                raise HTTPException(status_code=404, detail="draft not found")
            return Response(
                data,
                media_type="image/svg+xml" if graph else "application/octet-stream",
                headers=headers,
            )
        root = (
            user_scope_dir(runtime.data_dir, scope_kind, class_id, uid)
            / "phases"
            / phase
        )
        path = _data_path(runtime.data_dir, root / relative)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="file not found")
        return FileResponse(
            path, media_type="image/svg+xml" if graph else None, headers=headers
        )

    @app.websocket("/ws")
    async def websocket(ws: WebSocket) -> None:
        session = auth.session_identity(ws.cookies.get(SESSION_COOKIE_NAME))
        if session is None or runtime.central_db.get_user(session[0]) is None:
            await ws.send_denial_response(
                JSONResponse(
                    {"detail": "未登录或会话已过期，无法建立 WebSocket 连接。"},
                    status_code=401,
                )
            )
            return
        uid, expires = session
        await ws.accept()
        client = _Client(uid, expires)
        clients[ws] = client
        try:
            async with client.lock:
                if not await authorized(ws, client):
                    return
                if "scheduler.state.read" in client.granted:
                    initial_scheduler = await asyncio.to_thread(
                        lambda: _scheduler_state(
                            runtime.scheduler.user_snapshot(uid), client.granted
                        )
                    )
                    await ws.send_json(
                        {
                            "type": "scheduler.updated",
                            "payload": initial_scheduler,
                        }
                    )
                if not await authorized(ws, client):
                    return
                if "account.quota.read" in client.granted:
                    await ws.send_json(
                        {
                            "type": "quota.updated",
                            "payload": {"credits": runtime.quota.get_balances(uid)},
                        }
                    )
            async with asyncio.timeout(max(0, expires - time.time())):
                while ws in clients:
                    await ws.receive_text()
        except TimeoutError:
            async with client.lock:
                if clients.pop(ws, None) is not None:
                    await ws.close(code=4401)
        except WebSocketDisconnect:
            pass
        finally:
            clients.pop(ws, None)

    return app
