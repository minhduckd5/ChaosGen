# Gate A: exact reconciliation and uninstall

**Final Gate A result:** both-worker seven-case rehearsals and real
uninstall/verify/reinstall passed. Both controller-loss drills exercised this
reconciliation command, kept the lock occupied until cleanup, denied a competing
worker, and proved cancellation prevented old-episode rearm. Uninstall removed
helper/active state on both workers, independent readback checked absence and
archived process/scope cleanup, and the same reviewed helper was reinstalled.
Both active inventories are empty; archives and original idle lock remain.
See the [completion report](lab-gate-a-drill-results-20261024.md).
Earlier stop records below are historical. Do not run uninstall again merely
because a historical section says it is pending.

Latest checkpoint: three worker1 drills passed; supervisor loss removed its
load in0.069s but failed post-verification. All later cases stopped, scratch
Pods were removed by UID, both workers are clear and the original lock is idle.
The owner has explicitly authorized real uninstall/verification/reinstall at
the successful end of Gate A; no additional approval is needed for that same
scope. It has not run yet. Preserve the failed case and use the
[current results and continuation sequence](lab-gate-a-drill-results-20261024.md).

Current24October checkpoint: monitor admission and full regression passed
(2,198 tests, five skipped,75.89697% coverage). The reviewed helper is now
installed on both workers. Identity staging failed before any drill/load;
read-only reconciliation confirmed no episode/fault scope and an idle global
lock. All four created scratch Pods were deleted with UID preconditions.
Helpers/private directories plus namespace/idle lock remain; actual drills and
real-worker lock-recovery rehearsal are still pending. The historical records
below predate this installation. See the
[current Gate A result](lab-gate-a-20261024.md) and
[cleanup receipt](evidence/lab-gate-a-scratch-cleanup-20261024.json).

Latest continuation: the original job ambiguity was resolved by explicit instance
binding, but the next read-only health check lacked p95/traffic/error-rate outputs.
It stopped before installation again. The historical stop record below is retained;
the [new evidence](evidence/lab-gate-a-source-binding-20261024.json) supersedes its
next-diagnostic status. No helper, scratch resource or fault was created.

24 October2026. Gate A is approved subject to the owner's conditions; both
Proxmox consoles are confirmed accessible. **Execution stopped before installation**
on the first live health-admission failure: `Ambiguous scrape job`. The controller
did not reach a valid frontend-health result. No helper, Pod or fault was created.
Do not retry, bypass source binding or infer that the frontend itself is unhealthy.
The procedures below are prepared for the later rehearsal, not executed now.

## Lock reconciliation

Never delete the lock or reset it using the initial resource manifest. Use the
exact local identity originally frozen for the episode. From terminal B on the
operator laptop, after the original controller is deliberately stopped:

```powershell
Set-Location 'C:/Users/A/.codex/worktrees/lab-domain-full-synthetic/AIO-Chaos-Tool'
$held = kubectl --context default --namespace chaosgen-lab-rehearsal get configmap lab-resource-global -o json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $held.data.phase -ne 'active') { throw 'No owned active lock; stop.' }
$episode = $held.data.episode
$worker = $held.data.worker
$parsedEpisode = [guid]::Empty
if (-not [guid]::TryParseExact($episode, 'D', [ref]$parsedEpisode)) { throw 'Invalid episode; stop.' }
if ($worker -notin @('k3s-worker1','k3s-worker2')) { throw 'Unexpected worker; stop.' }
$identityPath = Join-Path 'scratch/lab-gate-a-20261024/identities' "$episode.json"
if (-not (Test-Path -LiteralPath $identityPath)) { throw 'Original local identity missing; do not reconstruct it from the lock.' }
$identity = Get-Content -LiteralPath $identityPath -Raw | ConvertFrom-Json
if ($identity.episode -ne $episode -or $identity.namespace -ne 'chaosgen-lab-rehearsal') { throw 'Not the owned scratch episode; stop.' }
$attempt = [guid]::NewGuid().ToString('D')
$out = Join-Path 'scratch/lab-gate-a-20261024' "reconcile-$episode-$attempt"
python -I -S scripts/lab_guard_maintenance.py reconcile --identity $identityPath --worker $worker --expected-source-sha256 01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd --output $out --execute-approved
if ($LASTEXITCODE -ne 0) { throw 'Reconciliation failed: preserve the lock and report; no retry.' }
```

