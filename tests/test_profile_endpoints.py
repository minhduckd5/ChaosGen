"""Per-profile Prometheus/Loki URLs, the global fallback, and SSH jump hosts."""
import pytest
from pydantic import ValidationError

from chaosgen.config.settings import (
    ChaosGenSettings,
    HostConnectProfile,
    SshBastionSettings,
)
from chaosgen.config.telemetry_endpoints import resolve_loki_url, resolve_prometheus_url
from chaosgen.modules.ssh_bastion import SshBastionTunnel


def _settings(**connect):
    return ChaosGenSettings.model_validate({
        "hints": {"environment": connect.pop("environment", "kubernetes"),
                  "observability": [{"tool": "prometheus", "url": "http://global:9090"},
                                    {"tool": "loki", "url": "http://global:3100"}]},
        "connect": connect,
    })


def test_execution_profile_url_wins_over_the_global_one():
    settings = _settings(kubernetes_profiles=[
        {"profile_id": "kube1", "name": "boutique", "prometheus_url": "http://boutique:9090/"},
        {"profile_id": "kube2", "name": "hotel", "prometheus_url": "http://hotel:9090"}],
        active_kubernetes_profile_id="kube2")
    assert resolve_prometheus_url(settings) == "http://hotel:9090"
    assert resolve_loki_url(settings) == "http://global:3100"  # profile left Loki empty


def test_bare_metal_environment_reads_the_host_profile():
    settings = _settings(environment="bare_metal",
                         kubernetes_profiles=[{"profile_id": "kube1", "name": "k", "prometheus_url": "http://k8s:9090"}],
                         host_profiles=[{"profile_id": "host1", "name": "plan12", "prometheus_url": "http://127.0.0.1:19090"}])
    assert resolve_prometheus_url(settings) == "http://127.0.0.1:19090"


def test_profile_without_url_falls_back_to_global():
    settings = _settings(kubernetes_profiles=[{"profile_id": "kube1", "name": "boutique"}])
    assert resolve_prometheus_url(settings) == "http://global:9090"


def test_legacy_analysis_url_moves_to_the_profile():
    host = HostConnectProfile.model_validate({"name": "plan12", "telemetry": {"prometheus_url": "http://127.0.0.1:19090"}})
    assert host.prometheus_url == "http://127.0.0.1:19090"


def test_jump_hosts_are_validated_and_passed_to_openssh():
    bastion = SshBastionSettings(jump_hosts=["student@gateway.school.edu:2222", " admin@10.8.102.53 ", ""])
    assert bastion.jump_hosts == ["student@gateway.school.edu:2222", "admin@10.8.102.53"]
    cmd = SshBastionTunnel(host="10.8.102.53", user="admin", jump_hosts=bastion.jump_hosts).build_cmd(16443)
    assert cmd[cmd.index("-J") + 1] == "student@gateway.school.edu:2222,admin@10.8.102.53"
    assert "-J" not in SshBastionTunnel(host="h").build_cmd(16443)


@pytest.mark.parametrize("hops", [["a; rm -rf /"], ["-oProxyCommand=x"], ["a", "b", "c", "d"]])
def test_unsafe_or_too_many_jump_hosts_are_refused(hops):
    with pytest.raises(ValidationError):
        SshBastionSettings(jump_hosts=hops)
    with pytest.raises(ValidationError):
        HostConnectProfile(name="x", jump_hosts=hops)
