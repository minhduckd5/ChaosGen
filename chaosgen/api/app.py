"""FastAPI application factory for the ChaosGen API sidecar."""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath
import threading
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from chaosgen.api.routes import (
    ai,
    audit,
    batch,
    catalog_runs,
    chat,
    connect,
    control,
    events,
    experiments,
    health,
    lab_domain,
    lab_mesh,
    host_faults,
    ml_models,
    modules,
    pending,
    runs,
    secrets,
    settings,
    status,
    telemetry,
    templates,
    tools,
    verdict,
)
from chaosgen.orchestrator import ChaosOrchestrator


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    orch = getattr(app.state, "orchestrator", None)
    if orch is None:
        from chaosgen.storage.run_queue import default_queue_path

        app.state.orchestrator = ChaosOrchestrator()
        app.state.orchestrator.enable_queue_persistence(default_queue_path())
    if getattr(app.state, "mutating_lock", None) is None:
        app.state.mutating_lock = threading.Lock()
    yield


def create_app(
    *,
    orchestrator: Optional[ChaosOrchestrator] = None,
    mutating_lock: Optional[threading.Lock] = None,
    serve_frontend: Optional[bool] = None,
) -> FastAPI:
    """
    Build the ChaosGen API app.

    Dual-inject (GUI process + this API process) is an operational limit — not
    a cross-process mutex. Mutating routes serialize on ``mutating_lock``.
    """
    app = FastAPI(
        title="ChaosGen API",
        version="0.2.0",
        description=(
            "Additive HTTP surface for ChaosGen. "
            "Do not run alongside GUI inject (dual-inject operational limit). "
            "Mutating routes require X-Operator-Name and are serialized in-process."
        ),
        lifespan=_lifespan,
    )
    if orchestrator is not None:
        app.state.orchestrator = orchestrator
    if mutating_lock is not None:
        app.state.mutating_lock = mutating_lock

    # Optional dev-only CORS
    env = os.getenv("CHAOSGEN_ENV", "").lower()
    cors_dev = os.getenv("CHAOSGEN_CORS_DEV", "0")
    if env in ("dev", "development") or cors_dev in ("1", "true"):
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=[
                "http://localhost:5173",
                "http://127.0.0.1:5173",
                "http://localhost:3000",
                "http://127.0.0.1:3000",
                "http://localhost:8765",
                "http://127.0.0.1:8765",
            ],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # Register all API endpoints
    app.include_router(health.router)
    app.include_router(status.router)
    app.include_router(pending.router)
    app.include_router(control.router)
    app.include_router(audit.router)
    app.include_router(verdict.router)
    app.include_router(telemetry.router)
    app.include_router(lab_domain.router)
    app.include_router(ml_models.router)
    app.include_router(modules.router)
    app.include_router(templates.router)
    app.include_router(batch.router)
    app.include_router(catalog_runs.router)
    app.include_router(tools.router)
    app.include_router(experiments.router)
    app.include_router(runs.router)
    app.include_router(settings.router)
    app.include_router(secrets.router)
    app.include_router(ai.router)
    app.include_router(events.router)
    app.include_router(chat.router)
    app.include_router(connect.router)
    app.include_router(lab_mesh.router)
    app.include_router(host_faults.router)

    # Vite serves the development UI; bundled assets require explicit enablement.
    web_dist = Path(__file__).resolve().parent.parent.parent / "web" / "dist"
    if serve_frontend is None:
        serve_frontend = os.getenv("CHAOSGEN_SERVE_FRONTEND") == "1"
    if serve_frontend and web_dist.is_dir():
        index_html = web_dist / "index.html"
        app.mount("/assets", StaticFiles(directory=str(web_dist / "assets")), name="web_assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str):
            # MODIFIED: SPA fallback must never expose files outside the built app.
            relative = Path(full_path)
            # Windows rules on every OS: on Linux "C:\x" or "\\host\share" would otherwise be a plain
            # filename and fall through to the index instead of being refused.
            windows = PureWindowsPath(full_path)
            if (relative.is_absolute() or relative.drive or ".." in relative.parts
                    or windows.is_absolute() or windows.drive or ".." in windows.parts):
                raise HTTPException(404, "Not found")
            candidate = (web_dist / relative).resolve()
            if not candidate.is_relative_to(web_dist.resolve()):
                raise HTTPException(404, "Not found")
            if candidate.is_file() and full_path != "":
                from starlette.responses import FileResponse
                return FileResponse(candidate)
            from starlette.responses import FileResponse
            return FileResponse(index_html)

    return app


# MODIFIED: uvicorn target chaosgen.api.app:app requires a module-level ASGI instance
app = create_app()
