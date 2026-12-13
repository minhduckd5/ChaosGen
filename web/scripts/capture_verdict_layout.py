"""Synthetic Verdict page screenshots in every theme: every /v1 call is mocked, no backend, no real run data.

Usage: start Vite on a spare port (from web/: npx vite --port 5199 --strictPort), then
  python scripts/capture_verdict_layout.py http://127.0.0.1:5199 <output dir>
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

START = 1796396100  # synthetic epoch, not a real run
REPORT = {
    "claim": "service has at least 1 ready replica(s) within 60s", "verdict": "pass",
    "rationale": "service has at least 1 ready replica(s) within 60s - PASS. All 1 expectation check(s) held.",
    "experiment_name": "synthetic-slow-db-under-cpu", "evaluated_at": "2026-01-01T10:14:35+00:00",
    "checks": [{"id": "service_ready", "check_type": "prometheus_threshold", "passed": True, "required": True,
                "observed": 1, "op": ">=", "threshold": 1,
                "message": "no breach sampled from injection to 66s after it "
                           "(query=max(kube_deployment_status_replicas_ready{namespace=\"synthetic\"}))"}],
    "presentation": {"status_label": "PASS", "headline": "Every check passed, but users were affected before the impact ended",
                     "improvement_notes": ["Users were affected although every check passed. Find what they hit in the "
                                           "run-window evidence and fix it, then add a check for it."]},
    "metadata": {
        "run_id": "00000000-0000-4000-8000-000000000001", "run_outcome": "PASS", "hypothesis_outcome": "PASS",
        "recovery_status": "pass", "cleanup_status": "pass", "resilience": "recovered",
        "resilience_reason": "Users were affected (2 impact minute(s)) and it ended before the run window closed at "
                             "10:20 UTC: web latency p95 10:13-10:15 UTC (2 min), peak 1.06 s, 110x the normal 10 ms.",
        "effect": {"status": "observed", "detail": "the scrape of service rose from 4 to 605 ms"},
        "run_window": {
            "status": "observed", "window": {"observation_start": START, "observation_minutes": 9, "baseline_end": START},
            "baseline": {"status": "clean"},
            "impact_windows": [{"service": "web", "signal": "latency_p95", "first_minute_end": START + 180,
                                "last_minute_end": START + 300, "peak": 1.0551, "baseline_p95": 0.0096,
                                "material_limit": 0.0296}],
            "faults": [{"name": "synthetic-cpu50", "target": None, "start": START + 60, "end": START + 120, "closed": True},
                       {"name": "synthetic-lat200", "target": None, "start": START + 140, "end": START + 230, "closed": True}]}},
}


def main(origin: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)

    def handle(route):
        url = route.request.url
        path = url[len(origin):].split("?")[0] if url.startswith(origin) else None
        if path is None:
            return route.abort()
        if not path.startswith("/v1/") and path != "/health":
            return route.continue_()
        if path == "/v1/events/stream":
            return route.fulfill(content_type="text/event-stream", body=": synthetic\n\n")
        if path == "/v1/verdict/last":
            return route.fulfill(json=REPORT)
        if path == "/v1/history":
            return route.fulfill(json={"runs": []})
        return route.fulfill(status=404, json={"detail": "not mocked"})

    with sync_playwright() as p:
        browser = p.chromium.launch()
        for theme in ("claude", "claude-dark", "industrial"):
            context = browser.new_context(viewport={"width": 1440, "height": 1100}, service_workers="block")
            context.add_init_script(f"localStorage.setItem('chaosgen.theme', '{theme}')")
            context.route("**/*", handle)
            page = context.new_page()
            page.goto(f"{origin}/evaluation")
            page.get_by_test_id("verdict-resilience").wait_for()
            page.screenshot(path=str(out / f"verdict-{theme}.png"), full_page=True)
            page.get_by_text("Details and evidence").click()
            page.screenshot(path=str(out / f"verdict-{theme}-details.png"), full_page=True)
            context.close()
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1].rstrip("/"), Path(sys.argv[2]))
