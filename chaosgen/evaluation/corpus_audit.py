"""Bounded semantic audit helpers for public telemetry corpora."""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import islice
from pathlib import Path

from chaosgen.ingestion.trainable_filter import (
    DEFAULT_TRAINABLE_EXTENSIONS,
    SKIP_DIRS,
    classify_json_payload,
    matches_extension,
)

AUDIT_KINDS = ("telemetry", "logs", "labels", "topology", "trace", "metadata", "unknown")
_ARCHIVE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2")
_TIME_COLUMNS = {"timestamp", "time", "ts", "datetime", "date", "timeunixnano"}
_LABEL_HINTS = ("label", "ground_truth", "groundtruth", "fault", "inject", "故障")
_TOPOLOGY_HINTS = ("graph", "topology", "callgraph", "call_graph", "adjacency")
_TRACE_HINTS = ("trace", "span", "jaeger", "调用链")
_LOG_HINTS = ("log", "message", "severity", "日志")
_METRIC_HINTS = ("metric", "prometheus", "kpi", "指标")
_METADATA_NAMES = {
    "passwd.txt", "password.txt", "sha256sum.txt", "checksum.txt", "tool_cache.json",
    "health_pre.json", "health_post.json", "timeline.json", "alerts.json", "eventid.json",
    "meta.json",
}
_PLATFORM_HINTS = (
    "kube", "apiserver", "aggregator_", "workqueue_", "etcd_", "node_", "container_",
    "cadvisor", "prometheus_", "scrape_", "process_", "go_",
)


@dataclass(frozen=True)
class AuditFileClassification:
    kind: str
    reason: str
    signal_family: str = "other"
    scope_hint: str = "unknown"
    requires_adapter: bool = False
    sensitive: bool = False

    def __post_init__(self):
        if self.kind not in AUDIT_KINDS:
            raise ValueError(f"Unsupported audit kind: {self.kind}")

    def as_dict(self) -> dict:
        return asdict(self)


def _lower_path(path: Path) -> str:
    return "/".join(part.lower() for part in path.parts)


def _has_any(value: str, hints: tuple[str, ...]) -> bool:
    return any(hint in value for hint in hints)


def _signal_family(value: str) -> str:
    if _has_any(value, ("latency", "duration", "response_time", "rtt", "histogram")):
        return "latency"
    if _has_any(value, ("error", "fail", "exception", "reject", "5xx")):
        return "errors"
    if _has_any(value, ("request", "traffic", "throughput", "qps", "rate", "count", "total")):
        return "traffic"
    if _has_any(value, ("cpu", "memory", "disk", "network", "bytes", "saturation", "throttl")):
        return "resource_saturation"
    if _has_any(value, ("availability", "ready", "restart", "replica", "health", "up.json")):
        return "availability"
    return "other"


def _scope_hint(value: str) -> str:
    if _has_any(value, _PLATFORM_HINTS):
        return "platform"
    if _has_any(value, ("service", "http", "grpc", "beyla", "application", "business")):
        return "application"
    return "unknown"


def _read_prefix(path: Path, limit: int = 65536) -> str:
    try:
        if path.name.lower().endswith(".gz") and not path.name.lower().endswith(".tar.gz"):
            with gzip.open(path, "rt", encoding="utf-8-sig", errors="replace") as stream:
                return stream.read(limit)
        return path.read_bytes()[:limit].decode("utf-8-sig", errors="replace")
    except (OSError, EOFError):
        return ""


def _csv_rows(prefix: str) -> list[list[str]]:
    try:
        return list(islice(csv.reader(io.StringIO(prefix)), 3))
    except csv.Error:
        return []


def _looks_numeric(value: str) -> bool:
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def _looks_timestamp(value: str) -> bool:
    text = value.strip()
    if " m=+" in text:
        return False
    try:
        numeric = float(text)
        return 946684800 <= numeric <= 9999999999999999999
    except ValueError:
        try:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
            return True
        except ValueError:
            return False


