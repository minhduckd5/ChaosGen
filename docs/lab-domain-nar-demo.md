> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# Shared NAR and isolated demo consumer

This implementation accepts fabricated fixtures only. It does not supply a
live source transport, real signature verifier or frozen production model
loader. Approval booleans, image digests, source clocks, epochs and policies in
tests are deliberately fabricated. Runtime capture/scoring and all amendments
remain separately gated. The strict manifest stays `captured_not_certified`
with `scoring_permitted=false`; the separate consumer cannot certify it.

The versioned `source_contract` implements shared NAR-01. `pipeline_drop` is a
typed, hash-bound assertion about configured metric filtering absence, matched
to independent BEFORE/AFTER observer results, image/configuration identity and
the reviewed definition. It is never converted to a numeric zero or a claim of
loss-free transport. Legacy registrations retain their numeric requirement.
Typed registrations require staged capture/seal. The collector CLI accepts
`--observer-before`/`--observer-before-sha256` for fixture capture and
`--observer-after`/`--observer-after-sha256` for sealing, with bounded 9 MiB
documents. There is no credential acquisition in these paths.

Quality policy is registered independently of responses, with exact expected
series, source type/temporality and per-series source clocks/epochs. Fixture
bounds do not select live operational limits. NAR-02 rejects stale original
timestamps, invalid gaps and nonfinite data; NAR-03 catches whole-window missing
series; NAR-04 compares raw histogram buckets/count and their original clocks
and epochs; NAR-05 propagates raw invalidity across complete rolling support
instead of treating `min_periods` as quality proof; NAR-06 verifies pipeline,
clock and epoch inventory; NAR-07 rejects resets, restarts and missing
predecessors; NAR-08a rejects unsupported types/temporality and negative
counters. Initial counter/raw warm-up bins are explicitly unqualified. No
feature arithmetic, missingness masks, population standard deviation, scaler,
model or threshold is changed by the gate.

NAR-08b remains a limitation: internally consistent co-loss/coalescing,
post-ACK crash, between-observation drift and upstream/TSDB loss may evade these
checks. Invalid data never establishes that the cause was independent of fault
effects. Unknown cause denies retry.

`lab_domain_demo.score_once` validates the mirrored sealed bundle and data
quality before calling an injected **synthetic** scorer. It writes a mirrored
quality verdict, then either a quality rejection with no score dispatch or a
one-way score claim before the callback. Silent model output is retained along
with threshold/time/UNKNOWN gaps. A callback error burns the claim and writes a
sanitized uncertainty record. Removing claims or changing mirror roots is not
a supported recovery procedure. Source artifacts and both mirrors must be
retained, including failed attempts.

A fixture A2 decision needs a preregistered retry-policy hash, independent cause
review, no scores seen/claimed and explicit cleanup/recovery evidence. Only
A1+A2 is allowed. A2 needs a new nonoverlapping window and unchanged source
policy, identity, model and threshold. A mirrored claim at the A1 roots consumes
A2 once, including invalid/uncertain A2 outcomes, and requires A1 disclosure.
These fixture decisions do not authenticate the operator or authorize capture,
fault injection, cleanup, scheduler writes or another session.

Module/code and installed runtime version bindings are checked before dispatch;
they are a bounded source binding, not an attestation of every transitive
dependency. Historical replay/golden comparison has not been executed. The
existing synthetic suite is run with `scripts/verify_lab_domain_synthetic.py`
using Python `-I -S`, no plugin autoload, network/process/data denial and
temporary mirrors. This is not an OS sandbox or live proof.

Resilience hypothesis: malformed, stale or partial source evidence refuses
scoring, retaining an audit trail without altering the lab. Blast radius is
the isolated checkout and fabricated local outputs. Rollback means stopping
the fixture consumer and reverting this local commit while preserving evidence.
No live rollback duration, service recovery or Z cleanup bound is established.
