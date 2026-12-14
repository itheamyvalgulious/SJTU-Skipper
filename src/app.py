from __future__ import annotations

import logging
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from config import SHUTDOWN_TIMEOUT, AppConfig, load_config
from core.runtime import Runtime, build_runtime
from plugins.builtin import builtin_plugins

logger = logging.getLogger("lecture_agent.app")


def build_default_runtime(config: AppConfig | None = None) -> Runtime:
    config = load_config() if config is None else config.resolve()
    plugins = builtin_plugins(config)
    return build_runtime(config, plugins=plugins)


def create_app(runtime: Runtime | None = None, *, config: AppConfig | None = None):
    from api.server import create_app as create_api_app

    if runtime is None:
        runtime = build_default_runtime(config)
    app = create_api_app(runtime)
    frontend_dir = Path(__file__).with_name("frontend") / "dist"
    if frontend_dir.is_dir():
        app.mount("/static", StaticFiles(directory=frontend_dir), name="static")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        if path == "api" or path.startswith(("api/", "static/")):
            raise HTTPException(status_code=404, detail="not found")
        index = frontend_dir / "index.html"
        if not index.is_file():
            raise HTTPException(status_code=503, detail="Frontend build is missing")
        return FileResponse(index)

    return app


def run_server(
    *,
    config: AppConfig | None = None,
    runtime: Runtime | None = None,
) -> None:
    import uvicorn

    config = runtime.config if runtime is not None else config or load_config()
    app = create_app(runtime, config=config)
    uvicorn.run(
        app,
        host=config.host,
        port=config.port,
        log_level=config.log_level.lower(),
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT,
    )


__all__ = [
    "Runtime",
    "build_default_runtime",
    "create_app",
    "run_server",
]
