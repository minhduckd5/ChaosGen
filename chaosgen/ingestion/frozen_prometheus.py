"""Owner-pinned Prometheus source for the frozen pilot; disabled unless explicitly enabled."""
from __future__ import annotations

import copy
import json
import math
import os
import re
import time
from pathlib import Path

from chaosgen.ingestion.frozen_http import FrozenHTTPTransport
from chaosgen.ingestion.frozen_live import query_catalogue
from chaosgen.ml import frozen_pilot as pilot

SOURCE_PATH = Path("models") / pilot.BUNDLE_NAME / "live-source-approval.json"
IDENTITY_LIMITS = {"future_clock_skew_seconds": 1, "stale_after_seconds": 90}


def identity_catalogue(bindings):
    pods = "^(" + "|".join(re.escape(b["pod"]) for b in bindings.values()) + ")$"
    replicas = "^(" + "|".join(re.escape(b["replicaset"]) for b in bindings.values()) + ")$"
    specs = {
        "pod_identity": ('kube_pod_info{namespace="default",pod=~' + json.dumps(pods) + '}',
                         "namespace,pod,uid,node"),
        "pod_owner": ('kube_pod_owner{namespace="default",owner_kind="ReplicaSet",owner_is_controller="true",pod=~'
                      + json.dumps(pods) + '}', "namespace,pod,owner_kind,owner_name"),
        "replicaset_owner": ('kube_replicaset_owner{namespace="default",owner_kind="Deployment",owner_is_controller="true",replicaset=~'
                             + json.dumps(replicas) + '}', "namespace,replicaset,owner_kind,owner_name"),
    }
    output = {}
    for role, (selector, groups) in specs.items():
        output[role] = f"max by ({groups}) ({selector})"
        output[role + "_sample_clock"] = f"min by ({groups}) (timestamp({selector}))"
    return output


def load_source(root, expected_sha256):
    """Verify local owner bytes before any socket is opened; leave the original bundle unchanged."""
    root = Path(root).resolve()
    approval_path = root / pilot.APPROVAL_PATH
    path = root / SOURCE_PATH
    if (not path.resolve().is_relative_to(root) or path.parent.is_symlink()
            or not approval_path.resolve().is_relative_to(root)):
        raise ValueError("Live approval escaped the owned project")
    try:
        approval = pilot._read_pinned(approval_path, pilot.APPROVAL_SHA256)
        source = pilot._read_pinned(path, expected_sha256)
    except FileNotFoundError as exc:
        raise pilot.FrozenAdmissionError("No eligible detector: pilot or live source approval missing.") from exc
    except (OSError, ValueError) as exc:
        raise pilot.FrozenAdmissionError("No eligible detector: pilot or live source approval pin mismatch; files were altered.") from exc
    if (source["schema"] != "frozen-live-source/1" or source["bindings"] != approval["bindings"]
            or source.get("identity_limits") != IDENTITY_LIMITS
            or source["source_provenance"] != approval["source_provenance"]
            or not source["owner_authorization"] or set(source["controllers"]) != set(approval["bindings"])):
        raise ValueError("Live source approval differs from the frozen binding")
    for service, controller in source["controllers"].items():
        if (set(controller) != {"deployment", "deployment_uid", "replicaset_uid"}
                or controller["deployment"] != service
                or any(not isinstance(v, str) or not v for v in controller.values())):
            raise ValueError("Pinned controller chain is incomplete")
    pilot.admit_frozen_pilot(source["bindings"], source_provenance=source["source_provenance"], root=root)
    return source


