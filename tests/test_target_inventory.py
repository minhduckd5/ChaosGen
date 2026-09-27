"""Inventory evidence resolves owners and isolates clusters with identical labels."""

import pytest

from chaosgen.advisor.target_inventory import resolve_inventory_target


def objects():
    return [
        {"kind": "Deployment", "metadata": {"namespace": "shop", "name": "cart", "uid": "deploy", "resourceVersion": "1"}, "spec": {"selector": {"matchLabels": {"app": "cart"}}}},
        {"kind": "ReplicaSet", "metadata": {"namespace": "shop", "name": "cart-rs", "uid": "rs", "ownerReferences": [{"uid": "deploy", "controller": True}]}},
        {"kind": "Pod", "metadata": {"namespace": "shop", "name": "cart-pod", "uid": "pod", "labels": {"app": "cart"}, "ownerReferences": [{"uid": "rs", "controller": True}]}, "status": {"conditions": [{"type": "Ready", "status": "True"}]}},
    ]


def resolve(items, fingerprint="cluster-a", name="cart"):
    return resolve_inventory_target(items, name=name, namespace="shop", connect_id="lab", fingerprint=fingerprint)


def test_identical_names_in_two_clusters_have_distinct_identity():
    a, b = resolve(objects()), resolve(objects(), "cluster-b")
    assert a.identity_hash != b.identity_hash
    assert a.owner_uids == ("deploy", "rs")
    assert a.pod_uids == ("pod",)


def test_resource_version_drift_changes_revision():
    items = objects()
    before = resolve(items)
    items[0]["metadata"]["resourceVersion"] = "2"
    assert before.identity_hash != resolve(items).identity_hash


@pytest.mark.parametrize("name", ["_system", "absent"])
def test_unresolved_target_cannot_be_synthesized(name):
    with pytest.raises(ValueError):
        resolve(objects(), name=name)


def test_broken_owner_chain_and_unready_pod_are_rejected():
    items = objects()
    with pytest.raises(ValueError, match="Owner chain"):
        resolve([items[0], items[2]])
    items[2]["status"]["conditions"][0]["status"] = "False"
    with pytest.raises(ValueError, match="not ready"):
        resolve(items)
