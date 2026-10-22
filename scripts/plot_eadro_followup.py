"""Render the fixed diagnostic points without selecting an operating threshold."""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path


def render(result):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    service_extra = result.get("schema") == "eadro-per-service-comparison/1"
    if ((not service_extra and result.get("schema") != "eadro-local-followup/1")
            or len(result.get("results", [])) != (12 if service_extra else 8)):
        raise ValueError("Expected the predeclared eight or twelve comparison points")
    plt.rcParams.update({"svg.hashsalt": "eadro-followup-20261022", "font.size": 10})
    panels = [("any_service_recall_300", "Any of 27 services", False),
              ("injected_service_recall_300", "Exact injected service", False)]
    if service_extra:
        panels.append(("injected_service_recall_300", "Persistent healthy alert load", True))
    figure, axes = plt.subplots(1, len(panels), figsize=(5.5 * len(panels), 4.8), sharey=True, layout="constrained")
    for axis, (key, title, occupancy) in zip(axes, panels, strict=True):
        styles = [("isolation_forest", "Isolation Forest", "#1565c0", "o"),
                  ("median_iqr", "Pooled median/IQR", "#bf4b00", "s")]
        if service_extra:
            styles.append(("per_service_median_iqr", "Per-service median/IQR", "#238443", "^"))
        for kind, label, color, marker in styles:
            points = sorted((p for p in result["results"] if p["detector"] == kind),
                            key=lambda p: p["calibration_target"])
            xs = [100 * p["healthy"]["row_exceedance_rate"] if occupancy else
                  p["healthy"]["incidents_per_wall_clock_hour"] for p in points]
            ys = [100 * p[key]["value"] for p in points]
            axis.plot(xs, ys, marker=marker, color=color, label=label, linewidth=1.3)
            for x, y, p in zip(xs, ys, points, strict=True):
                below = kind == "median_iqr" or (kind == "per_service_median_iqr" and y >= 10)
                axis.annotate(f"{100*p['calibration_target']:g}%", (x, y), xytext=(5, -13 if below else 5),
                              textcoords="offset points", fontsize=8, color=color)
        axis.set(title=title, xlabel=("Healthy service-minutes exceeding cutoff (%)" if occupancy
                                    else "Grouped healthy incidents / wall-clock hour"), ylim=(-3, 106))
        axis.margins(x=0.13)
        axis.grid(alpha=0.25)
        axis.legend(loc="lower right")
    axes[0].set_ylabel("Five-minute anomaly indications (%)")
    figure.suptitle("Eadro TrainTicket: detection versus false incidents\nDiagnostic follow-up on reused recordings", fontsize=13)
    figure.supxlabel("Labels = calibration row-exceedance budgets; lines follow increasing budgets. One healthy test recording.", fontsize=9)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="svg", metadata={"Date": None})
    plt.close(figure)
    return b"\n".join(line.rstrip() for line in buffer.getvalue().splitlines()) + b"\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.input.stat().st_size > 16 * 2**20 or args.output.suffix.lower() != ".svg":
        parser.error("Bounded follow-up JSON input and SVG output required")
    result = json.loads(args.input.read_text(encoding="utf-8"))
    payload = render(result)
    with args.output.open("xb") as stream:
        stream.write(payload)
    print(args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
