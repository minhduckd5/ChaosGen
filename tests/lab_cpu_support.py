"""Offline fixture plumbing; no settings loader, provider factory or probes."""
import copy
from chaosgen.advisor.compiler import RunnableScenarioCompiler
from chaosgen.advisor.grounding import EvidenceAdvice
from chaosgen.advisor.llm_advisor import LLMAdvisor
from chaosgen.advisor.target_inventory import resolve_inventory_target
from chaosgen.config.settings import ChaosGenSettings, EvaluationSettings
from chaosgen.schemas.scenarios import AnomalySummary


def replay(summary_data, advice_data):
    summary = AnomalySummary.model_validate(copy.deepcopy(summary_data))

    class CapturedProvider:
        calls = 0

        def complete(self, **kwargs):
            assert self.calls == 0 and kwargs['response_model'] is EvidenceAdvice
            self.calls += 1
            return EvidenceAdvice.model_validate(advice_data)

    provider = CapturedProvider()
    advisor = LLMAdvisor(provider=provider)
    hypotheses = advisor.interpret_anomalies([summary])
    assert provider.calls == 1
    return summary, hypotheses, advisor.grounding_audits


class SnapshotCompiler(RunnableScenarioCompiler):
    def __init__(self, generator, inventory):
        self.inventory = inventory
        settings = ChaosGenSettings(evaluation=EvaluationSettings(target_criteria={
            'synthetic-review/shippingservice': {'http_health': 'http://shippingservice.invalid/health'}}))
        settings.inject.enabled = True
        settings.history.enabled = False
        settings.safety.target_roles = {'synthetic-review/shippingservice': 'application'}
        super().__init__(settings=settings, generator=generator)

    def _snapshot_for(self, hypothesis, available_targets):
        return resolve_inventory_target(self.inventory['items'], name=hypothesis.target_hint,
            namespace=self.inventory['namespace'], connect_id=self.inventory['connect_id'],
            fingerprint=self.inventory['cluster_fingerprint'])
