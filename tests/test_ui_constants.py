"""The web app reads these lists from a generated file; it must match the server's definitions."""
from chaosgen.schemas import ui_constants


def test_the_generated_web_file_matches_the_server():
    assert ui_constants.OUTPUT.read_text(encoding="utf-8") == ui_constants.render(), (
        "web/src/generated/ui-constants.json is stale: run python -m chaosgen.schemas.ui_constants")
