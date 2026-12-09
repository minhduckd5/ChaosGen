"""Which pods a target names, read from the cluster rather than from a payload.

By default a target ``name`` selects ``<label_key>=<name>``. Some labs label their pods
differently (for example ``app.kubernetes.io/component=app``), so that selector matches no pod.
Then the Deployment or StatefulSet called ``name`` gives its own ``spec.selector.matchLabels``:
exactly that workload's pods, no wider. A caller never widens this: a selector that is not the
default must equal the live workload's selector, checked again before every run.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

PIN_KEYS = frozenset({"pinned_pod", "pod_name", "pod_uid", "pod_ip", "uid", "ip"})


def label_selector(selector: Optional[dict], label_key: str, name: str) -> dict[str, str]:
    """The Kubernetes labels of a target selector, without pin metadata; the default when none is left."""
    labels = {k: v for k, v in (selector or {}).items() if k not in PIN_KEYS and v is not None and str(v) != ""}
    return labels or {label_key: name}


def _inject(settings: Any) -> Any:
    inject = getattr(settings, "inject", None)
    return inject if inject is not None and getattr(inject, "enabled", False) else None


def _api_client(inject: Any, namespace: str) -> Any:
    from chaosgen.modules.k8s_native import NativeK8sBackend

    return NativeK8sBackend(kubeconfig=getattr(inject, "kubeconfig", None), context=getattr(inject, "context", None),
                            default_namespace=namespace, dry_run=True)._client()


def workload_match_labels(api_client: Any, namespace: str, name: str) -> Optional[dict[str, str]]:
    """matchLabels of the Deployment, else the StatefulSet, called ``name``; None when absent or set-based."""
    from kubernetes import client
    from kubernetes.client.rest import ApiException

    apps = client.AppsV1Api(api_client)
    for read in (apps.read_namespaced_deployment, apps.read_namespaced_stateful_set):
        try:
            workload = read(name, namespace, _request_timeout=10)
        except ApiException as exc:
            if exc.status == 404:
                continue
            raise
        selector = getattr(getattr(workload, "spec", None), "selector", None)
        if selector is None or getattr(selector, "match_expressions", None):
            return None  # a set-based selector cannot be written as labelSelectors without widening it
        return dict(getattr(selector, "match_labels", None) or {}) or None
    return None


def _namespace(target: Any, inject: Any) -> str:
    return getattr(target, "namespace", None) or getattr(inject, "default_namespace", None) or "default"


def is_workload_selector(settings: Any, target: Any) -> bool:
    """True only when the selector's labels equal the live selector of the workload the target names."""
    inject = _inject(settings)
    name = getattr(target, "name", None)
    if inject is None or not name:
        return False
    namespace = _namespace(target, inject)
    try:
        live = workload_match_labels(_api_client(inject, namespace), namespace, name)
    except Exception as exc:
        logger.info("Workload selector of %s/%s unavailable: %s", namespace, name, exc)
        return False
    return live is not None and dict(getattr(target, "selector", None) or {}) == live
