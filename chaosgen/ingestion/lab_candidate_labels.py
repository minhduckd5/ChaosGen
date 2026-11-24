"""Role-specific numeric series projection with collision rejection, never sum.

Resource runtime fields match the pinned transform; HTTP retains its full
counter identity. Pod-level network is a separate measured family, not CPU.
"""

import json
import math

RESOURCE_FIELDS = {"source_metric", "namespace", "pod", "container", "node", "id",
                   "interface", "device", "cpu", "uid"}
RESOURCE_META = {"__name__", "fleet", "instance", "job", "image", "name"}
KSM_META = {"fleet", "instance", "job", "ksm_source", "node"}
KSM_FIELDS = {
    "capacity_raw": {"__name__", "namespace", "pod", "uid", "container", "resource", "unit"},
    "baseline_workload_ready": {"namespace", "pod", "uid", "condition"},
    "pod_identity": {"namespace", "pod", "uid"},
    "pod_owner": {"__name__", "namespace", "pod", "uid", "owner_name", "owner_kind", "owner_is_controller"},
    "replicaset_owner": {"__name__", "namespace", "replicaset", "owner_name", "owner_kind", "owner_is_controller"},
    "desired_replicas": {"__name__", "namespace", "deployment"},
}
HTTP_FIELDS = {"__name__", "cluster", "deployment_environment", "environment", "exported_job",
               "http_request_method", "http_response_status_code", "http_route", "instance", "job", "le",
               "network_protocol_name", "network_protocol_version", "server_address", "server_port",
               "service_name", "service_namespace", "telemetry_sdk_language", "telemetry_sdk_name",
               "telemetry_sdk_version", "url_scheme"}
HTTP_ROLES = {"count", "count_sample_timestamp", "buckets", "bucket_sample_timestamp"}
CPU_MEMORY = {"container_cpu_usage_seconds_total", "container_memory_working_set_bytes"}
NETWORK = {"container_network_receive_bytes_total", "container_network_transmit_bytes_total"}


def policy(role):
    if role in {"resource_raw", "resource_clock"}:
        return RESOURCE_FIELDS, RESOURCE_FIELDS | RESOURCE_META
    if role in KSM_FIELDS:
        return KSM_FIELDS[role], KSM_FIELDS[role] | KSM_META
    if role in HTTP_ROLES:
        return HTTP_FIELDS, HTTP_FIELDS
    if role in {"log_volume", "log_error_rate"}:
        return {"app"}, {"app"}
    raise ValueError("Undeclared numeric role: " + role)


def project_matrix(body, role, *, registry=None, pod_uids=None):
    """Return projected response plus counts. Registry also protects chunk joins."""
    keep, allowed = policy(role)
    registry = {} if registry is None else registry
    local = set()
    result = []
    filtered = 0
    pod_network = 0
    for series in body["data"]["result"]:
        labels = series["metric"]
        unexpected = set(labels) - allowed
        if unexpected:
            raise ValueError("Unapproved source label names: " + ", ".join(sorted(unexpected)))
        required = {"app"} if role.startswith("log_") else set()
        if role in {"resource_raw", "resource_clock"}:
            required = {"namespace", "pod", "source_metric"}
            metric = labels.get("source_metric")
            container = labels.get("container")
            if metric in CPU_MEMORY:
                if not container or container == "POD":
                    filtered += 1
                    continue
                required.add("container")
            elif metric in NETWORK:
                # The trained source is pod-network, one runtime/interface.
                # Do not mix a second named-container family into this signal.
                if container == "POD":
                    filtered += 1
                    continue
                if container:
                    raise ValueError("Named-container network differs from pinned pod-network source")
                required.add("interface")
                pod_network += 1
            else:
                raise ValueError("Unregistered resource metric")
        elif role in KSM_FIELDS:
            required = KSM_FIELDS[role] - {"__name__", "owner_is_controller"}
        elif role in HTTP_ROLES:
            required = {"cluster", "instance", "job", "service_name", "service_namespace",
                        "http_response_status_code"}
            if role.startswith("bucket"):
                required.add("le")
        if any(not labels.get(key) for key in required):
            raise ValueError("Required identity labels missing for " + role)
        projected = {key: value for key, value in labels.items() if key in keep}
        if pod_uids is not None and role in {"resource_raw", "resource_clock"}:
            uid = pod_uids.get((labels["namespace"], labels["pod"]))
            if uid:
                if projected.get("uid", uid) != uid:
                    raise ValueError("Resource pod UID mismatch")
                projected["uid"] = uid
        identity = json.dumps(projected, sort_keys=True)
        original = json.dumps(labels, sort_keys=True)
        key = (role, identity)
        if identity in local or key in registry and registry[key] != original:
            raise ValueError("Series identity collision after label projection")
        local.add(identity)
        registry[key] = original
        if role in {"resource_raw", "resource_clock"} and labels["source_metric"] in NETWORK:
            # Different runtime IDs on the same pod/interface must not add twice
            # at an evaluation point, including across saved query chunks.
            for stamp, value in series["values"]:
                if not math.isfinite(float(value)):
                    continue
                network_key = (role, "network-slot", labels["namespace"], labels["pod"],
                               labels["source_metric"], labels["interface"], float(stamp))
                if network_key in registry and registry[network_key] != identity:
                    raise ValueError("Overlapping pod-network runtimes would double count")
                registry[network_key] = identity
        result.append({"metric": projected, "values": series["values"]})
    return {**body, "data": {**body["data"], "result": result}}, {
        "input_series": len(body["data"]["result"]), "output_series": len(result),
        "filtered_container_series": filtered, "pod_network_series": pod_network}
