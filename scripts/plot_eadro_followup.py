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

    if result.get("schema") != "eadro-local-followup/1" or len(result.get("results", [])) != 8:
        raise ValueError("Expected the eight predeclared follow-up points")
    plt.rcParams.update({"svg.hashsalt": "eadro-followup-20261022", "font.size": 10})
    figure, axes = plt.subplots(1, 2, figsize=(11, 4.8), sharey=True, layout="constrained")
    for axis, key, title in zip(axes, ("any_service_recall_300", "injected_service_recall_300"),
                               ("Any of 27 services", "Exact injected service"), strict=True):
        for kind, label, color, marker in (("isolation_forest", "Isolation Forest", "#1565c0", "o"),
                                           ("median_iqr", "Median/IQR", "#bf4b00", "s")):
            points = sorted((p for p in result["results"] if p["detector"] == kind),
                            key=lambda p: p["calibration_target"])
            xs = [p["healthy"]["incidents_per_wall_clock_hour"] for p in points]
            ys = [100 * p[key]["value"] for p in points]
            axis.plot(xs, ys, marker=marker, color=color, label=label, linewidth=1.3)
            for x, y, p in zip(xs, ys, points, strict=True):
                axis.annotate(f"{100*p['calibration_target']:g}%", (x, y), xytext=(5, 5 if kind == "isolation_forest" else -13),
                              textcoords="offset points", fontsize=8, color=color)
        axis.set(title=title, xlabel="Grouped healthy incidents / wall-clock hour", ylim=(-3, 103))
        axis.grid(alpha=0.25)
        axis.legend(loc="lower right")
    axes[0].set_ylabel("Five-minute anomaly indications (%)")
    figure.suptitle("Eadro TrainTicket: detection versus false incidents\nDiagnostic follow-up on reused recordings", fontsize=13)
    figure.supxlabel("Labels = calibration row-exceedance budgets; lines follow increasing budgets. One healthy test recording.", fontsize=9)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="svg", metadata={"Date": None})
    plt.close(figure)
    return buffer.getvalue()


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
