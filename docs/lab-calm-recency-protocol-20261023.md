# Revised calm selection: recent, matched time of day

Declared before replacement window selection. Supersedes only the earliest-window
selection in lab-calm-review-protocol-20261023.md; keep that earlier review/report
as history. Health, source-clock, identity, no-score and post17October rules stay
unchanged. Use only the already approved saved export; no new live queries.

Require an explicit timezone-aware planned first-session start at minute
resolution. Search backward over the preceding seven local calendar days. Pick
the latest fully qualifying127-minute evaluation-support portion starting at
exactly that local hour/minute, then the latest qualifying104-minute learning
portion at that same hour/minute on a strictly earlier day. Both must lie inside
the export and before session start, with at least seven minutes between the
learning end and evaluation start. No partial windows, gap concatenation,
automatic clock-time widening, older fallback or selection by model results.

The seven-day maximum age is a proposed freshness bound, not evidence that drift
cannot occur within seven days. Absence of a matched pair means unavailable:
collect or export recent permitted data under the appropriate scope. A long
export does not qualify just because it contains the earliest old pair.

Use one frozen bundle set for both CPU/memory sessions. Plan the second session
at the same local start hour, within48h of the first, and repeat the30-minute
pre-session drift check. Different timing or a failed check requires an explicit
prospective design update, not automatic refitting. Do not claim an exact future
session date without the owner scheduling it.

The owner's "how about now?" is a provisional clock anchor only:23October2026
15:14+07. Node-local expiry/independent stop has not been implemented/rehearsed;
this timestamp is not a live start authorization or a readiness claim. Recompute
selection for the actual approved session start when ready. Do not retune on
earlier healthy evaluation scores; none have been computed in this preparation.

Dose checks use ONLY the newly selected fit portion. Keep0.05-core CPU and10%
memory-limit proposals; record their ratio to fit-only normal spread and note
these are conspicuous perturbations under light synthetic load. No automatic
dose increase or choice based on detector results. CPU/memory only:16 attempts,
two8-attempt sessions. Network delay is future work pending suitable target-path
signals and scoped cleanup; it is not a promised visible resource anomaly.
