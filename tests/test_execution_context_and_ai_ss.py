"""Execution context honesty + AI steady-state default."""

from pathlib import Path

from chaosgen.advisor.scenario_generator import ScenarioGenerator
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.schemas.faults import FaultType
from chaosgen.schemas.scenarios import FaultHypothesis


def test_ai_generated_experiment_has_no_http_health_steady_state():
    gen = ScenarioGenerator()
    hyp = FaultHypothesis(
        fault_type=FaultType.PROCESS_KILL,
        target_hint="checkoutservice",
        rationale="test",
        confidence=0.9,
        source_cluster_id=0,
    )
    exps = gen.generate([hyp])
    assert len(exps) == 1
    assert exps[0].steady_state_check is None