class FrozenPrometheusSource:
    def __init__(self, source, *, start, end, transport_factory=FrozenHTTPTransport,
                 clock=time.monotonic, wall_clock=time.time):
        if (type(start) is not int or type(end) is not int or start % 60 or end % 60
                or start < 360 or not 0 < end - start <= 86400 or end > wall_clock() - 60):
            raise ValueError("A completed UTC minute window of at most 24 hours is required")
        self.source = copy.deepcopy(source)
        self.clock, self.wall_clock = clock, wall_clock
        self.identity_queries = identity_catalogue(source["bindings"])
        self.queries = query_catalogue(source["bindings"])
        self.requests = []
        for first in range(start - 360, end + 1, 360 * 60):
            last = min(first + 359 * 60, end)
            for role, expression in self.queries.items():
                self.requests.append({"role": role, "query": expression, "start": first, "end": last,
                                      "step": 60, "timeout_seconds": 5, "maximum_bytes": 2 * 2**20})
        specs = [("/api/v1/query", {"query": q, "timeout": "5s"})
                 for q in self.identity_queries.values()] * 2
        specs += [("/api/v1/query_range", self.params(r)) for r in self.requests]
        self.transport = transport_factory(source["origin"], specs)

    @staticmethod
    def params(request):
        return {k: request[k] for k in ("query", "start", "end", "step")} | {"timeout": "5s"}

    def query(self, request):
        if request not in self.requests:
            raise ValueError("Unregistered numeric window")
        return self.transport.get("/api/v1/query_range", self.params(request),
                                  timeout_seconds=request["timeout_seconds"])

    def read_identity(self, *, timeout_seconds):
        deadline = self.clock() + timeout_seconds
        vectors = {}
        for role, expression in self.identity_queries.items():
            left = deadline - self.clock()
            if left <= 0:
                raise TimeoutError("Identity batch exceeded five seconds")
            response = self.transport.get("/api/v1/query", {"query": expression, "timeout": "5s"},
                                          timeout_seconds=min(5, left))
            rows = response["data"]["result"]
            if len(rows) != 4:
                raise pilot.FrozenAdmissionError("No eligible detector: telemetry identity differs or is missing.")
            values = {}
            for row in rows:
                labels = row["metric"]
                if not isinstance(labels, dict) or any(not isinstance(v, str) for v in labels.values()):
                    raise ValueError("Invalid identity labels")
                key = tuple(sorted(labels.items()))
                stamp, value = map(float, row["value"])
                now = self.wall_clock()
                if (key in values or not math.isfinite(value) or not math.isfinite(stamp)
                        or not -IDENTITY_LIMITS["future_clock_skew_seconds"] <= now - stamp <= IDENTITY_LIMITS["stale_after_seconds"]):
                    raise ValueError("Stale, duplicated or invalid identity observation")
                if role.endswith("_sample_clock"):
                    if not -IDENTITY_LIMITS["future_clock_skew_seconds"] <= now - value <= IDENTITY_LIMITS["stale_after_seconds"]:
                        raise ValueError("Stale identity source clock")
                elif value != 1:
                    raise ValueError("Inactive identity mapping")
                values[key] = value
            vectors[role] = values
        expected = {"pod_identity": set(), "pod_owner": set(), "replicaset_owner": set()}
        for service, binding in self.source["bindings"].items():
            expected["pod_identity"].add(tuple(sorted({k: binding[k] for k in ("namespace", "pod", "uid", "node")}.items())))
            expected["pod_owner"].add(tuple(sorted({"namespace": binding["namespace"], "pod": binding["pod"],
                "owner_kind": "ReplicaSet", "owner_name": binding["replicaset"]}.items())))
            expected["replicaset_owner"].add(tuple(sorted({"namespace": binding["namespace"],
                "replicaset": binding["replicaset"], "owner_kind": "Deployment",
                "owner_name": self.source["controllers"][service]["deployment"]}.items())))
        for role, keys in expected.items():
            if set(vectors[role]) != keys or set(vectors[role + "_sample_clock"]) != keys:
                raise pilot.FrozenAdmissionError("No eligible detector: telemetry identity differs. Analysis stopped.")
        return {k: copy.deepcopy(self.source[k]) for k in ("bindings", "source_provenance")}


def configured_source(*, start, end):
    if os.getenv("CHAOSGEN_FROZEN_LIVE") != "1":
        raise ValueError("Live queries are not enabled. Set the explicit live switch after source qualification.")
    source = load_source(pilot.PROJECT_ROOT, os.getenv("CHAOSGEN_FROZEN_LIVE_APPROVAL_SHA256", ""))
    if source.get("qualification_only") is not False:
        raise ValueError("This source approval permits qualification only; interactive live analysis remains off.")
    return FrozenPrometheusSource(source, start=start, end=end)


def live_enabled():
    if not pilot.is_enabled() or os.getenv("CHAOSGEN_FROZEN_LIVE") != "1":
        return False
    try:
        source = pilot._read_pinned(pilot.PROJECT_ROOT / SOURCE_PATH,
                                   os.getenv("CHAOSGEN_FROZEN_LIVE_APPROVAL_SHA256", ""))
        return source.get("qualification_only") is False
    except (OSError, ValueError):
        return False
