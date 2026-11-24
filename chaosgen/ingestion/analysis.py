"""Shared telemetry → anomaly analysis pipeline."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Callable

from chaosgen.ml.anomaly_detector import AnomalyDetector
from chaosgen.ml.canonical_features import apply_canonical_features
from chaosgen.ml.cluster_labels import ClusterLabelStore
from chaosgen.ml.feature_engineering import FeatureEngineer
from chaosgen.schemas.scenarios import AnomalyCluster, AnomalySummary
from chaosgen.schemas.telemetry import TelemetryDataset

if TYPE_CHECKING:
    from chaosgen.config.settings import ChaosGenSettings

logger = logging.getLogger(__name__)


def analyze_dataset(
    dataset: TelemetryDataset,
    model_path: str | None = None,
    settings: ChaosGenSettings | None = None,
    notice_cb: Callable[[str], None] | None = None,
) -> tuple[list[AnomalyCluster], list[AnomalySummary], int]:
    """
    Score telemetry with an explicitly selected or configured model; never fit.

    ``notice_cb`` remains accepted for caller compatibility. Model failures are
    errors, not notices granting permission to fit the evaluation window.

    Returns (clusters, summaries, feature_row_count).
    """
    resolved_model = model_path or (settings.anomaly.default_model_path if settings else None)
    if not resolved_model:
        raise ValueError("Select a trained model; this inference helper never fits.")
    if not os.path.isfile(resolved_model):
        raise FileNotFoundError(f"Requested model path does not exist: {resolved_model}")
    feature_settings = settings.features if settings is not None else None
    fe = FeatureEngineer(settings=feature_settings)
    features = fe.transform(dataset)
    if feature_settings is not None:
        features = apply_canonical_features(features, feature_settings)
    if features.empty:
        return [], [], 0

    anomaly_settings = settings.anomaly if settings is not None else None
    detector = AnomalyDetector(settings=anomaly_settings)
    detector.load_model(resolved_model, expected_layout=fe.layout)
    label_store = ClusterLabelStore.sidecar_for_model(resolved_model)
    if label_store.path.exists():
        label_store.load()

    clusters, summaries = detector.detect_and_summarize(features)
    if label_store.path.exists():
        summaries = label_store.annotate_summaries(summaries)
    return clusters, summaries, len(features)
