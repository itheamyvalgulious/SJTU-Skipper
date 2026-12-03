from __future__ import annotations

import asyncio
import json
import logging
import threading
from contextlib import asynccontextmanager
from enum import StrEnum
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from config import SHUTDOWN_TIMEOUT
from core.services import ServiceNotFound
from core.navigation import Navigation, navigation_scope
from core.runtime import Runtime
from ui.auth import COOKIE_NAME as AUTH_COOKIE, install as install_auth

logger = logging.getLogger("lecture_agent.server")
STATIC_DIR = Path(__file__).with_name("static")

# Media URLs are relayed through the server so a browser that cannot reach the
# campus video portal (e.g. over VPN) still gets the lecture stream.  Only SJTU
# hosts are accepted to keep this from becoming an open proxy.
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


def _allowed_media_url(src: str) -> str:
    parsed = urlsplit(src)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(status_code=400, detail="unsupported media URL")
    if host not in _MEDIA_HOSTS and not host.endswith(_MEDIA_HOST_SUFFIXES):
        raise HTTPException(status_code=400, detail="media host not allowed")
    return src


class WebSocketMessageType(StrEnum):
    REFRESH = "refresh"
    NOTIFY = "notify"


class NavigationRequest(BaseModel):
    page: str = ""
    class_id: str = Field(default="", alias="class")
    doc: str = ""
    pages: list[str] = Field(default_factory=list)


class ActionRequest(BaseModel):
    action: str
    values: dict[str, Any] = Field(default_factory=dict)
    page_id: str | None = None
    item_id: str | None = None
    navigation: NavigationRequest


class PageRequest(BaseModel):
    navigation: NavigationRequest


class _Broadcaster:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def add(self, ws: WebSocket) -> None:
        with self._lock:
            self._clients.add(ws)

    def remove(self, ws: WebSocket) -> None:
        with self._lock:
            self._clients.discard(ws)

    def broadcast(self, reason: str = "") -> None:
        self.send({"type": WebSocketMessageType.REFRESH, "reason": reason})

    def send(self, payload: dict[str, Any]) -> None:
        if self._loop is None:
            return
        with self._lock:
            if not self._clients:
                return
        try:
            asyncio.run_coroutine_threadsafe(self._send(payload), self._loop)
        except RuntimeError:
            pass

    async def _send(self, payload: dict[str, Any]) -> None:
        with self._lock:
            clients = list(self._clients)
        dead: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json(payload)
            except Exception:  # noqa: BLE001 - client disconnected
                dead.append(ws)
        if dead:
            with self._lock:
                for ws in dead:
                    self._clients.discard(ws)


def _safe_artifact(root: Path, session_id: str, subpath: str) -> Path:
    sessions = (root / "sessions").resolve()
    candidate = (sessions / session_id / subpath).resolve()
    if not str(candidate).startswith(str(sessions) + "/"):
        raise HTTPException(status_code=404, detail="artifact not found")
    if candidate.name in {"settings.json", ".env"}:
        raise HTTPException(status_code=404, detail="artifact not found")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    return candidate


def _stop_runtime(runtime: Runtime, timeout: float = SHUTDOWN_TIMEOUT) -> None:
    """Tear the runtime down, but never let a wedged plugin block Ctrl+C.

    ``runtime.stop()`` talks to the network (STT/LLM teardown), so it can block
    for a long time. Running it on a daemon thread means the interpreter can
    still exit once ``timeout`` expires.
    """

    done = threading.Event()

    def _run() -> None:
        try:
            runtime.stop()
        except Exception:  # noqa: BLE001 - shutdown must not raise
            logger.exception("runtime stop failed")
        finally:
            done.set()

    threading.Thread(target=_run, name="runtime-stop", daemon=True).start()
    if not done.wait(timeout):
        logger.warning("runtime stop still running after %ss; abandoning it", timeout)