def classify_audit_file(path: Path) -> AuditFileClassification:
    """Classify file semantics using bounded path and schema evidence."""
    lower = _lower_path(path)
    name = path.name.lower()
    family = _signal_family(lower)
    scope = _scope_hint(lower)

    if name in {"passwd.txt", "password.txt"}:
        return AuditFileClassification("metadata", "credential metadata", sensitive=True)
    if name in _METADATA_NAMES or "checksum" in name or "sha256" in name:
        return AuditFileClassification("metadata", "dataset/control metadata", family, scope)
    if _has_any(name, _TOPOLOGY_HINTS):
        return AuditFileClassification("topology", "topology filename", family, scope)
    archive_name = next((suffix for suffix in _ARCHIVE_SUFFIXES if name.endswith(suffix)), None)
    if archive_name:
        if _has_any(lower, _METRIC_HINTS):
            return AuditFileClassification("telemetry", "metric archive path", family, scope,
                                           requires_adapter=True)
        return AuditFileClassification("unknown", "archive requires bounded member audit",
                                       family, scope, requires_adapter=True)

    prefix = _read_prefix(path)
    try:
        file_size = path.stat().st_size
    except OSError:
        return AuditFileClassification("unknown", "file metadata unreadable", family, scope,
                                       requires_adapter=True)
    if name.endswith(".json") and file_size <= 1024 * 1024:
        try:
            # MODIFIED: Parse the complete bounded JSON document; a 64 KiB prefix is not valid
            # evidence for documents that are larger but still inside the audit byte budget.
            document = path.read_text(encoding="utf-8-sig", errors="replace")
            json_kind = classify_json_payload(json.loads(document))
        except (json.JSONDecodeError, OSError, ValueError):
            json_kind = "noise"
        if json_kind in {"prometheus", "timeseries_dict"}:
            return AuditFileClassification("telemetry", f"{json_kind} schema", family, scope)
        if json_kind == "loki":
            return AuditFileClassification("logs", "loki schema", "logs", scope)

    if name.endswith((".csv", ".csv.gz")):
        rows = _csv_rows(prefix)
        header = [cell.strip().lower() for cell in rows[0]] if rows else []
        joined_header = " ".join(header)
        if _has_any(joined_header, _LABEL_HINTS):
            return AuditFileClassification("labels", "label/fault columns", family, scope)
        if "log" in header or "message" in header or "severity" in header:
            return AuditFileClassification("logs", "structured log columns", "logs", scope,
                                           requires_adapter=True)
        if "traceid" in header or "spanid" in header:
            return AuditFileClassification("trace", "trace/span columns", family, scope,
                                           requires_adapter=True)
        time_indexes = [index for index, column in enumerate(header) if column in _TIME_COLUMNS]
        has_time = bool(time_indexes)
        usable_time = bool(
            has_time and len(rows) > 1 and len(rows[1]) > time_indexes[0]
            and _looks_timestamp(rows[1][time_indexes[0]])
        )
        if name == "metrics.csv" or _has_any(lower, _METRIC_HINTS):
            return AuditFileClassification("telemetry", "metric path/schema", family, scope,
                                           requires_adapter=not usable_time)
        if name == "graph.csv" or (header and header[0] in {"", "microservice"}
                                    and len(set(header[1:])) < len(header[1:])):
            return AuditFileClassification("topology", "adjacency matrix schema", family, scope)
        if rows and re.fullmatch(r"\d{10,16}", path.stem):
            numeric_tail = bool(rows[0]) and _looks_numeric(rows[0][-1])
            if numeric_tail:
                return AuditFileClassification(
                    "telemetry", "timestamp-named multidimensional KPI snapshot",
                    family, scope, requires_adapter=True,
                )
        if usable_time and len(rows) > 1 and any(_looks_numeric(value) for value in rows[1]):
            return AuditFileClassification("telemetry", "timestamped numeric CSV", family, scope)

    # MODIFIED: Dataset/fault directory names are context, not file semantics. Restrict
    # path-hint fallbacks to the leaf name after schema inspection.
    if _has_any(name, _LABEL_HINTS):
        return AuditFileClassification("labels", "label/fault filename", family, scope)
    if _has_any(name, _TRACE_HINTS):
        return AuditFileClassification("trace", "trace/span filename", family, scope)
    if _has_any(lower, _LOG_HINTS) or name.endswith((".log", ".txt")):
        return AuditFileClassification("logs", "log path/text", "logs", scope,
                                       requires_adapter=name.endswith(".csv"))
    if _has_any(lower, _METRIC_HINTS):
        return AuditFileClassification("telemetry", "metric path", family, scope,
                                       requires_adapter=True)
    return AuditFileClassification("unknown", "no telemetry semantic proof", family, scope,
                                   requires_adapter=True)


