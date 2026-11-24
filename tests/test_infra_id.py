"""MS-D2/D3a: infra_id resolution + legacy bare alias matching."""

from __future__ import annotations

from chaosgen.config.infra_id import (
    bare_infra_id,
    infer_infra_id_from_cluster_context,
    matches_infra_filter,
    profile_infra_id,
    resolve_infra_id_from_settings,
)
from chaosgen.config.settings import (
    ChaosGenSettings,
    ConnectSettings,
    DockerConnectSettings,
    KubernetesConnectProfile,
    KubernetesConnectSettings,
    UserHints,
)
from chaosgen.storage.audit import TargetClusterContext


def test_resolve_singleton_migrates_to_profile_id():
    settings = ChaosGenSettings(
        connect=ConnectSettings(
            kubernetes=KubernetesConnectSettings(
                kubeconfig="C:/kube/config", context="lab"
            )
        ),
        hints=UserHints(environment="kubernetes"),
    )
    iid = resolve_infra_id_from_settings(settings)
    assert iid is not None
    assert iid.startswith("connect-kubernetes:")
    assert settings.connect.kubernetes_profiles
    assert settings.connect.kubernetes_profiles[0].is_legacy_singleton is True


def test_two_k8s_profiles_get_distinct_infra_ids():
    a = KubernetesConnectProfile(
        profile_id="aaa111bbb222",
        name="kube boutique",
        is_legacy_singleton=True,
        kubeconfig="C:/kube/boutique",
        context="boutique",
    )
    b = KubernetesConnectProfile(
        profile_id="ccc333ddd444",
        name="kube hotel",
        is_legacy_singleton=False,
        kubeconfig="C:/kube/hotel",
        context="hotel",
    )
    settings = ChaosGenSettings(
        connect=ConnectSettings(
            kubernetes_profiles=[a, b],
            active_kubernetes_profile_id=b.profile_id,
        )
    )
    assert resolve_infra_id_from_settings(settings) == profile_infra_id(
        "kubernetes", b.profile_id
    )
    ids = {profile_infra_id("kubernetes", p.profile_id) for p in settings.connect.kubernetes_profiles}
    assert len(ids) == 2


def test_legacy_bare_alias_filter_match():
    legacy_id = profile_infra_id("kubernetes", "legacy01")
    peer_id = profile_infra_id("kubernetes", "peer0002")
    bare = bare_infra_id("kubernetes")
    assert matches_infra_filter(
        bare, selected_id=legacy_id, is_legacy_singleton=True, bare_id=bare
    )
    assert not matches_infra_filter(
        bare, selected_id=peer_id, is_legacy_singleton=False, bare_id=bare
    )
    assert matches_infra_filter(bare, selected_id="all")
    assert matches_infra_filter(
        legacy_id, selected_id=legacy_id, is_legacy_singleton=True, bare_id=bare
    )


def test_resolve_docker_when_only_docker_configured():
    settings = ChaosGenSettings(
        connect=ConnectSettings(
            docker=DockerConnectSettings(host="unix:///var/run/docker.sock")
        )
    )
    iid = resolve_infra_id_from_settings(settings)
    assert iid is not None
    assert iid.startswith("connect-docker:")


def test_resolve_none_when_empty():
    assert resolve_infra_id_from_settings(ChaosGenSettings()) is None
    assert resolve_infra_id_from_settings(None) is None


def test_infer_from_explicit_and_legacy_context():
    assert (
        infer_infra_id_from_cluster_context(
            TargetClusterContext(infra_id="connect-broker", kube_context="x")
        )
        == "connect-broker"
    )
    assert (
        infer_infra_id_from_cluster_context(
            TargetClusterContext(kube_context="kind-lab")
        )
        == "connect-kubernetes"
    )
    assert (
        infer_infra_id_from_cluster_context(
            TargetClusterContext(docker_host="tcp://127.0.0.1:2375")
        )
        == "connect-docker"
    )
    assert infer_infra_id_from_cluster_context(TargetClusterContext()) is None


def test_infra_id_alone_does_not_make_context_resolvable_for_a5():
    assert not TargetClusterContext(infra_id="connect-kubernetes").is_resolvable()


def test_duplicate_profile_names_rejected():
    import pytest

    with pytest.raises(Exception):
        ConnectSettings(
            kubernetes_profiles=[
                KubernetesConnectProfile(
                    name="Boutique",
                    kubeconfig="a",
                    context="a",
                ),
                KubernetesConnectProfile(
                    name="boutique",
                    kubeconfig="b",
                    context="b",
                ),
            ]
        )