def create_app(runtime: Runtime) -> FastAPI:
    broadcaster = _Broadcaster()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owns_runtime = not runtime.started
        broadcaster.bind_loop(asyncio.get_running_loop())
        app.state.media_client = httpx2.AsyncClient(
            follow_redirects=True,
            timeout=httpx2.Timeout(30.0, read=120.0),
            headers={"User-Agent": "sjtu-skipper/0.1"},
        )
        subscription = runtime.bus.on(
            "ui.changed",
            lambda event: broadcaster.broadcast(event.get("reason", "")),
            plugin_id="server",
        )
        notify_subscription = runtime.bus.on(
            "ui.notify",
            lambda event: broadcaster.send(
                {
                    "type": WebSocketMessageType.NOTIFY,
                    "topic": event.get("topic", ""),
                    "payload": event.get("payload") or {},
                }
            ),
            plugin_id="server",
        )
        if owns_runtime:
            runtime.start()
        app.state.runtime = runtime
        app.state.ui_subscription = subscription
        app.state.ui_notify_subscription = notify_subscription
        try:
            yield
        finally:
            subscription.cancel()
            notify_subscription.cancel()
            runtime.bus.remove_plugin("server")
            client: httpx2.AsyncClient | None = getattr(app.state, "media_client", None)
            if client is not None:
                try:
                    await client.aclose()
                except Exception:  # noqa: BLE001 - shutdown is best effort
                    pass
                app.state.media_client = None
            if owns_runtime:
                _stop_runtime(runtime)

    app = FastAPI(title="Lecture Agent", version="0.1.0", lifespan=lifespan)
    auth_store = install_auth(app, runtime.config.data_dir)
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # ``ui.open_page`` is a core action (see UIManager.__init__); the web
    # adapter must not fake ownership of it.

    @app.get("/")
    def index() -> FileResponse:
        index_path = STATIC_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=503, detail="UI static files are missing")
        return FileResponse(index_path)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "started": runtime.started,
            "session": runtime.session_id,
            "plugin_order": runtime.plugins.order,
        }

    class_page_prefix = "input:session:"

    def prepare_class_page(page: str) -> tuple[str, dict[str, Any]]:
        class_id = page.removeprefix(class_page_prefix)
        if (
            not class_id
            or class_id in {".", "..", "boot"}
            or any(char in class_id for char in "/\\\0")
        ):
            raise ValueError("Invalid class ID")
        service = runtime.services.require("input")
        return class_id, service.ensure_class_page(class_id)

    def prepare_page(page: str, doc: str = "", *, active: bool = True) -> str | None:
        notes = page.startswith("reader:notes:") and page.endswith(
            (":notes", ":chunk-notes")
        )
        logs = page.startswith("notes:logs:")
        sid = ""
        if notes:
            kind = page.rsplit(":", 1)[1]
            sid = page.removeprefix("reader:notes:").removesuffix(f":{kind}")
        elif logs:
            sid = page.removeprefix("notes:logs:")
        if notes or logs:
            if not sid or Path(sid).name != sid or sid in {".", ".."}:
                raise ValueError("Invalid session ID")
            if not (runtime.data_dir / "sessions" / sid).is_dir():
                raise KeyError("Session not found")
            if not runtime.ui.has_page(page):
                service = runtime.services.require("notes")
                if logs:
                    service.open_logs(sid)
                else:
                    open_notes = (
                        service.open_chunk_notes
                        if kind == "chunk-notes"
                        else service.open_notes
                    )
                    result = open_notes(sid, doc or "knowledge")
                    if not result["ok"]:
                        if not active:
                            return None
                        raise KeyError(result["message"])
        if page.startswith(("teaching:plan:", "teaching:logs:")):
            _, kind, sid = page.split(":", 2)
            if not sid or Path(sid).name != sid or sid in {".", "..", "boot"}:
                raise ValueError("Invalid class ID")
            if not runtime.ui.has_page(page):
                runtime.services.require("teaching.page")(sid, kind)
        if page.startswith("conversation:"):
            service = runtime.services.get("conversation")
            conversation = (
                service.get(page.removeprefix("conversation:")) if service else None
            )
            if conversation is not None:
                sid = str(conversation.context.get("session_id") or "")
        if page and not runtime.ui.has_page(page):
            raise KeyError("Page not found")
        return sid

    def resolve_navigation(request: NavigationRequest) -> Navigation:
        navigation = Navigation(
            page=request.page,
            class_id=request.class_id,
            doc=request.doc,
            pages=list(dict.fromkeys(request.pages)),
        )
        with navigation_scope(navigation):
            for page in navigation.pages.copy():
                if page.startswith("conversation:") and not runtime.ui.has_page(page):
                    navigation.pages.remove(page)
                    if page == navigation.page:
                        navigation.page = ""
                elif page != navigation.page:
                    try:
                        if page.startswith(class_page_prefix):
                            prepare_class_page(page)
                        elif prepare_page(page, active=False) is None:
                            navigation.pages.remove(page)
                    except (KeyError, ServiceNotFound, ValueError):
                        navigation.pages.remove(page)
            if request.page and not navigation.page:
                navigation.page = navigation.pages[-1] if navigation.pages else ""
            if navigation.page.startswith(class_page_prefix):
                navigation.class_id, navigation.class_meta = prepare_class_page(
                    navigation.page
                )
            else:
                sid = prepare_page(navigation.page, request.doc)
                navigation.class_id = sid or request.class_id
                if navigation.class_id:
                    navigation.class_meta = runtime.services.require(
                        "input"
                    ).resolve_class(navigation.class_id)
            navigation.doc = (
                request.doc if navigation.page.startswith("reader:") else ""
            )
            if navigation.page.startswith("reader:"):
                navigation.doc = runtime.services.require("reader").navigation(
                    navigation.page
                )
            if navigation.page and navigation.page not in navigation.pages:
                navigation.pages.append(navigation.page)
        return navigation

    def request_navigation(request: NavigationRequest) -> Navigation:
        try:
            return resolve_navigation(request)
        except (KeyError, ServiceNotFound) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/ui/state")
    def ui_state(request: Request) -> JSONResponse:
        params = dict(request.query_params)
        try:
            params["pages"] = json.loads(params.get("pages", "[]"))
            navigation_request = NavigationRequest.model_validate(params)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        navigation = request_navigation(navigation_request)
        with navigation_scope(navigation):
            return JSONResponse(
                {**runtime.ui.state(), "navigation": navigation.to_dict()}
            )

    @app.post("/api/ui/navigate")
    def navigate(request: NavigationRequest) -> JSONResponse:
        navigation = request_navigation(request)
        return JSONResponse({"ok": True, "navigation": navigation.to_dict()})

    @app.get("/api/runtime")
    def runtime_status() -> JSONResponse:
        return JSONResponse(runtime.status())

    @app.post("/api/ui/action")
    def ui_action(request: ActionRequest) -> JSONResponse:
        target = request.navigation
        if request.page_id and request.page_id.startswith(class_page_prefix):
            target = target.model_copy(update={"page": request.page_id})
        navigation = request_navigation(target)
        with navigation_scope(navigation):
            result = runtime.ui.dispatch_action(
                request.action,
                request.values,
                page_id=request.page_id,
                item_id=request.item_id,
            )
            target = NavigationRequest.model_validate(navigation.to_dict())
            navigation = request_navigation(target)
            return JSONResponse(
                {
                    "ok": result.ok,
                    "message": result.message,
                    "refresh": result.refresh,
                    "open_page": result.open_page,
                    "open_url": result.open_url,
                    "data": result.data,
                    "navigation": navigation.to_dict(),
                }
            )

    @app.post("/api/ui/pages/{page_id}/open")
    def open_page(page_id: str, request: PageRequest) -> JSONResponse:
        target = request.navigation.model_copy(update={"page": page_id})
        navigation = request_navigation(target)
        return JSONResponse({"ok": True, "navigation": navigation.to_dict()})

    @app.post("/api/ui/pages/{page_id}/close")
    def close_page(page_id: str, request: PageRequest) -> JSONResponse:
        navigation = request_navigation(request.navigation)
        with navigation_scope(navigation):
            runtime.ui.close_page(page_id)
        navigation = request_navigation(
            NavigationRequest.model_validate(navigation.to_dict())
        )
        return JSONResponse({"ok": True, "navigation": navigation.to_dict()})

    @app.get("/api/artifacts/{session_id}/{subpath:path}")
    def artifact(session_id: str, subpath: str, request: Request) -> FileResponse:
        path = _safe_artifact(runtime.data_dir, session_id, subpath)
        return FileResponse(path)

    @app.api_route("/api/media", methods=["GET", "HEAD"])
    async def media(src: str, request: Request) -> StreamingResponse:
        """Relay a campus media URL so any browser can play it.

        Range requests are forwarded verbatim, so seeking works and the whole
        file is never buffered in memory.
        """

        url = _allowed_media_url(src)
        client: httpx2.AsyncClient | None = getattr(
            request.app.state, "media_client", None
        )
        if client is None:
            raise HTTPException(status_code=503, detail="media relay unavailable")

        headers: dict[str, str] = {}
        range_header = request.headers.get("range")
        if range_header:
            headers["Range"] = range_header
        if_range = request.headers.get("if-range")
        if if_range:
            headers["If-Range"] = if_range

        upstream_request = client.build_request(
            "HEAD" if request.method == "HEAD" else "GET", url, headers=headers
        )
        try:
            upstream = await client.send(upstream_request, stream=True)
        except httpx2.HTTPError as exc:
            logger.warning("media relay failed for %s: %s", url, exc)
            raise HTTPException(status_code=502, detail=f"media relay failed: {exc}")

        passthrough = {
            name: value
            for name in _MEDIA_PASSTHROUGH_HEADERS
            if (value := upstream.headers.get(name))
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

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        if auth_store.check(ws.cookies.get(AUTH_COOKIE, "")) is None:
            await ws.close(code=4401)
            return
        await ws.accept()
        broadcaster.add(ws)
        try:
            await ws.send_json(
                {"type": WebSocketMessageType.REFRESH, "reason": "connected"}
            )
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            broadcaster.remove(ws)

    return app
