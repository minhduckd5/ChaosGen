# Gate B passed — 25 October 2026

One approved, **uncounted** low-dose CPU trial ran on shippingservice,
worker2 (`10.50.1.212`). No memory or network fault ran.

| Check | Actual result |
| --- | --- |
| Local time (+07) | 15:03:46.560–15:04:16.575 |
| CPU cap | 0.01 core; kernel quota `1000 100000` |
| Load duration | 30.014894 s; normal expiry, within 35 s |
| Application identity | Recorded PID/start identity unchanged |
| Cleanup | No owned load remains; global lock released |
| Recovery | 421.156 s, 36 valid observations |
| Workloads ready during recovery | 12 at every observation |
| Front-end errors during recovery | 0% at every observation |
| Highest recovery front-end p95 | 28.33 ms |

Episode: `ede54a98-2e34-43ac-ab74-39f6fbef1a18`.
UTC onset/removal were recorded by the worker, alongside monotonic times;
they were not rounded to metric bins or shifted afterward. The actual cgroup
cap and zero helper-worker OOM kills were read back. Target readiness and
restart/OOM state passed the existing health rule throughout recovery. Both
workers stayed clear and the original global lock stayed idle at each recovery
check. The helper and audit records remain installed; no uninstall was run.

## Clock repair and admission

The owner approved Gate B and clock repair, and confirmed VM 212 console login,
the owner-stop terminal and VM 211 reachability. Windows Time was started in
its existing **Manual** startup mode. The initial resync returned exit zero but
reported no time data; that attempt was treated as failed. Its early receipt's
`completed` field reflects service start and is not proof of synchronization.

After a bounded three-sample probe confirmed the configured `time.windows.com`
source responded, the final resync succeeded. Windows reported Leap Indicator 0
and synchronized stratum 5. No configured peers, startup type or VM clocks
were changed. The separate worker2 clock check passed at 0.304 s offset and
0.638 s RTT. The pinned command then passed its own clock/identity checks and
30-minute healthy-history admission before arming. The trial command was
invoked once; no new episode or retry was used.

The source-pinned preview passed first. The reviewed helper bytes remain
`b464e799e235b60953fa52adbb4829ae923a96f6ae0b613eb4876cb85bd14e94`.
The pack remains
`736d3db1696f275d0961fec4f3b5bb73d88ea39b58652ebb0a85a8a8958803c6`.
The application source is unchanged from the 2,247-pass synthetic gate. The
read-only recovery timer also passed two isolated self-checks before use.

## What this proves and what remains

This is a safe first-light result for one small CPU load on one real service.
It does not measure detector recall, accuracy or false alarms. No model was
trained, scored, adapted or promoted during Gate B. No counted attempt ran.

The recovery checks are sampled, approximately every 12 seconds; the underlying
scrapes are 30 seconds and front-end rates use a 120-second window. Brief
events between observations can be missed. The independent owner stop was
ready but not needed; process-kill recovery, real network loss, reboot and a
real-service memory fault were not tested during Gate B.

**Gates C and D are not approved.** Before Gate C, choose its actual start time,
refresh matching calm-window/model readiness and run fresh admission. The
10:03 planning anchor is not a counted-session schedule. Exclude this known
fault interval from any future healthy-learning/evaluation data and apply the
existing purge/warm-up rules. Do not reuse this consumed Gate B episode.

Evidence: [completion report](evidence/lab-gate-b-complete-20261025/report.json),
[actual UTC labels](evidence/lab-gate-b-complete-20261025/actual-fault-label.json),
[controller receipt](evidence/lab-gate-b-complete-20261025/control/receipt.json),
and [recovery receipt](evidence/lab-gate-b-complete-20261025/recovery-receipt.json).
