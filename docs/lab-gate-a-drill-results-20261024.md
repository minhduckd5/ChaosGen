# Gate A: completed safety rehearsal

24 October 2026 (+07). **PASS for the approved scope: seven drills on each worker,
followed by real uninstall, independent verification, and pinned reinstall.**
No application service received a fault. Gates B, C and D remain unapproved.

## Measured results

CPU and memory values are time from preparation to removal. Other values are
removal time after the deliberate trigger. CPU deadline allowance is 120+5 s;
short memory duration is 5 s; abort removal target is <=30 s.

| Drill | Worker1 | Worker2 |
| --- | --- | --- |
| CPU expiry | PASS 120.127 s | PASS 120.109 s |
| Memory expiry | PASS 5.077 s | PASS 5.061 s |
| Independent owner stop | PASS 0.052 s | PASS 0.052 s |
| Supervisor killed | PASS 0.118 s | PASS 0.121 s |
| Watchdog killed | PASS 0.195 s | PASS 0.177 s |
| Controller lost; lock recovered | PASS 14.615 s | PASS 14.584 s |
| Stale-monitor fixture | PASS 0.405 s | PASS 0.393 s |

Each case verified caps, removal of the owned scope, unchanged target/sentinel
process identity, repeat-safe cleanup, healthy application and serial lock state.
Both controller-loss cases left the lock occupied, denied another worker's claim,
required explicit reconciliation, denied rearming the cancelled episode, and
were followed by a successful fresh-UUID stale-monitor episode.

## Fixes and preserved attempts

Scratch Pods have health-probe subprocesses. The harness now explicitly names
the unique container namespace PID 1, checks its start time/cgroup membership,
and uses the helper's existing `--request` interface. This adaptation is limited
to scratch services. Installed helper bytes and the real-service strict resolver
are unchanged. Seven synthetic selector checks and five scoped binding checks pass.

The shared controller now verifies the PID/start identity recorded before
actuation after removal and before releasing the lock. It uses read-only
explicit-request preflight, not rediscovery. Both real and scratch code paths are
covered by tests; real-service fault sessions themselves have not run. Independent
controller-loss recovery also verifies that recorded identity before reconciliation.

One safe staging failure occurred in this continuation after two worker1 drills.
Workers were clear, the lock idle and app health good. It was repaired offline;
worker1 restarted from CPU expiry with fresh IDs and passed all seven in one run.
Earlier failed attempts remain in the reports. The completed sequences contain
14 cases; audit archives retain 20 started scratch episodes across all continuations,
including the earlier attempts. The prior incomplete supervisor-loss case was
not relabelled as passed; its fresh rerun passed.

## Uninstall, verification and current footprint

The uninstall plan was displayed before execution. The real tool removed the
helper executable and active state directory on both workers, retaining private
audit archives. Independent readback checked absence of code/state and all
recorded fault scopes, supervisors and watchers (13 archived episodes on worker1,
7 on worker2). The global lock released correctly.

The same approved helper was then reinstalled. Independent readback verified
its hash, root ownership/private permissions, empty active state and retained
archives. Four scratch Pods were removed using their exact UID preconditions.
Both inventories are empty, the original global lock is idle, and final app
health passes: 12/12 ready, positive traffic, zero reported 5xx and p95 about 25 ms.

Retained on each worker:

- `/opt/chaosgen-lab/lab_resource_guard.py` and fresh private state directories.
- `/var/lib/chaosgen-lab-resource-archive-d4ba4f25-c13b-499d-a3c1-db1dd53e24a7`.

Retained in Kubernetes: `chaosgen-lab-rehearsal`, its deny-all policy and idle
`lab-resource-global` ConfigMap. No scratch Pods or fault processes remain.
Helper SHA256 remains
`01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd`.

## Validation and limits

Full repository synthetic gate: **2,206 passed, 5 skipped, zero failures/errors,
75.90% coverage**. All 420 final Python source hashes match. The installed helper
was not changed. Local operator-source checks and actual-worker results are
separate evidence from the repository suite.

The 120-second frontend estimate is primarily an admission/between-episodes gate
and slow in-episode backstop. It offers no guaranteed fast onset response.
Readiness/restarts/current OOM, node-local PID/headroom checks, 15-second heartbeat
loss and hard 120-second expiry are distinct protections.

The stale-monitor drill used a local fixture, not an actual Prometheus outage.
Controller loss killed the owned controller and stopped its heartbeats; no
physical network partition or node reboot was induced. Owner stop used a separate
SSH transport; console login availability was owner-confirmed, but no interactive
console stop was exercised. These results do not prove real-service readiness.

## Next, in order

1. Per-service dose admission and low-dose implementation/tests.
2. Session-specific calm-window/bundle readiness and synchronized fault labels.
3. Gate B approval before uncounted first light; separate C/D approval before sessions.

TrainTicket remains frozen. No real-service fault, model promotion, new scoring
or shared-model claim follows from this Gate A pass.

- [Completion report and all cases](evidence/lab-gate-a-complete-20261024/report.json).
- [Independent uninstall readback](evidence/lab-gate-a-complete-20261024/uninstall-independent-readback.json).
- [Independent reinstall readback](evidence/lab-gate-a-complete-20261024/reinstall-independent-readback.json).
- [Final application/lock/worker readback](evidence/lab-gate-a-complete-20261024/final-readback.json).
- [Prior checkpoint, preserved](evidence/lab-gate-a-complete-20261024/prior-drill-checkpoint.md).
