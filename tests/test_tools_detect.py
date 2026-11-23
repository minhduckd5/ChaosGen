"""Tool detection is read-only and reports, never raises. No cluster is contacted."""

from chaosgen.api.routes.tools import detect_tools


def test_detects_mesh_kinds_and_the_faults_they_enable():
    crds = ["podchaos.chaos-mesh.org", "networkchaos.chaos-mesh.org", "stresschaos.chaos-mesh.org",
            "iochaos.chaos-mesh.org", "schedules.chaos-mesh.org", "deployments.apps"]
    found = detect_tools(lambda: crds, lambda: True)
    mesh = found["chaos_mesh"]
    assert found["reachable"] and mesh["installed"] and mesh["controller_healthy"] is True
    assert [k["kind"] for k in mesh["kinds"]] == ["iochaos", "networkchaos", "podchaos", "stresschaos"]
    assert mesh["faults"] == ["bandwidth_limit", "container_kill", "network_latency", "network_partition",
                              "packet_corrupt", "packet_duplicate", "packet_loss", "pod_failure", "process_kill",
                              "resource_exhaustion"]
    assert found["litmus"] == {"installed": False, "crds": []}


def test_plural_crd_names_and_litmus():
    found = detect_tools(lambda: ["networkchaoses.chaos-mesh.org", "chaosengines.litmuschaos.io"], None)
    assert found["chaos_mesh"]["faults"] == ["bandwidth_limit", "network_latency", "network_partition",
                                             "packet_corrupt", "packet_duplicate", "packet_loss"]
    assert found["chaos_mesh"]["controller_healthy"] is None and found["litmus"]["installed"]


def test_unreachable_or_failing_cluster_is_reported():
    assert detect_tools(None, None)["reachable"] is False

    def broken():
        raise TimeoutError("timed out")
    result = detect_tools(broken, None)
    assert result["reachable"] is False and "timed out" in result["error"]
