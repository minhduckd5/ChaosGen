"""Lists the web app needs from the server's own definitions, written to web/src/generated/ui-constants.json so the
two cannot drift: tests/test_ui_constants.py fails when the file is stale. Regenerate with
``python -m chaosgen.schemas.ui_constants``."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUTPUT = Path(__file__).resolve().parents[2] / "web" / "src" / "generated" / "ui-constants.json"


def ui_constants() -> dict[str, Any]:
    from chaosgen.evaluation.host_fault_plan import DOSES, FAULTS
    from chaosgen.schemas.discovery import ArchitectureType

    return {
        "architectures": [a.value for a in ArchitectureType],
        "host_faults": list(FAULTS),
        "host_doses": {fault: {"unit": dose[0], "low": dose[1], "high": dose[2]}
                       for fault, dose in DOSES.items() if dose is not None},
    }


def render() -> str:
    return json.dumps(ui_constants(), indent=2) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUTPUT}")
