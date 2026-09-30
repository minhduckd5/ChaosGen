"""Run the baseline sensor without a Windows console window."""

from __future__ import annotations

import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path


# --- START MODIFICATION ---
# The scheduled task stays read-only; failures remain visible in a local log.
ROOT = Path(__file__).resolve().parents[1]
ERROR_LOG = ROOT / "scratch/entity-v2-baseline-attestation/task-errors.log"
sys.path.insert(0, str(ROOT))


def main() -> int:
    try:
        from scripts.baseline_attest import DEFAULT_JOURNAL, capture_once

        capture_once(DEFAULT_JOURNAL)
    except Exception:
        try:
            ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
            with ERROR_LOG.open("a", encoding="utf-8") as stream:
                stream.write(f"\n{datetime.now(timezone.utc).isoformat()} capture failed\n")
                traceback.print_exc(file=stream)
        except OSError:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# --- END MODIFICATION ---