The identity directory is populated only after approved scratch Pod creation,
using observed UID/container metadata. If it does not exist, the procedure stops;
there is no fabricated identity or automatic retargeting.

The command does the following, in order:

1. Read the exact active lock and compare episode/worker. If node state exists,
   compare its complete declared identity with the saved local identity before
   requesting idempotent cleanup of that episode.
2. Verify the installed helper's SHA, root ownership and permissions. Acquire
   the node's active lock, with a bounded3s wait for a stopping supervisor.
3. Recheck the recorded episode and owned cgroup. Missing/changed state with a
   remaining cgroup stops. A stopped episode must have no owned workers/cgroup.
4. Create/preserve an exact cancellation marker in the episode directory. This
   also handles a controller that died after taking the cluster lock but before
   creating node state. A delayed original controller cannot arm that episode:
   the helper requires an entirely new episode directory.
5. Independently read inventories on **both workers**. Any open episode, remaining
   owned scope, API/SSH failure or disagreement keeps the lock occupied.
6. Release using the original UID/resourceVersion compare-and-swap. Another
   controller or operator change cannot be overwritten. Preserve the local receipt.

The controller-loss drill must demonstrate: lock remains occupied after loss,
this reconciliation command succeeds, the old episode cannot be rearmed, both
workers remain clear, and a subsequent **new scratch episode** can claim the lock.
An unlock without all those checks is not a passing drill.

## Uninstall at wrap-up

The script is `scripts/lab_guard_maintenance.py uninstall`. Its default previews
locally, makes no connection, and removes nothing:

```powershell
python -I -S scripts/lab_guard_maintenance.py uninstall --expected-source-sha256 01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd --output scratch/lab-uninstall-20261024
```

For the owner-approved wrap-up only:

```powershell
python -I -S scripts/lab_guard_maintenance.py uninstall --expected-source-sha256 01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd --output scratch/lab-uninstall-20261024 --execute-approved
```

Before any removal, it verifies both workers are clear and claims the shared
cluster lock. Each node then verifies helper bytes/ownership, takes its local
active lock, rejects symlinks/unknown files/incomplete episodes/live supervisors
or watchers, and verifies every owned cgroup is absent. It moves its private
state directory into a uniquely named root-owned audit archive, removes the
executable helper and removes its now-empty code directory. No recursive delete,
application mutation or process kill occurs. It releases the cluster lock only
when both nodes confirm success; partial failure keeps the lock occupied and
preserves a receipt for manual reconciliation.

**Audit records are retained**, not silently destroyed. The archive path is
returned in each node receipt. There is no executable helper left in that archive;
only JSON/lock/identity records. Export/retain those records under the study's
retention rule before separately authorizing their deletion. Retain the lock
namespace until uninstall is confirmed; deleting the namespace first bypasses
coordination. This wrap-up command has not been run on the lab.

## Local checks and live boundary

Nine mocked maintenance tests pass: lock/identity conflict, uncertain barrier,
other-worker activity, pre-arm cancellation ordering, and partial uninstall
failure. An isolated Linux test with fresh temporary directories passes source
hash rejection, cancellation barrier/repeat safety, unsafe-state rejection,
helper removal, audit preservation and repeat uninstall. The installed helper
source is unchanged; its approved pin remains `01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd`.

Full regression gate passed:2,182 tests, five skips, zero failures/errors,
75.89697% coverage; all420 Python source pins match.
These checks do not replace real-worker reconciliation/uninstall rehearsal.
After the monitoring-source failure is resolved under a read-only continuation,
allow **about2hours** for Gate A, with both consoles ready. B/C/D remain unapproved.

- [Admission failure](evidence/lab-gate-a-admission-failure-20261024.json).
- [Isolated maintenance check](evidence/lab-maintenance-selfcheck-20261024.json).
- [Original Gate A pack](lab-gate-a-20261024.md).

Next diagnostic scope, not executed after the stop: inspect only the two expected
jobs' non-secret job/instance/scrape-interval/health metadata. Establish the
intended source explicitly before changing a selector. Do not fix this by
accepting arbitrary duplicates, choosing the first instance, widening freshness
or disabling admission. No frontend-unhealthy claim is supported by this failure.

- [Full maintenance gate](evidence/lab-maintenance-verification-20261024.json).
