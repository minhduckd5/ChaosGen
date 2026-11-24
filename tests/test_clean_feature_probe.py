"""Prevent pod-network counters from being discarded by container filters."""

from scripts.probe_clean_feature_sources import resource_selector


# MODIFIED: Network identity belongs to pod sandbox, CPU belongs to named containers.
def test_network_selector_retains_pod_sandbox_identity():
    value = resource_selector("container_network_receive_bytes_total")
    assert 'pod!=""' in value
    assert 'container' not in value.split("{", 1)[1]


def test_cpu_selector_excludes_infra_container_duplicates():
    value = resource_selector("container_cpu_usage_seconds_total")
    assert 'container!="POD"' in value
    assert 'namespace="default"' in value