def _is_candidate(path: Path) -> bool:
    lower = path.name.lower()
    return matches_extension(path, set(DEFAULT_TRAINABLE_EXTENSIONS)) or any(
        lower.endswith(suffix) for suffix in _ARCHIVE_SUFFIXES
    )


def stratified_audit_files(root: Path, *, limit: int = 12, max_depth: int = 8,
                           max_entries: int = 4000, max_candidates: int = 1024,
                           per_directory_limit: int = 256) -> tuple[list[tuple[Path, AuditFileClassification]], dict]:
    """Bounded breadth-first scan with semantic/modality stratification."""
    if limit < 1 or max_depth < 0 or max_entries < 1 or max_candidates < limit:
        raise ValueError("Invalid audit scan budget")
    if root.is_file():
        classification = classify_audit_file(root)
        return [(root, classification)], {
            "entries_visited": 1, "candidate_count": 1, "scan_truncated": False,
            "semantic_counts": {classification.kind: 1}, "selected_count": 1,
            "selection": "single input file",
        }

    pending = deque([(root, 0)])
    candidates: list[tuple[Path, AuditFileClassification]] = []
    entries_visited = 0
    truncated = False
    while pending and entries_visited < max_entries and len(candidates) < max_candidates:
        directory, depth = pending.popleft()
        try:
            entries = list(islice(directory.iterdir(), per_directory_limit + 1))
        except (OSError, PermissionError):
            continue
        if len(entries) > per_directory_limit:
            truncated = True
            entries = entries[:per_directory_limit]
        for path in sorted(entries, key=lambda item: item.as_posix().lower()):
            entries_visited += 1
            if entries_visited > max_entries:
                truncated = True
                break
            if path.is_symlink():
                continue
            if path.is_dir():
                if depth < max_depth and path.name.lower() not in SKIP_DIRS:
                    pending.append((path, depth + 1))
            elif path.is_file() and _is_candidate(path):
                candidates.append((path, classify_audit_file(path)))
                if len(candidates) >= max_candidates:
                    truncated = True
                    break

    if pending:
        truncated = True
    groups: dict[tuple[str, str, str], list[tuple[Path, AuditFileClassification]]] = defaultdict(list)
    for record in candidates:
        classification = record[1]
        groups[(classification.kind, classification.signal_family, classification.scope_hint)].append(record)
    for records in groups.values():
        records.sort(key=lambda item: (item[1].requires_adapter, item[0].as_posix().lower()))

    selected: list[tuple[Path, AuditFileClassification]] = []
    selected_paths: set[Path] = set()
    # First preserve modality coverage, then add distinct signal/scope strata.
    for kind in AUDIT_KINDS:
        records = [record for key, values in groups.items() if key[0] == kind for record in values]
        if records:
            record = min(records, key=lambda item: (item[1].requires_adapter,
                                                     item[0].as_posix().lower()))
            selected.append(record)
            selected_paths.add(record[0])
            if len(selected) == limit:
                break
    if len(selected) < limit:
        kind_rank = {kind: index for index, kind in enumerate(AUDIT_KINDS)}
        for key in sorted(groups, key=lambda item: (kind_rank[item[0]], item[1], item[2])):
            for record in groups[key]:
                if record[0] in selected_paths:
                    continue
                selected.append(record)
                selected_paths.add(record[0])
                break
            if len(selected) == limit:
                break

    counts = Counter(classification.kind for _, classification in candidates)
    return selected, {
        "entries_visited": entries_visited,
        "candidate_count": len(candidates),
        "scan_truncated": truncated,
        "semantic_counts": dict(sorted(counts.items())),
        "selected_count": len(selected),
        "selection": "breadth-first semantic kind/signal-family/scope strata",
    }
