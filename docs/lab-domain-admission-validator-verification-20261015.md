# Pure fixture admission validators — verification15/10/2026

**Authorized offline scope completed.** Final full gate at code commit
`02f88b3b15c9e0219085739d5fe890e71547e877`: **1,783 passed,5 skipped,0 failed/errors**,
coverage **74.29324106475839% of the entire chaosgen package**, unchanged70% gate.
Raw receipt has `full_gate_passed=true`; this is Windows synthetic evidence only.

Owner's direct approval covers pure validators/tests, invented fixtures and an
injected fake signature verifier, with no new dependency, live adapter, real
candidate, scheduler/lab action or opening of(b)/A1. Scope documentation was
committed separately at `e07ddb6`; implementation at `e4a3e31`, audited handoff
correction at `02f88b3`. Both code commits change only two added Python files.

## Implementation and boundaries

- `chaosgen/evaluation/lab_domain_admission.py`: bounded canonical document
  verification through `FixtureSignatureVerifier`, exact identity/hash binding,
  pinned event-map v1, journal transitions, scoped event accounting, per-attempt
  integer-microsecond D7 and A2 cause/cleanup/policy/audit handoff validation.
- `tests/test_lab_domain_admission.py`: **102 parameterized fixture cases**,
  all invented in memory; no real keypair/signature/model/audit acquisition.
- Public assessment requires the repository synthetic guard/run. Registration
  and projection have fixture-specific schemas; the real candidate manifest is
  explicitly refused. No API/consumer/collector imports the new module.
- Only standard-library imports are added. Existing dependency files, synthetic
  runner/boundary, baseline300s policy, strict scoring/certification and all371
  prior source pins remain unchanged. All373 final receipt source pins match.
- Success always leaves CLEAN, real signature verification, source authentication,
  capture/model-load/score/fault authority and fit certification false. No I/O,
  model deserialization, persistent score/retry claim or dispatch is implemented.

The mock accepts only registered exact public-key/signature/message tuples.
Wrong key, domain, payload, signature, verifier exception and truthy non-bool
responses are denied. This tests control flow, not Ed25519 mathematics or owner
authentication. Provider/version and private-key custody remain future decisions.

Identity, D1/D2/source/amendment/freeze and effect/stop/recovery receipt hashes in
fixtures are fabricated. Their presence, format, binding and state are checked;
their real content, health measurement, actual actor, source truth and operational
completeness are not independently authenticated. The live adapters remain absent.

## D7 and handoff details

Threshold is exactly240000000us, tolerance0:240s passes the gap check;
240.001s/300s/360s fail. Floats, booleans, nonfinite and invalid timestamps are
refused, without applying the D3 epsilon. Intervals are half-open; a pair ending
exactly at support_start is outside, while a pair straddling that boundary is
checked. Both support boundaries still require observations.

A2 can tolerate a22-hour gap wholly outside its support. It requires a fresh
referenced BEFORE, matching identity/frozen policy, A1 independent invalidity,
no score claim, owned cleanup/recovery and a complete audit handoff. The final
correction binds handoff head to the fresh BEFORE audit head, fixes audit end
to its timestamp and rejects a malformed BEFORE delta even in the outside gap.
The earlier passing full receipt is retained as evidence of the earlier code;
it does not substitute for the final corrected gate.

## Retained runs

| Run under scratch | Kind / code | Passed | Failed/errors | Coverage entire package | Full gate |
| --- | --- | --- | --- | --- | --- |
| `repo-synthetic-5v7868gp` | Initial diagnostic, superseded working source | 94 | 0/0 | 9.04774465840148% | false |
| `repo-synthetic-orty2j1j` | Admission/consumer/baseline diagnostic; pins match e4a3e31 | 132 | 0/0 | 16.47767229254571% | false |
| `repo-synthetic-f4qygjar` | Passing earlier full, e4a3e31 | 1780 | 0/0 | 74.29223026108839% | true |
| `repo-synthetic-dwwi4bkt` | Corrected handoff diagnostic; pins match02f88b3 | 135 | 0/0 | See retained receipt | false |
| `repo-synthetic-i59qgc9t` | Final full,02f88b3 | 1783 | 0/0 | 74.29324106475839% | true |

All diagnostic exits1 are from unchanged70% whole-repository coverage with a
selected test subset, not assertion failures; diagnostic-maxfail/targets also
prohibit a full-gate claim. Final full run took461.18s. Five skips retain the
existing service/process/network integration, real-export, unavailable Helm and
two POSIX-permission-on-Windows exclusions. Existing deprecation warnings remain.
The132/135 diagnostics include33 existing consumer/baseline cases plus99/102 new
cases respectively. Module-only final line coverage is92.10526315789474%; it is
not the whole-package74.29% denominator.

Final receipt: `scratch/repo-synthetic-i59qgc9t/verification.json`.
SHA256: `ec5f5d26bc1a3a80462d06d82371759953d231b752f5c06d577d18adb4db98be`.
Unchanged pytest.ini SHA256:
`1406049bba3cb3943979f60d467c9ef1b03b2a9b2d75f2de36a96a5bfa6ada7b`.
Machine-readable report: `docs/evidence/lab-domain-admission-validator-verification-20261015.json`.
Fresh index: `scratch/admission-validator-20261015-02f88b3/SHA256SUMS.json`.
Old receipts/indexes remain unchanged. Hashes bind retained bytes, not real source
authenticity, owner signatures, historical integrity or effective loaded config.

## Resilience hypothesis, blast radius and rollback

Fixture checks support the hypothesis that corrupted/rebound input, wrong actor/
target, missing support, excessive D7 gap or invalid retry handoff cannot pass
fixture admission. Expected fault never becomes CLEAN and no real operation is
granted even on a passing fixture. A partition/unknown receipt does not create
permission to retry; actual owned cleanup remains the owner's separate duty.

Blast radius is two new source/test files and generated local evidence. No live
transport, source/model/configuration mutation, dependency acquisition, scheduler
change, lab access, push or infrastructure cost change occurred. Python audit
guards are not an OS sandbox; full gate is not Linux containment/live proof.

Rollback is to stop using the isolated fixture helper or revert its reviewed
source/test changes while retaining evidence. No reset of other work, deletion
of mirrors or cluster/task intervention is needed. No<60s infrastructure rollback
or600s self-expiry is claimed or measured. D1/D2, real signatures/binary re-hash,
typed live source/model adapters and all owner operational gates still block(b)/A1.
