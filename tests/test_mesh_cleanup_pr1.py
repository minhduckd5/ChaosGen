"""Lab Mesh PR1 — Chaos Mesh kind normalization and ownership helpers."""

from __future__ import annotations

from unittest.mock import MagicMock

from chaosgen.modules.k8s_native import (
    KIND_TO_PLURAL,
    NativeK8sBackend,
    chaos_plural,
    normalize_chaos_kind,
)
from chaosgen.orchestrator import ChaosOrchestrator


def test_normalize_chaos_kind_case_insensitive():
    assert normalize_chaos_kind("NetworkChaos") == "NetworkChaos"
    assert normalize_chaos_kind("networkchaos") == "NetworkChaos"
    assert normalize_chaos_kind("NETWORKCHAOS") == "NetworkChaos"
    assert normalize_chaos_kind("podchaos") == "PodChaos"
    assert normalize_chaos_kind("bogus") is None


def test_chaos_plural_from_lowercase():
    assert chaos_plural("networkchaos") == "networkchaos"
    assert chaos_plural("NetworkChaos") == KIND_TO_PLURAL["NetworkChaos"]


def test_delete_object_lowercase_kind_uses_chaos_api_not_apps():
    backend = NativeK8sBackend.__new__(NativeK8sBackend)
    backend.timeout_s = 5
    custom = MagicMock()
    backend._custom = MagicMock(return_value=custom)  # type: ignore[method-assign]
    backend._wait_gone = MagicMock()  # type: ignore[method-assign]

    backend._delete_object("networkchaos", "ai-net-cart", "default", force=False, timeout=5)

    custom.delete_namespaced_custom_object.assert_called_once()
    args = custom.delete_namespaced_custom_object.call_args
    assert args[0][0] == "chaos-mesh.org"
    assert args[0][1] == "v1alpha1"
    assert args[0][3] == "networkchaos"
    assert args[0][4] == "ai-net-cart"
    backend._wait_gone.assert_called_once()


def test_ownership_matches_requires_aio_and_run_id():
    backend = NativeK8sBackend.__new__(NativeK8sBackend)
    obj = {
        "metadata": {
            "labels": {
                "chaosgen.io/owned-by": "aio",
                "chaosgen.io/run-id": "run-1",
            }
        }
    }
    assert backend.ownership_matches(obj, run_id="run-1") is True
    assert backend.ownership_matches(obj, run_id="other") is False
    assert backend.ownership_matches({"metadata": {"labels": {}}}, run_id="run-1") is False


def test_resolve_tracking_api_resource_missing_on_404_page():
    orch = ChaosOrchestrator()
    declared = {
        "kind": "NetworkChaos",
        "name": "x",
        "namespace": "default",
        "run_id": "r1",
        "path": "/tmp/x.yaml",
    }
    tracked = orch._resolve_manifest_tracking(
        declared, {"success": False, "error": "(404)\nReason: Not Found\n404 page not found"}
    )
    assert tracked is not None
    assert tracked["ownership"] == "api_resource_missing"


def test_resolve_tracking_success_without_native_is_inconclusive():
    """Success without GET capability must not become apply_acked."""
    orch = ChaosOrchestrator()
    declared = {"kind": "NetworkChaos", "name": "x", "namespace": "default", "run_id": "r1"}
    tracked = orch._resolve_manifest_tracking(
        declared, {"success": True, "uid": "uid-abc"}
    )
    assert tracked is not None
    assert tracked["ownership"] == "inconclusive"
    assert tracked["ownership"] != "apply_acked"


def test_resolve_tracking_rejects_foreign_object():
    orch = ChaosOrchestrator()
    native = MagicMock()
    native.get_chaos_object.return_value = {
        "metadata": {"labels": {"app": "other"}, "uid": "u1"}
    }
    native.ownership_matches.return_value = False
    kube = MagicMock()
    kube._native = native
    orch.get_module = MagicMock(return_value=kube)  # type: ignore[method-assign]

    declared = {
        "kind": "NetworkChaos",
        "name": "shared-name",
        "namespace": "default",
        "run_id": "r1",
    }
    tracked = orch._resolve_manifest_tracking(
        declared, {"success": False, "error": "timeout waiting for apiserver"}
    )
    assert tracked is not None
    assert tracked["ownership"] == "ownership_mismatch"
    native.ownership_matches.assert_called()
