# Gate A: actual-worker drill checkpoint

24 October2026 (+07). **Incomplete: stopped at the first failed post-check.**
No application service received a fault. Four capped scratch attempts ran on
worker1. Worker2 was qualified read-only but no drill ran there.

| Drill | Worker1 | Worker2 |
| --- | --- | --- |
| CPU120s expiry | PASS: removed after120.063s | Not run |
| Short memory expiry | PASS: removed after5.077s | Not run |
| Independent owner stop | PASS: removed0.051s after trigger | Not run |
| Supervisor loss | INCOMPLETE: removed0.069s after kill, post-check failed | Not run |
| Watchdog loss | Not run | Not run |
| Controller/connection loss and lock reconciliation | Not run | Not run |
| Deliberately stale monitor observation | Not run | Not run |

## What changed and what failed

The scratch sentinel capture now requires the unique container namespace PID1,
its recorded start time and exact cgroup membership. Seven synthetic selector
checks pass. Both actual sentinels were captured successfully without changing
the installed helper or any real-target resolver/ambiguity check.

Scratch Pod creation returned success, but the receipt reader incorrectly
expected one JSON object from kubectl's four-object output. No create was retried.
Direct readback established the four ready Pods, qualified both workers, and
verified the original lock UID and version before any load started.

The supervisor-loss intervention killed only the recorded owned supervisor using
a PID handle and checked start identity. The independent watcher removed the load
in0.069s. The controller confirmed cleanup and released the global lock. However,
the post-check called the strict resolver again; concurrent scratch processes
made its one-process requirement fail. This remains a failed/incomplete case,
not a passing drill. No later intervention ran.

Read-only reconciliation verified the original target PID/start identity using
the helper's existing explicit-request preflight and confirmed the sentinel was
unchanged. The local operator post-check was repaired to use that recorded
identity, rather than resolve a new one. It was used for reconciliation only;
the incomplete drill was not rerun. The helper and real-target checks are unchanged.

## Cleanup and installed footprint

All four scratch Pods were removed using their recorded UID preconditions and
absence was confirmed. Both worker inventories are clear; the global lock is
idle and retains its original UID. Frontend health passes:12/12 ready, p95~25ms,
positive traffic and zero reported5xx. No application restart or mutation occurred.

Both workers still have the approved root-owned helper and private audit/state
directories. The scratch namespace, deny-all policy and idle lock remain. The
helper source SHA is still
`01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd`.

## Next continuation

Requalify, recreate only absent scratch Pods and reuse the existing idle lock
without resetting it. Preserve the failed attempt and use a fresh episode ID
for a supervisor-loss rerun with the repaired known-process post-check. Finish
the remaining worker1 cases and all seven worker2 cases. Any failed condition
stops the run again.

At the successful end of the drills, the owner has now explicitly approved:
preview the uninstall plan, run the real uninstall, verify helper and original
state paths absent on both workers while audit archives remain, and reinstall
the same approved helper bytes. This exit-path rehearsal has **not run** because
the first failed drill condition stopped the sequence before that point.
Gates B/C/D remain unapproved.

The frontend120s average is an admission/between-episodes gate and a slow
in-episode backstop. It can flag a sustained violation before a fault ends, but
there is no guaranteed fast detection from physical onset. Faster episode
checks use target readiness, restart count and current OOM state from Kubernetes,
plus node-local PID/headroom checks,15s heartbeat loss and the hard120s expiry.
Query/API transport delay still applies; these checks are not instantaneous.

The repository's last full synthetic gate remains2,198 passed, five skipped,
75.89697% coverage, with all420 Python hashes still matching. It was not rerun
because repository Python source did not change in this continuation. Local
operator-source selector checks and actual-worker evidence are separate evidence.

- [Machine-readable report](evidence/lab-gate-a-drills-20261024/report.json).
- [Original post-check failure and reconciliation](evidence/lab-gate-a-drills-20261024/stop-readback.json).
- [Cleanup and health readback](evidence/lab-gate-a-drills-20261024/cleanup.json).
