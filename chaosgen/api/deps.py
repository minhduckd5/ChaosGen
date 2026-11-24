"""FastAPI dependencies: process-local orchestrator, operator header, mutating lock."""

from __future__ import annotations

import os
import threading
from typing import Annotated, Optional

from fastapi import Depends, Header, HTTPException, Request

from chaosgen.orchestrator import ChaosOrchestrator

OPERATOR_HEADER = "X-Operator-Name"
GATEWAY_SECRET_HEADER = "X-Gateway-Secret"
GATEWAY_SECRET_ENV = "CHAOSGEN_GATEWAY_SECRET"


def get_orchestrator(request: Request) -> ChaosOrchestrator:
    orch = getattr(request.app.state, "orchestrator", None)
    if orch is None:
        raise HTTPException(status_code=503, detail="orchestrator not initialized")
    return orch


def get_mutating_lock(request: Request) -> threading.Lock:
    lock = getattr(request.app.state, "mutating_lock", None)
    if lock is None:
        raise HTTPException(status_code=503, detail="mutating lock not initialized")
    return lock


def require_operator_name(
    x_operator_name: Annotated[Optional[str], Header(alias=OPERATOR_HEADER)] = None,
) -> str:
    actor = (x_operator_name or "").strip()
    if not actor:
        raise HTTPException(
            status_code=401,
            detail=f"missing or blank {OPERATOR_HEADER} header",
        )
    return actor


def require_gateway_secret_if_configured(
    x_gateway_secret: Annotated[
        Optional[str], Header(alias=GATEWAY_SECRET_HEADER)
    ] = None,
) -> None:
    """When CHAOSGEN_GATEWAY_SECRET is set, mutating callers must send matching header."""
    expected = (os.environ.get(GATEWAY_SECRET_ENV) or "").strip()
    if not expected:
        return
    provided = (x_gateway_secret or "").strip()
    if provided != expected:
        raise HTTPException(
            status_code=401,
            detail=f"missing or invalid {GATEWAY_SECRET_HEADER} header",
        )


OrchestratorDep = Annotated[ChaosOrchestrator, Depends(get_orchestrator)]
MutatingLockDep = Annotated[threading.Lock, Depends(get_mutating_lock)]
OperatorDep = Annotated[str, Depends(require_operator_name)]
GatewaySecretDep = Annotated[None, Depends(require_gateway_secret_if_configured)]


class MutatingContext:
    """
    Context manager encapsulating the mutating lock, operator validation,
    and audit context setting.
    """

    def __init__(
        self,
        orch: ChaosOrchestrator,
        lock: threading.Lock,
        operator: str,
        path_used: str = "api_hitl",
    ):
        self.orch = orch
        self.lock = lock
        self.operator = operator
        self.path_used = path_used

    def __enter__(self) -> MutatingContext:
        self.lock.acquire()
        self.orch.set_audit_context(actor=self.operator, path_used=self.path_used)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.lock.release()


def get_mutating_context(
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
) -> MutatingContext:
    return MutatingContext(orch, lock, operator)


MutatingContextDep = Annotated[MutatingContext, Depends(get_mutating_context)]
