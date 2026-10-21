# TrainTicket declaration review — 2026-10-21

The approved runner is committed as `d66a139`. This slice only checked a small
numeric preview and drafted declarations. **No public-data model was fitted,
calibrated or scored. Stop here for review.**

## What the preview changed

1. Eadro has promising healthy recordings, but its on-disk units are not yet
   established. In the auth-service sample, memory_usage is about 0.00328.
   That is not enough evidence to call it bytes, GiB or a fraction of a limit.
   RX/TX values fall and include fractional values, so treating them as raw
   running byte counters would be unsafe. CPU percent also cannot be quietly
   relabeled as cores. The source query/export formulas are still needed.
2. Actual fault starts do not usually land on minute marks. The runner currently
   requires aligned portion boundaries and uses the portion start as onset.
   Rounding would change reported response time. Preserve the exact onset in
   a separate field, while keeping the input bins aligned to 60 seconds.
   This is a real runner limitation found during declaration review; no silent
   rounding or code change was made here.
3. TrainTicket is an application, not proof that recordings came from the same
   deployment. Eadro is a 2022 collection; the sampled RCAEval RE1/RE2 clocks are
   in 2023/2024. Same-deployment equivalence is unverified. Keep three separate
   proposed runs and do not call Eadro healthy support local history for RCAEval.
   Whole-application exclusion from shared training still applies to all copies.

## Exactly what was opened

- Eadro's ts-auth-service and ts-assurance-service CSVs in the first fault
  acquisition: header plus first/last three numeric rows each.
- The same two metric CSV members in each of three named healthy archives:
  first/last three rows each, in memory. No extraction to disk. Archive metadata
  was listed first. Logs and spans exist in these archives, but **none of those
  member payloads was opened**. Mixed archives were not fully hashed.
- Five RCAEval TrainTicket metrics.json files: only 4 KiB from each end, reporting
  three numeric pairs from each end. The beginning is the first series; the tail
  belongs to the final series. This does not establish common bounds or a full
  metric-name map. Their tiny inject_time.txt metadata was read.
- Eadro's first fault-label JSON and two named healthy-label JSONs. Labels are
  experimental metadata, not an assumption based on low detector scores.

That is eight CSV files/members, five JSON metric previews, three Eadro label
files and five injection timestamp files. Six rows/pairs are reported per metric
input. No other application, protected holdout, raw log or trace was inspected.
No full metric matrix was loaded or hashed. Preview SHA256 values bind only the
bounded fragments; they are **not** usable full-input pins for the runner.

The preview used a stdlib-only script with explicit input paths, no model
imports, no discovery, no network/process calls and one allowed receipt output.
Its Python audit guard is not an OS sandbox. The script and receipt are retained
under scratch/trainticket-declaration-review-20261021; the curated evidence is
docs/evidence/trainticket-preview-20261021.json.

## Eadro findings and proposed use

