"""MS-D2: run history surfaces infra_id + halted from audit events."""

from __future__ import annotations

from pathlib import Path

from chaosgen.storage.audit import AuditStore, TargetClusterContext
from chaosgen.storage.run_resolver import resolve_run_history


def test_resolve_run_history_tags_infra_id_and_halt(tmp_path: Path):
    store = AuditStore(tmp_path / "audit.jsonl", actor="sre")

    store.emit(
        event_type="inject_started",
        path_used="operator_direct",
        run_id="run-k8s-1",
        experiment_name="pod-kill",
        target_cluster_context=TargetClusterContext(
            kube_context="lab",
            kube_namespace="default",
            infra_id="connect-kubernetes",
        ),
    )
    store.emit(
        event_type="rollback",
        path_used="api_halt",
        run_id="run-k8s-1",
        experiment_name="pod-kill",
        target_cluster_context=TargetClusterContext(
            kube_context="lab",
            infra_id="connect-kubernetes",
        ),
    )
    store.emit(
        event_type="inject_started",
        path_used="operator_direct",
        run_id="run-docker-1",
        experiment_name="net-delay",
        target_cluster_context=TargetClusterContext(
            docker_host="unix:///var/run/docker.sock",
        ),
    )
    store.emit(
        event_type="inject_finished",
        path_used="operator_direct",
        run_id="run-docker-1",
        experiment_name="net-delay",
        outcome="success",
        target_cluster_context=TargetClusterContext(
            docker_host="unix:///var/run/docker.sock",
        ),
    )

    runs = {r["run_id"]: r for r in resolve_run_history(audit_store=store, limit=50)}
    assert runs["run-k8s-1"]["infra_id"] == "connect-kubernetes"
    assert runs["run-k8s-1"]["halted"] is True
    assert runs["run-k8s-1"]["status"] == "ABORTED"
    assert runs["run-docker-1"]["infra_id"] == "connect-docker"
    assert runs["run-docker-1"]["outcome"] == "NOT_JUDGED"  # injection finished, nothing judged it
    assert runs["run-docker-1"]["halted"] is False
