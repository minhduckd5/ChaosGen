"""Bounded numeric-only lab capture for an explicitly selected smoke window.

Metadata is supplied from a read-only Kubernetes projection. No credentials,
raw log requests, retries, model loads, scheduler or fault operations exist here.
"""

import hashlib
import json
import time
import urllib.parse
import urllib.request

from chaosgen.ingestion.lab_candidate_smoke import plan_queries
from chaosgen.ingestion.lab_domain_bundle import validate_matrix
from chaosgen.ingestion.lab_candidate_labels import policy, project_matrix

def query_catalogue(http_queries):
    container = ('{__name__=~"container_cpu_usage_seconds_total|container_memory_working_set_bytes",'
                 'namespace="default",container!="",container!="POD"}')
    network = ('{__name__=~"container_network_receive_bytes_total|container_network_transmit_bytes_total",'
               'namespace="default",pod!="",interface!="lo"}')
    raw = f'label_replace(({container} or {network}), "source_metric", "$1", "__name__", "(.*)")'
    selectors = {
        "resource_raw": raw, "resource_clock": f"timestamp({raw})",
        "capacity_raw": 'kube_pod_container_resource_limits{namespace="default",resource=~"cpu|memory"}',
        "baseline_workload_ready": 'min_over_time(kube_pod_status_ready{namespace="default",condition="true"}[60s])',
        "pod_identity": 'max by (namespace,pod,uid) (kube_pod_info{namespace="default"})',
        "pod_owner": 'kube_pod_owner{namespace="default",owner_kind="ReplicaSet",owner_is_controller="true"}',
        "replicaset_owner": 'kube_replicaset_owner{namespace="default",owner_kind="Deployment",owner_is_controller="true"}',
        "desired_replicas": 'kube_deployment_spec_replicas{namespace="default"}',
        **http_queries,
        "log_volume": 'sum by (app) (rate({namespace="default",app=~"adservice|cartservice|checkoutservice|currencyservice|emailservice|frontend|paymentservice|productcatalogservice|recommendationservice|redis-cart|shippingservice"}[60s]))',
        "log_error_rate": 'sum by (app) (rate({namespace="default",app=~"adservice|cartservice|checkoutservice|currencyservice|emailservice|frontend|paymentservice|productcatalogservice|recommendationservice|redis-cart|shippingservice"} |~ "(?i)error|fatal|panic|critical" [60s]))',
    }
    # No generic pipeline-drop zero is synthesized. Without independent
    # completeness evidence, the existing transform leaves HTTP inputs UNKNOWN.
    return [{"role": role, "service": "loki" if role.startswith("log_") else "prometheus",
             "query": query, "lookback_seconds": 300, "allowed_labels": sorted(policy(role)[0]),
             "required_labels": {}} for role, query in selectors.items()]


def source_proof(metadata, scaler_entries, endpoints, http_source):
    expected = {value["entity"]: (json.loads(key)[0], json.loads(key)[2])
                for key, value in scaler_entries.items()}
    deployments = {row["name"]: row["uid"] for row in metadata["deployments"]}
    unknown = [name for name, (_, uid) in expected.items() if deployments.get(name) != uid]
    if unknown:
        raise ValueError("Current Deployment UID missing or changed: " + ", ".join(sorted(unknown)))
    fingerprint = hashlib.sha256(json.dumps(endpoints, sort_keys=True).encode()).hexdigest()
    identities = {name: {"entity_uid": uid, "namespace": "default", "kind": "Deployment",
                         "cluster_fingerprint": cluster, "source_fingerprint": fingerprint,
                         "entity_key": f"default/Deployment/{name}/{uid}"}
                  for name, (cluster, uid) in expected.items()}
    replica_sets = {row["name"]: row for row in metadata["replicasets"]}
    owners = {}
    for pod in metadata["pods"]:
        rs = replica_sets.get(pod["replicaset"])
        if rs is None or rs["deployment"] not in expected:
            continue
        deployment = rs["deployment"]
        owners[pod["name"]] = {"deployment": deployment, "matched_owner_slots": 0,
            "binding": {"pod_uid": pod["uid"], "replicaset": rs["name"],
                        "replicaset_uid": rs["uid"], "deployment_uid": deployments[deployment]}}
    missing = set(expected) - {owner["deployment"] for owner in owners.values()}
    if missing:
        raise ValueError("Current pod ownership missing: " + ", ".join(sorted(missing)))
    return {"namespace": "default", "source_fingerprint": fingerprint,
            "ownership": owners, "identity_metadata": identities,
            "native_http_unsampled": True, "http_source": http_source,
            "pipeline_labels": http_source["labels"]}


class NumericTransport:
    def __init__(self, endpoints, *, pod_uids=None, response_sink=None):
        self.endpoints = endpoints
        self.attempts = []
        self.pod_uids = pod_uids
        self.response_sink = response_sink
        self.identities = {}

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None

        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def __call__(self, request):
        path = "/api/v1/query_range" if request["service"] == "prometheus" else "/loki/api/v1/query_range"
        params = {key: request[key] for key in ("query", "start", "end", "step")}
        if request["service"] == "loki":
            params.update(start=str(round(params["start"] * 1e9)), end=str(round(params["end"] * 1e9)))
        self.attempts.append({"role": request["role"], "start": request["start"], "end": request["end"]})
        url = self.endpoints[request["service"]].rstrip("/") + path + "?" + urllib.parse.urlencode(params)
        started = time.monotonic()
        with self.opener.open(url, timeout=15) as response:
            data = response.read(16 * 2**20 + 1)
        if len(data) > 16 * 2**20 or time.monotonic() - started > 30:
            raise ValueError("Numeric response exceeds smoke budget")
        body = json.loads(data)
        if body.get("data", {}).get("resultType") == "matrix":
            try:
                for series in body["data"]["result"]:
                    for stamp, value in series["values"]:
                        float(stamp)
                        float(value)
            except (TypeError, ValueError):
                raise ValueError("Numeric samples required before capture") from None
            # Persist the numeric source bytes before projection/validation when
            # the authorized caller provides an output sink; never raw streams.
            if self.response_sink:
                self.response_sink(request, body)
            _, permitted = policy(request["role"])
            unexpected = sorted({name for series in body["data"]["result"]
                                 for name in series["metric"]
                                 if name not in permitted})
            if unexpected:
                # Schema keys only: never persist values or relax the label
                # boundary after a failed source request.
                self.attempts[-1]["unexpected_label_names"] = unexpected
                raise ValueError("Unapproved source label names: " + ", ".join(unexpected))
            body, projection = project_matrix(body, request["role"],
                registry=self.identities, pod_uids=self.pod_uids)
            self.attempts[-1]["projection"] = projection
        validate_matrix(body, request)
        if not body["data"]["result"] and request["role"] != "log_error_rate":
            raise ValueError("Required source returned no series: " + request["role"])
        return body


def capture_window(window, proof, queries, transport, *, holdout_exception_session=None):
    requests = plan_queries(window, queries, holdout_exception_session=holdout_exception_session)
    items = []
    for request in requests:
        items.append({"request": request, "response": transport(request)})
    return {"schema": "lab-candidate-numeric-capture/1", "registration": {
        "window_id": f"owner-smoke-session-{window.session}", "context": "read_only_demo",
        "support_start": window.earliest_support, "support_end": window.end,
        "source_fingerprint": proof["source_fingerprint"], "source_proof": proof,
    }, "items": items, "analysis_start": window.start, "analysis_end": window.end,
        "source_label": "owner-authorized live lab numeric aggregates",
        "holdout_overlap": window.holdout_overlap}
