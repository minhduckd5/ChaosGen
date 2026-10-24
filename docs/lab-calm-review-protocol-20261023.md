# Saved lab aggregate review: declared before interval selection

Scope: numeric files from the approved seven-day export only, no live calls,
model scores, fitting, raw logs/traces or protected older datasets. This review
does not authorize fitting or injection. Evaluate only intervals whose entire
support is at/after17October2026 00:00+07. The export remains unchanged.

Use the existing frontend rule: p95<1s, HTTP5xx fraction<1%, positive request
support. Reconstruct60-second histogram/counter increments from consecutive
export snapshots. Reject resets, missing/nonfinite values, nonmonotonic buckets,
missing+Inf or bucket/count disagreement. Compute linear interpolated p95 from
the cumulative bucket increments; if p95 falls in+Inf, mark it unsupported.
This reconstruction is not a claim of exact Prometheus rate extrapolation.

Require positive limits, finite CPU/memory/network observations for all four
targets, stable pod/UID/node/container ownership over consecutive minutes,
all exported application containers ready with unchanged restart counters,
unchanged deployment generations/capacity and scrape up=1. Raw source-clock
age must be0–90s at both ends of each minute; underlying source clocks must
advance when deriving frontend increments. This is a conservative quality
admission bound, not a detector threshold. Do not fill missing points with zero.
Reject missing identity/clock checks rather than assuming continuity.

Report every maximal eligible stretch of at least104 minutes (learning support)
and127 minutes (healthy evaluation support). These are observed-rule candidates,
not proof of authentic source ownership or absence of unobserved incidents.
At one-minute resolution, brief events may be missed. Stable load rate cannot
be established from no injections alone; record the observed request-rate
range. Source binding/workload provenance remains a separate acceptance gate.

Prospective selection: first chronological qualifying104-minute portion for
7min warm-up,30min fit,7min purge,60min calibration. Select the first qualifying
127-minute portion on a later local calendar day for7min warm-up and120min
evaluation. No overlap, no concatenating gaps, no selection by model results.
If absent, fresh collection remains required. Numerical eligibility alone does
not authorize training or freeze an unreviewed lab feature mapping.

Dose sanity checks use only the proposed30-minute fit portion, never the
healthy evaluation. Fault-day drift checks remain required in both sessions.
Scope B is24 attempts: four services x three fault types x two repetitions,
each repetition in its own12-attempt session. No tuning on those results.
