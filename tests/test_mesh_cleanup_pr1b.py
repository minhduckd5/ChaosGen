"""Lab Mesh PR1b — success-path ownership, 404 classes, intent ledger (mocks)."""

from __future__ import annotations

from unittest.mock import MagicMock
import pytest

from chaosgen.modules.k8s_native import OwnershipConflict, NativeK8sBackend
from chaosgen.orchestrator import ChaosOrchestrator


@pytest.fixture(autouse=True)
def _generated_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def _owned(uid: str, run_id: str = "run-1") -> dict:
    return {
        "metadata": {
            "uid": uid,
            "labels": {
                "chaosgen.io/owned-by": "aio",
                "chaosgen.io/run-id": run_id,
            },
        }
    }


def test_success_path_requires_get_verification():
    orch = ChaosOrchestrator()
    native = MagicMock()
    native.get_chaos_object.return_value = _owned("uid-1")
    native.ownership_matches.return_value = True
    kube = MagicMock()
    kube._native = native
    orch.get_module = MagicMock(return_value=kube)  # type: ignore[method-assign]

    declared = {
        "kind": "NetworkChaos",
        "name": "n1",
        "namespace": "default",
        "run_id": "run-1",
    }
    tracked = orch._resolve_manifest_tracking(
        declared, {"success": True, "uid": "uid-1", "ownership_verified": True}
    )
    assert tracked is not None
    assert tracked["ownership"] == "apply_verified"
    assert tracked["uid"] == "uid-1"
    native.get_chaos_object.assert_called()


def test_success_path_ownership_mismatch_kept_in_ledger_not_active():
    orch = ChaosOrchestrator()
    native = MagicMock()
    native.get_chaos_object.return_value = {
        "metadata": {"uid": "uid-x", "labels": {"chaosgen.io/owned-by": "other"}}
    }
    native.ownership_matches.return_value = False
    kube = MagicMock()
    kube._native = native
    orch.get_module = MagicMock(return_value=kube)  # type: ignore[method-assign]

    declared = {
        "kind": "NetworkChaos",
        "name": "n1",
        "namespace": "default",
        "run_id": "run-1",
    }
    tracked = orch._resolve_manifest_tracking(
        declared, {"success": True, "uid": "uid-x"}
    )
    assert tracked["ownership"] == "ownership_mismatch"
    orch._update_manifest_intent(declared, tracked, {"success": True, "uid": "uid-x"})
    assert orch.manifest_intents[0]["ownership"] == "ownership_mismatch"
    assert tracked["ownership"] not in ("apply_verified", "probe_owned")


def test_success_path_uid_mismatch_blocks_cleanup_pass():
    orch = ChaosOrchestrator()
    native = MagicMock()
    native.get_chaos_object.return_value = _owned("uid-live")
    native.ownership_matches.return_value = True
    kube = MagicMock()
    kube._native = native
    orch.get_module = MagicMock(return_value=kube)  # type: ignore[method-assign]

    declared = {
        "kind": "NetworkChaos",
        "name": "n1",
        "namespace": "default",
        "run_id": "run-1",
    }
    tracked = orch._resolve_manifest_tracking(
        declared, {"success": True, "uid": "uid-reported"}
    )
    assert tracked["ownership"] == "uid_mismatch"
    orch.manifest_intents.append({**declared, "ownership": "uid_mismatch", "uid": "uid-live"})
    status = orch._rollback_manifests()
    assert status == "inconclusive"


def test_api_resource_missing_distinct_from_object_not_found():
    orch = ChaosOrchestrator()
    declared = {
        "kind": "NetworkChaos",
        "name": "n1",
        "namespace": "default",
        "run_id": "run-1",
    }
    orch.manifest_intents.append(dict(declared))
    tracked = orch._resolve_manifest_tracking(
        declared,
        {
            "success": False,
            "error": "(404)\n404 page not found",
            "error_class": "api_resource_missing",
        },
    )
    assert tracked["ownership"] == "api_resource_missing"
    orch._update_manifest_intent(
        declared,
        tracked,
        {"success": False, "error_class": "api_resource_missing"},
    )
    assert orch.manifest_intents[0]["ownership"] == "api_resource_missing"
    # API missing → nothing owned → cleanup may pass
    status = orch._rollback_manifests()
    assert status == "pass"

    # Object GET 404 (CRD exists, object absent) is a different class.
    orch2 = ChaosOrchestrator()
    native = MagicMock()
    native.get_chaos_object.return_value = None
    kube = MagicMock()
    kube._native = native
    orch2.get_module = MagicMock(return_value=kube)  # type: ignore[method-assign]
    declared2 = dict(declared)
    tracked2 = orch2._resolve_manifest_tracking(
        declared2, {"success": False, "error": "apply failed: conflict"}
    )
    assert tracked2["ownership"] == "nothing_created"
    assert tracked2.get("error_class") == "object_not_found"


def test_timeout_inconclusive_blocks_cleanup_pass():
    orch = ChaosOrchestrator()
    declared = {
        "kind": "NetworkChaos",
        "name": "n1",
        "namespace": "default",
        "run_id": "run-1",
        "ownership": "inconclusive",
    }
    orch.manifest_intents.append(declared)
    status = orch._rollback_manifests()
    assert status == "inconclusive"


def test_create_or_replace_refuses_foreign_before_patch():
    backend = NativeK8sBackend.__new__(NativeK8sBackend)
    backend.default_namespace = "default"
    backend.timeout_s = 5
    custom = MagicMock()
    backend._custom = MagicMock(return_value=custom)  # type: ignore[method-assign]
    backend.get_chaos_object = MagicMock(  # type: ignore[method-assign]
        return_value={"metadata": {"labels": {"chaosgen.io/owned-by": "foreign"}}}
    )
    backend.ownership_matches = MagicMock(return_value=False)  # type: ignore[method-assign]

    doc = {
        "apiVersion": "chaos-mesh.org/v1alpha1",
        "kind": "NetworkChaos",
        "metadata": {"name": "n1", "namespace": "default"},
    }
    try:
        backend._create_or_replace(doc, run_id="run-1")
        assert False, "expected OwnershipConflict"
    except OwnershipConflict:
        pass
    custom.create_namespaced_custom_object.assert_not_called()
    custom.patch_namespaced_custom_object.assert_not_called()