The header is timestamp, cpu_usage_system, cpu_usage_total, cpu_usage_user,
memory_usage, memory_working_set, rx_bytes, tx_bytes. Observed head/tail spacing
is one second, consistent with the paper's collection description. The exact
on-disk metric formulas and original scrape freshness remain unverified. The
author's metric-name list agrees with these seven fields, but its preprocessing
code standardizes them without documenting their original units.
[Eadro paper](https://zbchern.github.io/papers/icse23c.pdf),
[author metric-name definitions](https://raw.githubusercontent.com/BEbillionaireUSD/Eadro/main/codes/preprocess/util.py),
[author preprocessing](https://raw.githubusercontent.com/BEbillionaireUSD/Eadro/main/codes/preprocess/single_process.py).

The previously generic TT-no-fault.txz contains a third acquisition dated April
20 by its member names. Each archive's two sampled service files has endpoint
span 8,106 seconds (about 2 h 15 min), with one-second spacing at both ends.
Three endpoint spans are about 6 h 45 min. This is **not** a full continuity
check or confirmation of exactly seven usable healthy hours. The two named
April-21 acquisitions have explicit empty fault lists; no individual empty-fault
label for the generic third archive was reviewed. Keep that third archive in
reserve for now. Publisher provenance is [the Eadro release](https://zenodo.org/records/7615394);
local archive equivalence to the publisher's original bytes is not certified.

| Acquisition member root | First sampled tick | Last sampled tick | Label evidence | Proposed use |
| --- | --- | --- | --- | --- |
| TT.2022-04-20T134450D2022-04-20T155957 | 1650404690 | 1650412796 | individual label not found in reviewed scope | reserve_unverified_healthy_label |
| TT.2022-04-21T105158D2022-04-21T130705 | 1650480718 | 1650488824 | empty fault list | target_fit_and_calibration |
| TT.2022-04-21T153246D2022-04-21T174753 | 1650497566 | 1650505672 | empty fault list | untouched_healthy_evaluation |

Conditional first comparison: use the first explicitly labeled healthy archive
for 30-minute fitting and 60-minute calibration, with the agreed warm-up/purge.
Both B and C use calibration [1650483360, 1650486960).
Fit is [1650481140, 1650482940). Hold the second labeled
archive out for healthy false-alert evaluation. Evaluate the earlier fault
acquisition in explicit retrospective mode. These are proposed source-clock
windows, not executable or approved inputs; completeness, labels, identity,
independence, units and full hashes still need review.

Numeric CSV/label clocks agree at integer-second starts in the sampled files.
Their acquisition filename wall clocks are 16 hours ahead if numeric stamps
are interpreted as Unix seconds. Do not use filenames as timestamps or apply a
guessed offset. Keep the publisher's numeric metric/label clock together until
its timezone/export provenance is resolved.

The first fault acquisition contains nine recorded injections, each lasting
600 seconds, targeting food, travel and contacts containers. It begins its first
fault about 2.69 seconds after recorded acquisition start. Its short gaps are
not certified healthy recovery. All nine episodes have less than 900 seconds
before the next injection or acquisition end; a 15-minute figure for these
isolated onsets must therefore be unavailable/censored. Five-minute follow-up
is present in the label schedule, but numeric support still needs validation.
Rolling features for later episodes can contain the preceding fault because
the recovery gaps are shorter than 420 seconds. Report that limitation rather
than claiming nine independent, clean-start trials.

## RCAEval findings

The publisher defines inject_time.txt as a Unix injection timestamp and describes
normal collection followed by a fault. This does not establish every local
metric's unit, original scrape cadence, continuity or exact fault end.
[RCAEval format](https://github.com/phamquiluan/RCAEval#file-structure),
[collection description](https://arxiv.org/html/2412.17015v5#S3.SS3).

| Sampled case | Start-to-injection | Injection-to-final-series tail | Exact onset | Minute aligned? |
| --- | --- | --- | --- | --- |
| re1tt_ts-auth-service_cpu_1 | 8 min | 8 min | 1693187418 | no |
| re1tt_ts-auth-service_mem_1 | 8 min | 8 min | 1693189794 | no |
| re1tt_ts-auth-service_delay_1 | 8 min | 8 min | 1693188600 | yes |
| re2tt_ts-auth-service_cpu_1 | 12 min | 12 min | 1705918105 | no |
| re2tt_ts-auth-service_delay_1 | 12 min | 12 min | 1705921865 | no |

These are endpoint observations from different series, not a verified common
window. The first series is ts-admin-basic-info-service_cpu in every preview;
it is not the injected auth-service's CPU series. CPU units cannot be inferred
from its values. Other metric names/mappings remain outside this small preview.

Eight/twelve minutes of candidate pre-fault support cannot satisfy 30-minute
fitting plus 60-minute calibration. Under the unchanged design, RCAEval B/C are
unavailable without additional verified support from the **same deployment**.
Eadro recordings are not a shortcut. The sampled post-fault endpoint spans are
also shorter than 15 minutes, so do not invent a secondary-window result.

## Readiness, not detector results

| Target | A shared + baseline | B adjusted cutoff + baseline | C local fit + baseline |
| --- | --- | --- | --- |
| Eadro TT | Not run: units, exact-onset support, shared source bundle pending | Conditional: same checks plus reviewed healthy calibration | Conditional: same checks plus reviewed healthy fit/calibration |
| RCAEval RE1 TT samples | Conditional transfer after review | Unavailable under fixed recipe: 8 min pre-fault sample span | Unavailable under fixed recipe: 8 min pre-fault sample span |
| RCAEval RE2 TT samples | Conditional transfer after review | Unavailable under fixed recipe: 12 min pre-fault sample span | Unavailable under fixed recipe: 12 min pre-fault sample span |

There are no recall, delay or false-alarm measurements yet. A/B also require a
compatible shared model fitted/calibrated without TrainTicket. No such public
source fit has been performed. The existing frozen lab candidate cannot simply
be relabeled as this benchmark's shared model.

## Concrete review decisions before execution

1. Confirm separate target runs for Eadro TT, RCAEval RE1 TT and RCAEval RE2 TT.
   Prioritize Eadro for the three-way comparison; keep RCAEval as conditional
   transfer-only under the current history recipe.
2. Resolve the exported metric formulas/units before choosing a common resource
   profile. Reject unsupported columns rather than guessing conversions. A
   request profile is not established by these numeric previews.
3. Fix exact-onset versus bin-window handling, including competing-fault censoring,
   before real scoring. Required tests: fractional/non-aligned starts, exact
   delay arithmetic, two fully post-onset bins, unchanged aligned fixtures, and
   unavailable follow-up when the next fault arrives before the window closes.
4. After review, validate complete numeric timestamp support and hashes, prepare
   only declared metric members, and declare the compatible healthy Online
   Boutique source pool. Full Eadro acquisitions contain many service CSVs;
   combine them as one acquisition through the Python API, not fake independent
   runs per file. The CLI's one-file-per-acquisition limit remains unchanged.

This slice changes review documents only. The committed runner is unchanged;
its existing 2,084-test gate remains bound to d66a139's Python source. No new
full-suite run is claimed for documentation-only work. Rollback is to discard
these unapproved draft declarations; no data file or runtime state was changed.
