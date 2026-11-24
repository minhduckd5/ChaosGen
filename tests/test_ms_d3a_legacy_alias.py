"""MS-D3a: migration filter — bare connect-kubernetes aliases to legacy profile only."""

from __future__ import annotations

from chaosgen.config.infra_id import bare_infra_id, matches_infra_filter, profile_infra_id
from chaosgen.config.settings import (
    ConnectSettings,
    KubernetesConnectProfile,
)


def test_n1_to_n2_bare_rows_visible_only_on_legacy_profile():
    legacy = KubernetesConnectProfile(
        profile_id="legacy01aaaa",
        name="kube boutique",
        is_legacy_singleton=True,
        kubeconfig="C:/kube/boutique",
        context="boutique",
    )
    peer = KubernetesConnectProfile(
        profile_id="peer02bbbbbb",
        name="kube hotel",
        is_legacy_singleton=False,
        kubeconfig="C:/kube/hotel",
        context="hotel",
    )
    ConnectSettings(kubernetes_profiles=[legacy, peer])  # validates unique names

    bare = bare_infra_id("kubernetes")
    legacy_id = profile_infra_id("kubernetes", legacy.profile_id)
    peer_id = profile_infra_id("kubernetes", peer.profile_id)

    # Simulated history: pre-D3a bare + post-D3a slug for legacy + peer-only run
    rows = [bare, legacy_id, peer_id]

    legacy_hits = [
        r
        for r in rows
        if matches_infra_filter(
            r, selected_id=legacy_id, is_legacy_singleton=True, bare_id=bare
        )
    ]
    peer_hits = [
        r
        for r in rows
        if matches_infra_filter(
            r, selected_id=peer_id, is_legacy_singleton=False, bare_id=bare
        )
    ]
    all_hits = [r for r in rows if matches_infra_filter(r, selected_id="all")]

    assert bare in legacy_hits and legacy_id in legacy_hits
    assert peer_id not in legacy_hits
    assert peer_hits == [peer_id]
    assert set(all_hits) == set(rows)
    # No silent empty for legacy when bare rows exist
    assert len(legacy_hits) >= 1
