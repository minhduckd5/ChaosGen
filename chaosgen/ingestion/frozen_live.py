"""Bounded query adapter shared by simulated and owner-approved numeric sources."""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

from chaosgen.ml import frozen_capture as capture
from chaosgen.ml import frozen_pilot as pilot


def query_catalogue(bindings: dict) -> dict[str, str]:
    """Query only the four pinned Pods and their Pod-root resource cgroups."""
    selectors = {"resources": [], "network": []}
    clocks = {"resources": [], "network": []}
    for binding in bindings.values():
        labels = ",".join(f"{key}={json.dumps(binding[key])}" for key in ("namespace", "node", "pod"))
        for role in selectors:
            metrics = "|".join(m for m in capture.METRICS if m.startswith("container_network") == (role == "network"))
            scope = labels + ',job=~"k3s-cadvisor.*"'
            scope += (',container="",id=' + json.dumps(binding["pod_cgroup_id"])
                      if role == "resources" else ',interface!="lo"')
            selectors[role].append('{__name__=~"' + metrics + '",' + scope + '}')
            for metric in metrics.split("|"):
                # Read storage sample time before label functions can replace it with evaluation time.
                clocks[role].append('label_replace(timestamp(' + metric + '{' + scope
                    + '}),"source_metric",' + json.dumps(metric) + ',"",".*")')
    output = {}
    for role, parts in selectors.items():
        query = 'label_replace((' + ' or '.join(parts) + '),"source_metric","$1","__name__","(.*)")'
        groups = "job,instance,cluster,namespace,pod,node," + ("id" if role == "resources" else "container,interface") + ",source_metric"
        output[role] = "max by (" + groups + ") (" + query + ")"
        output[role + "_clock"] = "min by (" + groups + ") (" + " or ".join(clocks[role]) + ")"
    return output


def analyze_live_window(*, start: int, end: int, read_identity, query, root: Path | None = None,
                        clock=time.monotonic, clustering_mode="fixed", n_clusters=2):
    """Plan bounded reads, verify identities twice, then use the saved-capture engine.

    Injected transports must honor timeout_seconds and maximum_bytes. Real I/O requires
    the separate live switch and an owner-pinned source approved for interactive analysis.
    """
    if (type(start) is not int or type(end) is not int or start % 60 or end % 60
            or start < 360 or not 0 < end - start <= 86400):
        raise ValueError("A UTC minute window of at most 24 hours is required")
    root = Path(root or pilot.PROJECT_ROOT).resolve()
    try:
        approval_path = root / pilot.APPROVAL_PATH
        if not approval_path.resolve().is_relative_to(root) or approval_path.parent.is_symlink():
            raise ValueError("Approval escaped the owned project")
        approval = pilot._read_pinned(approval_path, pilot.APPROVAL_SHA256)
    except FileNotFoundError as exc:
        raise pilot.FrozenAdmissionError("No eligible detector: approval missing.") from exc
    except (OSError, ValueError) as exc:
        raise pilot.FrozenAdmissionError("No eligible detector: approval or bundle was altered.") from exc
    # Validate the local artifact before requesting any identity or numeric telemetry.
    pilot.admit_frozen_pilot(approval["bindings"], source_provenance=approval["source_provenance"], root=root)
    began = clock()
    identity = copy.deepcopy(read_identity(timeout_seconds=5))
    if clock() - began > 5:
        raise TimeoutError("Identity read exceeded its five-second budget")
    pilot.admit_frozen_pilot(identity["bindings"], source_provenance=identity["source_provenance"], root=root)
    catalogue = query_catalogue(identity["bindings"])
    items = []
    projected_identities = {}
    total_bytes = 0
    for first in range(start - 360, end + 1, 360 * 60):
        last = min(first + 359 * 60, end)
        for role, expression in catalogue.items():
            if clock() - began > 60:
                raise TimeoutError("Numeric collection exceeded its 60-second budget")
            request = {"role": role, "query": expression, "start": first, "end": last,
                       "step": 60, "timeout_seconds": 5, "maximum_bytes": 2 * 2**20}
            before = clock()
            response = copy.deepcopy(query(request))
            if clock() - before > 5 or clock() - began > 60:
                raise TimeoutError("Numeric query exceeded its time budget; no retry was attempted")
            encoded = json.dumps(response, allow_nan=False).encode()
            total_bytes += len(encoded)
            if len(encoded) > 2 * 2**20 or total_bytes > capture.MAX_BYTES:
                raise ValueError("Numeric response exceeds its byte budget")
            for row in response.get("data", {}).get("result", []):
                labels = row["metric"]
                original = json.dumps({k: v for k, v in labels.items() if k != "__name__"}, sort_keys=True)
                row["metric"] = {k: v for k, v in labels.items() if k not in {"instance", "job", "__name__"}}
                key = (role, json.dumps(row["metric"], sort_keys=True))
                if key in projected_identities and projected_identities[key] != original:
                    raise ValueError("Source label projection would combine different series")
                projected_identities[key] = original
                if any(not first <= point[0] <= last for point in row["values"]):
                    raise ValueError("Numeric response exceeds its requested window")
            items.append({"role": role, "response": response})
    before = clock()
    after = read_identity(timeout_seconds=5)
    if clock() - before > 5 or clock() - began > 60:
        raise TimeoutError("Identity verification exceeded the collection budget")
    if after != identity:
        raise pilot.FrozenAdmissionError("No eligible detector: telemetry identity differs after collection. Analysis stopped.")
    value = {"schema": capture.SCHEMA, "bindings": identity["bindings"],
             "source_provenance": identity["source_provenance"], "support_start": start - 360,
             "analysis_start": start, "analysis_end": end, "items": items}
    if len(json.dumps(value, allow_nan=False).encode()) > capture.MAX_BYTES:
        raise ValueError("Capture exceeds the 16 MiB limit")
    return capture.analyze_capture_data(value, root=root, clustering_mode=clustering_mode, n_clusters=n_clusters)
