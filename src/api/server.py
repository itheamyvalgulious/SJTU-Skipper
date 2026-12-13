from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2
from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from config import SHUTDOWN_TIMEOUT
from core.auth import (
    SESSION_COOKIE_NAME,
    AuthError,
    ScopeForbiddenError,
)
from core.context import (
    require_user_id,
    user_classes_dir,
    user_context,
    user_root_dir,
    user_scope_dir,
)
from core.quota import QuotaExceededError
from core.runtime import Runtime
from core.services import ServiceNotFound

from .schemas import (
    AdminCreditAdjustRequest,
    AgentLogResponse,
    AgentMessageRequest,
    AskRequest,
    AuthLoginRequest,
    AuthSessionResponse,
    BootstrapResponse,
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
    NoteStepOutputResponse,
    PreferenceCreateRequest,
    PreferenceResolveRequest,
    ProviderSaveRequest,
    ReorderPhasesRequest,
    SchedulerState,
    SemesterReviewRequest,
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


def _json(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if is_dataclass(value):
        return _json(asdict(value))
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    return value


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


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "127.0.0.1"


def _scheduler_snapshot_for_user(runtime: Runtime, user_id: str) -> Any:
    snap_fn = runtime.scheduler.snapshot
    sig = inspect.signature(snap_fn)
    if "user_id" in sig.parameters:
        return snap_fn(user_id=user_id)
    return snap_fn()


def _assert_scope(runtime: Runtime, scope_kind: str, scope_id: str) -> str:
    uid = require_user_id(allow_default=False)
    auth = runtime.require_auth()
    try:
        auth.assert_scope_access(uid, scope_kind, scope_id)
    except ScopeForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return uid


def _require_admin(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user or not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限。")
    return user


def create_app(runtime: Runtime) -> FastAPI:
    auth = runtime.require_auth()
    clients: dict[WebSocket, str] = {}
    lock = threading.Lock()
    event_loop: asyncio.AbstractEventLoop | None = None

    def publish_to_user(target_uid: str | None, payload: dict[str, Any]) -> None:
        if event_loop is None:
            return

        async def send() -> None:
            with lock:
                current = [
                    ws
                    for ws, ws_uid in clients.items()
                    if target_uid is None or ws_uid == target_uid
                ]
            for ws in current:
                try:
                    await ws.send_json(payload)
                except (WebSocketDisconnect, OSError, RuntimeError):
                    with lock:
                        clients.pop(ws, None)

        asyncio.run_coroutine_threadsafe(send(), event_loop)

    def publish_scheduler_state() -> None:
        if event_loop is None:
            return

        async def send() -> None:
            with lock:
                entries = list(clients.items())
            by_user: dict[str, Any] = {}
            for ws, ws_uid in entries:
                if ws_uid not in by_user:
                    by_user[ws_uid] = _json(
                        _scheduler_snapshot_for_user(runtime, ws_uid)
                    )
                try:
                    await ws.send_json(
                        {"type": "scheduler.updated", "payload": by_user[ws_uid]}
                    )
                except (WebSocketDisconnect, OSError, RuntimeError):
                    with lock:
                        clients.pop(ws, None)

        asyncio.run_coroutine_threadsafe(send(), event_loop)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        nonlocal event_loop
        event_loop = asyncio.get_running_loop()
        owns = not runtime.started
        app.state.media_client = httpx2.AsyncClient(
            follow_redirects=True,
            timeout=httpx2.Timeout(30, read=120),
            headers={"User-Agent": "sjtu-skipper/0.2"},
        )
        if owns:
            runtime.start()
        subscriptions = [
            runtime.bus.on(
                "scheduler.updated",
                lambda _event: publish_scheduler_state(),
                plugin_id="server",
            )
        ]
        for topic, event_type in (
            ("scheduler.progress", "scheduler.progress"),
            ("agent.log.updated", "agent.log.updated"),
            ("reader.updated", "reader.updated"),
            ("stt.updated", "stt.updated"),
            ("vlm.updated", "vlm.updated"),
            ("settings.updated", "settings.updated"),
            ("quota.updated", "quota.updated"),
            ("toast", "toast"),
        ):

            def _make_handler(t: str):
                def _handle(event: Any) -> None:
                    raw_payload = dict(event.payload)
                    target_uid = raw_payload.pop("user_id", None)
                    publish_to_user(
                        str(target_uid) if target_uid is not None else None,
                        {"type": t, "payload": _json(raw_payload)},
                    )

                return _handle

            subscriptions.append(
                runtime.bus.on(topic, _make_handler(event_type), plugin_id="server")
            )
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

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api") or path in _PUBLIC_API_PATHS:
            return await call_next(request)
        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
        user = auth.authenticate_session(raw_token)
        if user is None:
            return JSONResponse(
                {"detail": "未登录或会话已过期，请使用 Canvas Token 登录。"},
                status_code=401,
            )
        request.state.user = user
        with user_context(user["id"]):
            return await call_next(request)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "started": runtime.started}

    # ----------------------------------------------------------- Auth & Quota

    @app.post("/api/auth/login", response_model=AuthSessionResponse)
    def auth_login(
        req: AuthLoginRequest, request: Request, response: Response
    ) -> Any:
        try:
            raw_session, data = auth.login(
                req.canvas_token,
                canvas_base_url=req.canvas_base_url,
                client_ip=_client_ip(request),
            )
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        uid = data["user"]["id"]
        if req.canvas_base_url.strip():
            settings = runtime.services.get("settings")
            if settings is not None:
                with user_context(uid):
                    try:
                        settings.set("input.canvas_base_url", data["canvas_base_url"])
                    except Exception:
                        logger.debug("Skipping canvas_base_url setting seed", exc_info=True)

        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=raw_session,
            max_age=int(runtime.config.session_ttl_seconds),
            httponly=True,
            secure=bool(runtime.config.cookie_secure),
            samesite="lax",
            path="/",
        )
        return {
            "ok": True,
            "user": data["user"],
            "credits": data["credits"],
        }

    @app.post("/api/auth/email/send-code", response_model=EmailCodeResponse)
    def auth_email_send_code(req: EmailCodeRequest, request: Request) -> Any:
        try:
            return auth.send_email_code(
                req.email,
                client_ip=_client_ip(request),
            )
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/auth/email/login", response_model=AuthSessionResponse)
    def auth_email_login(
        req: EmailLoginRequest, request: Request, response: Response
    ) -> Any:
        try:
            raw_session, data = auth.login_with_email(
                req.email,
                req.code,
                client_ip=_client_ip(request),
            )
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=raw_session,
            max_age=int(runtime.config.session_ttl_seconds),
            httponly=True,
            secure=bool(runtime.config.cookie_secure),
            samesite="lax",
            path="/",
        )
        return {
            "ok": True,
            "user": data["user"],
            "credits": data["credits"],
        }

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict[str, bool]:
        auth.logout(request.cookies.get(SESSION_COOKIE_NAME))
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            httponly=True,
            secure=bool(runtime.config.cookie_secure),
            samesite="lax",
            path="/",
        )
        return {"ok": True}

    @app.get("/api/auth/me", response_model=AuthSessionResponse)
    def auth_me(request: Request) -> Any:
        user = request.state.user
        return {
            "ok": True,
            "user": user,
            "credits": runtime.quota.get_balances(user["id"]),
        }

    @app.get("/api/quota", response_model=CreditBalances)
    def quota_get() -> Any:
        uid = require_user_id(allow_default=False)
        return runtime.quota.get_balances(uid)

    @app.get("/api/admin/users")
    def admin_list_users(request: Request) -> Any:
        _require_admin(request)
        return {"users": runtime.central_db.list_users()}

    @app.post("/api/admin/users/{target_user_id}/credits")
    def admin_adjust_credits(
        target_user_id: str, req: AdminCreditAdjustRequest, request: Request
    ) -> Any:
        _require_admin(request)
        user = runtime.central_db.find_user(target_user_id)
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

    @app.get("/api/admin/users/{target_user_id}/ledger")
    def admin_user_ledger(
        target_user_id: str,
        request: Request,
        bucket: str | None = None,
        limit: int = 100,
    ) -> Any:
        _require_admin(request)
        user = runtime.central_db.find_user(target_user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        try:
            entries = runtime.quota.list_ledger(
                user["id"],
                bucket=bucket,  # type: ignore[arg-type]
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"user_id": user["id"], "entries": entries}

    # -------------------------------------------------- Bootstrap & Scheduler

    @app.get("/api/bootstrap", response_model=BootstrapResponse)
    def bootstrap(request: Request) -> Any:
        user = request.state.user
        uid = user["id"]
        inp = runtime.services.get("input")
        classes = _call(inp, "get_classes") if inp else []
        return {
            "plugins": list(runtime.plugins.loaded),
            "classes": classes,
            "scheduler": _json(_scheduler_snapshot_for_user(runtime, uid)),
            "user": user,
            "credits": runtime.quota.get_balances(uid),
        }

    @app.get("/api/scheduler/state", response_model=SchedulerState)
    def scheduler_state() -> Any:
        uid = require_user_id(allow_default=False)
        return _json(_scheduler_snapshot_for_user(runtime, uid))

    @app.post("/api/scheduler/phases/reorder", response_model=SchedulerState)
    def reorder(req: ReorderPhasesRequest) -> Any:
        uid = require_user_id(allow_default=False)
        for item in req.order:
            if item.user_id is not None and item.user_id != uid:
                raise HTTPException(status_code=403, detail="无权调整其他用户的任务顺序。")
        _call(runtime.scheduler, "reorder_phases", req.order)
        return _json(_scheduler_snapshot_for_user(runtime, uid))

    @app.post("/api/scheduler/phases/{class_id}/{phase}/cancel")
    def cancel_phase(class_id: str, phase: str) -> Any:
        _safe_component(class_id)
        _safe_component(phase)
        _assert_scope(runtime, "class", class_id)
        return _json(_call(runtime.scheduler, "cancel_phase", class_id, phase))

    @app.post("/api/scheduler/scopes/{scope_kind}/{scope_id}/phases/{phase}/cancel")
    def cancel_scoped_phase(scope_kind: str, scope_id: str, phase: str) -> Any:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(scope_id)
        _safe_component(phase)
        _assert_scope(runtime, scope_kind, scope_id)
        return _json(
            _call(
                runtime.scheduler,
                "cancel_phase",
                scope_id,
                phase,
                scope_kind=scope_kind,
            )
        )

    @app.delete("/api/scheduler/classes/{class_id}/phases/{phase}/output")
    def clear_output(class_id: str, phase: str) -> dict[str, bool]:
        _safe_component(class_id)
        _safe_component(phase)
        _assert_scope(runtime, "class", class_id)
        try:
            runtime.scheduler.clear_phase_output(class_id, phase)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.delete("/api/scheduler/scopes/{scope_kind}/{scope_id}/phases/{phase}/output")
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
                scope_id, phase, scope_kind=scope_kind
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    # ------------------------------------------------------------------ Input

    @app.get(
        "/api/input/tree",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
    )
    def input_tree() -> Any:
        return _json(_call(_service(runtime, "input"), "get_tree"))

    @app.post(
        "/api/input/refresh",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
    )
    def input_refresh() -> Any:
        return _json(_call(_service(runtime, "input"), "refresh_tree"))

    @app.get(
        "/api/input/courses/{course_id}/classes",
        response_model=CourseTreeResponse,
        response_model_exclude_unset=True,
    )
    def input_course_classes(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _json(_call(_service(runtime, "input"), "get_course_classes", course_id))

    @app.get("/api/input/classes/{class_id}")
    def input_class(class_id: str, resolve_media: bool = True) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(
            _call(_service(runtime, "input"), "get_class", class_id, resolve_media)
        )

    @app.get("/api/input/classes/{class_id}/media")
    def input_local_media(class_id: str, part: int = 0) -> FileResponse:
        _safe_component(class_id)
        uid = _assert_scope(runtime, "class", class_id)
        path = user_classes_dir(runtime.data_dir, uid) / class_id / "meta.json"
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

    @app.post("/api/input/classes/{class_id}/start")
    def input_start(class_id: str, req: StartClassRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(
            _call(_service(runtime, "input"), "start_class", class_id, req.auto_note)
        )

    @app.post("/api/input/manual")
    def input_manual(req: ManualSourceRequest) -> Any:
        return _json(
            _call(_service(runtime, "input"), "create_manual", **req.model_dump())
        )

    @app.post("/api/input/upload")
    async def input_upload(
        file: UploadFile = File(...),
        title: str = Form(""),
        auto_note: bool = Form(True),
        course_id: str = Form(""),
    ) -> Any:
        uid = require_user_id(allow_default=False)
        raw_name = Path(file.filename or "video.mp4").name
        safe_name = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", raw_name).strip("._")
        if not safe_name:
            safe_name = "video.mp4"
        uploads_dir = user_root_dir(runtime.data_dir, uid) / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = (uploads_dir / f"{uuid4().hex}_{safe_name}").resolve()
        total_bytes = 0
        try:
            with dest.open("wb") as out:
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
        return _json(
            _call(
                _service(runtime, "input"),
                "create_manual",
                effective_title,
                str(dest),
                kind="recording",
                auto_note=auto_note,
                course_id=course_id.strip(),
            )
        )

    @app.delete("/api/input/courses/{course_id}")
    def input_delete_course(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _json(_call(_service(runtime, "input"), "delete_course", course_id))

    # ---------------------------------------------- Reader / Notes / Ask / Feeds

    @app.get(
        "/api/notes/{class_id}/steps/{step_id}",
        response_model=NoteStepOutputResponse,
    )
    def note_step_output(class_id: str, step_id: str) -> Any:
        _safe_component(class_id)
        _safe_component(step_id)
        _assert_scope(runtime, "class", class_id)
        return _json(
            _call(_service(runtime, "notes"), "get_step_output", class_id, step_id)
        )

    @app.get(
        "/api/reader/documents/{class_id}",
        response_model=ClassDocumentsResponse,
        response_model_exclude_none=True,
    )
    def documents(class_id: str, scope_kind: str = "class") -> Any:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(class_id)
        _assert_scope(runtime, scope_kind, class_id)
        reader = _service(runtime, "reader")
        sig = inspect.signature(reader.list_documents)
        if "scope_kind" in sig.parameters:
            return _json(_call(reader, "list_documents", class_id, scope_kind=scope_kind))
        return _json(_call(reader, "list_documents", class_id))

    @app.get("/api/reader/content", response_model=DocumentContentResponse)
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
        reader = _service(runtime, "reader")
        sig = inspect.signature(reader.get_content)
        kwargs: dict[str, Any] = {"step_id": step_id}
        if "scope_kind" in sig.parameters:
            kwargs["scope_kind"] = scope_kind
        return _json(
            _call(reader, "get_content", class_id, source_kind, phase, path, **kwargs)
        )

    @app.get("/api/manim")
    def manim_lectures() -> Any:
        return _json(_call(_service(runtime, "manim-video"), "list_lectures"))

    @app.post("/api/manim/{lecture_id}/generate")
    def manim_generate(lecture_id: str) -> Any:
        return _json(_call(_service(runtime, "manim-video"), "start", lecture_id))

    @app.get("/api/manim/{lecture_id}/media/{name}")
    def manim_media(lecture_id: str, name: str) -> FileResponse:
        path = _call(_service(runtime, "manim-video"), "media", lecture_id, name)
        media_type = "text/vtt" if name == "subtitles.vtt" else "video/mp4"
        return FileResponse(path, media_type=media_type)

    @app.post("/api/notes/{class_id}/generate")
    def generate_notes(class_id: str, req: NoteGenerateRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(
            _call(_service(runtime, "notes"), "generate", class_id, **req.model_dump())
        )

    @app.post("/api/ask/{class_id}")
    def ask(class_id: str, req: AskRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(_call(_service(runtime, "ask"), "ask", class_id, req.model_dump()))

    @app.post("/api/ask/{class_id}/{qa_id}/collapse")
    def collapse(class_id: str, qa_id: str, req: CollapseRequest) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(
            _call(
                _service(runtime, "ask"),
                "toggle_collapse",
                class_id,
                qa_id,
                req.collapsed,
            )
        )

    @app.delete("/api/ask/{class_id}/{qa_id}")
    def delete_qa(class_id: str, qa_id: str) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(_call(_service(runtime, "ask"), "delete_qa", class_id, qa_id))

    @app.get("/api/stt/{class_id}", response_model=STTFeedResponse)
    def stt_feed(class_id: str) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(_call(_service(runtime, "stt"), "get_feed", class_id))

    @app.get("/api/vlm/{class_id}", response_model=VLMFeedResponse)
    def vlm_feed(class_id: str) -> Any:
        _safe_component(class_id)
        _assert_scope(runtime, "class", class_id)
        return _json(_call(_service(runtime, "vlm"), "get_feed", class_id))

    # --------------------------------------------- Semester Review & Materials

    @app.post("/api/courses/{course_id}/semester-review")
    def start_semester_review(
        course_id: str, req: SemesterReviewRequest | None = None
    ) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        instruction = req.instruction if req is not None else None
        return _json(
            _call(
                _service(runtime, "semester"),
                "generate",
                course_id,
                instruction=instruction,
            )
        )

    @app.get("/api/courses/{course_id}/semester-review")
    def get_semester_review_status(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _json(_call(_service(runtime, "semester"), "status", course_id))

    @app.get("/api/courses/{course_id}/materials")
    def list_course_materials(course_id: str) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        return _json(_call(_service(runtime, "semester"), "list_materials", course_id))

    @app.post("/api/courses/{course_id}/materials")
    async def upload_course_material(
        course_id: str, file: UploadFile = File(...)
    ) -> Any:
        _safe_component(course_id)
        _assert_scope(runtime, "course", course_id)
        raw_bytes = await file.read()
        filename = file.filename or "material.txt"
        return _json(
            _call(
                _service(runtime, "semester"),
                "upload_material",
                course_id,
                filename,
                raw_bytes,
            )
        )

    @app.delete("/api/courses/{course_id}/materials/{filename}")
    def delete_course_material(course_id: str, filename: str) -> Any:
        _safe_component(course_id)
        _safe_component(filename)
        _assert_scope(runtime, "course", course_id)
        return _json(
            _call(
                _service(runtime, "semester"),
                "delete_material",
                course_id,
                filename,
            )
        )

    # ------------------------------------------------------------ Settings/LLM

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
        return _json(_call(_service(runtime, "llm"), "catalog"))

    @app.put(
        "/api/llm/configuration",
        response_model=LLMCatalogResponse,
        response_model_exclude_unset=True,
    )
    def llm_configure(req: LLMConfigurationRequest) -> Any:
        return _json(
            _call(_service(runtime, "llm"), "configure", req.models, req.roles)
        )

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
        return _json(_call(_service(runtime, "llm"), "discover", req.provider))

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
        return _json(
            _call(
                _service(runtime, "llm"), "set_credentials", req.provider, req.api_key
            )
        )

    @app.delete("/api/llm/credentials/{provider}")
    def llm_credentials_delete(provider: str) -> Any:
        return _json(_call(_service(runtime, "llm"), "delete_credentials", provider))

    @app.post("/api/llm/opencode/login", response_model=LLMLoginResponse)
    def llm_login(req: LLMLoginRequest, request: Request) -> Any:
        _require_admin(request)
        return _json(
            _call(
                _service(runtime, "llm"),
                "opencode_login",
                req.provider,
                force=req.force,
            )
        )

    @app.delete("/api/llm/opencode/login", response_model=LLMLoginResponse)
    def llm_login_cancel(request: Request) -> Any:
        _require_admin(request)
        return _json(_call(_service(runtime, "llm"), "opencode_cancel"))

    # ------------------------------------------------- Learning & Preferences

    @app.get("/api/learning")
    def learning_get(q: str = "") -> Any:
        service = _service(runtime, "learning")
        if q.strip():
            return _json(_call(service, "search", q))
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
        return _json(_call(_service(runtime, "learning"), "upsert", **req.model_dump()))

    @app.delete("/api/learning/{record_id}")
    def learning_delete(record_id: int) -> Any:
        return _json(_call(_service(runtime, "learning"), "delete", record_id))

    @app.post("/api/learning/rebuild")
    def learning_rebuild() -> Any:
        return _json(_call(_service(runtime, "learning"), "rebuild"))

    @app.get("/api/preferences")
    def preferences_get() -> Any:
        return _json(_call(_service(runtime, "preference"), "list_all"))

    @app.post("/api/preferences")
    def preferences_post(req: PreferenceCreateRequest) -> Any:
        return _json(
            _call(_service(runtime, "preference"), "create", **req.model_dump())
        )

    @app.post("/api/preferences/{pref_id}/resolve")
    def preferences_resolve(pref_id: str, req: PreferenceResolveRequest) -> Any:
        return _json(
            _call(_service(runtime, "preference"), "resolve", pref_id, req.accept)
        )

    @app.delete("/api/preferences/{pref_id}")
    def preferences_delete(pref_id: str) -> Any:
        return _json(_call(_service(runtime, "preference"), "delete", pref_id))

    # ---------------------------------------------------- Agent Logs & Media

    @app.get(
        "/api/agent/logs/{class_id}/{phase}/{step_id}",
        response_model=AgentLogResponse,
        response_model_exclude_none=True,
    )
    def agent_logs(
        class_id: str, phase: str, step_id: str, scope_kind: str = "class"
    ) -> Any:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(class_id)
        _safe_component(phase)
        _safe_component(step_id)
        _assert_scope(runtime, scope_kind, class_id)
        agent = _service(runtime, "agent")
        sig = inspect.signature(agent.get_log)
        if "scope_kind" in sig.parameters:
            return _json(
                _call(agent, "get_log", class_id, phase, step_id, scope_kind=scope_kind)
            )
        return _json(_call(agent, "get_log", class_id, phase, step_id))

    @app.post("/api/agent/logs/{class_id}/{phase}/{step_id}/message")
    def agent_message(
        class_id: str,
        phase: str,
        step_id: str,
        req: AgentMessageRequest,
        scope_kind: str = "class",
    ) -> Any:
        if scope_kind not in {"class", "course"}:
            raise HTTPException(status_code=400, detail="invalid scope_kind")
        _safe_component(class_id)
        _safe_component(phase)
        _safe_component(step_id)
        _assert_scope(runtime, scope_kind, class_id)
        agent = _service(runtime, "agent")
        sig = inspect.signature(agent.send_message)
        if "scope_kind" in sig.parameters:
            return _json(
                _call(
                    agent,
                    "send_message",
                    class_id,
                    phase,
                    step_id,
                    req.message,
                    scope_kind=scope_kind,
                )
            )
        return _json(
            _call(agent, "send_message", class_id, phase, step_id, req.message)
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
            any(part in {"", ".", ".."} for part in Path(subpath).parts)
            or "\\" in subpath
            or "\0" in subpath
        ):
            raise HTTPException(status_code=404, detail="file not found")
        root = (
            user_scope_dir(runtime.data_dir, scope_kind, class_id, uid)
            / "phases"
            / phase
        ).resolve()
        path = (root / subpath).resolve()
        if step_id:
            with user_context(uid):
                read_sig = inspect.signature(runtime.scheduler.read_draft)
                if "scope_kind" in read_sig.parameters:
                    data = runtime.scheduler.read_draft(
                        class_id, phase, step_id, subpath, scope_kind=scope_kind
                    )
                else:
                    data = runtime.scheduler.read_draft(
                        class_id, phase, step_id, subpath
                    )
            if data is None:
                raise HTTPException(status_code=404, detail="draft not found")
            return StreamingResponse(
                iter([data]), media_type="application/octet-stream"
            )
        if not str(path).startswith(str(root) + "/") or not path.is_file():
            raise HTTPException(status_code=404, detail="file not found")
        return FileResponse(path)

    @app.websocket("/ws")
    async def websocket(ws: WebSocket) -> None:
        raw_token = ws.cookies.get(SESSION_COOKIE_NAME)
        user = auth.authenticate_session(raw_token)
        if user is None:
            await ws.send_denial_response(
                JSONResponse(
                    {"detail": "未登录或会话已过期，无法建立 WebSocket 连接。"},
                    status_code=401,
                )
            )
            return
        uid = user["id"]
        await ws.accept()
        with lock:
            clients[ws] = uid
        try:
            await ws.send_json(
                {
                    "type": "scheduler.updated",
                    "payload": _json(_scheduler_snapshot_for_user(runtime, uid)),
                }
            )
            await ws.send_json(
                {
                    "type": "quota.updated",
                    "payload": {"credits": runtime.quota.get_balances(uid)},
                }
            )
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            with lock:
                clients.pop(ws, None)

    return app
