"""Real API, empty temporary config, loopback HTTP only; no execution endpoints.

Run with -I -S and an existing --dependencies site-packages directory.
This development boundary is not an OS sandbox. Stop with Ctrl+C after browser checks.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    if not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit("Use -I -S to exclude user startup configuration")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dependencies", type=Path, required=True)
    args = parser.parse_args()
    dependencies = args.dependencies.resolve()
    if dependencies.name != "site-packages" or not dependencies.is_dir():
        raise SystemExit("Existing site-packages directory required")
    run = Path(tempfile.mkdtemp(prefix="chaosgen-frontend-readonly-")).resolve()
    sys.path.insert(0, str(ROOT))
    from scripts.verify_repository_synthetic import configure_environment, install_in_memory_event_loop
    configure_environment(run, [dependencies])
    config = run / "appdata" / "chaosgen"
    config.mkdir(parents=True)
    # A type hint avoids auto-detection processes; no cluster/profile/endpoint is configured.
    (config / "settings.yaml").write_text("hints:\n  environment: kubernetes\n  observability: []\n", encoding="utf-8")
    os.chdir(run)
    from tests.synthetic_boundary import SyntheticBoundary

    class ReadonlyBoundary(SyntheticBoundary):
        def allowed_source(self, path):
            return path.is_relative_to(ROOT / "web" / "dist") or super().allowed_source(path)

        def hook(self, event, values):
            if event == "socket.bind":
                if values[1] != ("127.0.0.1", 0):
                    self.deny(event, "bind outside ephemeral loopback")
                return
            if event == "socket.connect":
                self.deny(event, "outbound connection")
            if event == "socket.getaddrinfo":
                self.deny(event, "DNS lookup")
            if event.startswith("socket."):
                return
            return super().hook(event, values)

    boundary = ReadonlyBoundary(ROOT, run, [dependencies])
    sys.addaudithook(boundary.hook)
    install_in_memory_event_loop()
    from chaosgen.config.paths import CONFIG_DIR
    assert CONFIG_DIR.resolve() == config
    from chaosgen.api.app import create_app
    from chaosgen.api.routes.telemetry import _current_capture_model
    from fastapi import HTTPException
    from fastapi.responses import JSONResponse
    from chaosgen.orchestrator import ChaosOrchestrator
    import uvicorn

    orch = ChaosOrchestrator()
    settings = orch._cg_settings
    assert settings is not None and not settings.hints.observability
    assert not settings.anomaly.default_model_path
    assert not orch.pending_experiments and orch.state == "idle"
    try:
        _current_capture_model()
    except HTTPException as error:
        assert error.status_code == 422
        refusal = {"status": error.status_code, "detail": error.detail,
                   "evidence": "real selected-model guard, direct call; no capture HTTP POST"}
    else:
        raise AssertionError("Empty model configuration must refuse")
    app = create_app(orchestrator=orch)
    reads = {"/health", "/v1/status", "/v1/settings", "/v1/pending", "/v1/experiments/history",
             "/v1/verdict/last", "/v1/telemetry/ready", "/v1/events/stream", "/v1/runs/active/log",
             "/v1/telemetry/analyze-capture"}
    requests = []

    @app.middleware("http")
    async def readonly(request, call_next):
        path = request.url.path
        if request.method != "GET" or (path.startswith("/v1/") and path not in reads):
            requests.append({"method": request.method, "path": path, "status": 405, "blocked": True})
            (run / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            return JSONResponse({"detail": "Read-only smoke boundary: endpoint blocked"}, status_code=405)
        response = await call_next(request)
        requests.append({"method": request.method, "path": path, "status": response.status_code})
        (run / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        return response

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(32)
    port = listener.getsockname()[1]
    receipt = {"url": f"http://127.0.0.1:{port}", "config": str(config), "capture_refusal": refusal,
               "requests": requests, "denied_operations": boundary.denials,
               "http_methods_allowed": ["GET"], "outbound_connections_allowed": False}
    (run / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps({"smoke": receipt["url"], "receipt": str(run / "receipt.json"), "capture": refusal}), flush=True)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, loop="asyncio", lifespan="on"))
    loop = asyncio.get_event_loop_policy().new_event_loop()
    try:
        loop.run_until_complete(server.serve(sockets=[listener]))
    finally:
        loop.close()
        (run / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
