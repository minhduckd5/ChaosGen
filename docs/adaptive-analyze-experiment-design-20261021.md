# Predeclared comparison design, revision 2

Recorded 2026-10-21 after step 2B commit `8d60031`, before runner implementation
or any public-data scoring. This supersedes the step-2B split declaration only;
its receipts remain historical evidence of that implementation.

## Applications and comparisons

| Application | Role | Comparisons |
| --- | --- | --- |
| Online Boutique | Shared training and disjoint healthy calibration | Source support only |
| Sock Shop | Development, reserved for later routing decisions | No final-test tuning |
| TrainTicket | Main held-out target | A transfer, B cutoff adjustment, C local fitting |
| SocialNetwork | Held-out target | A; B/C conditional on verified independent healthy acquisitions |
| Open5GS | Held-out transfer target | A only |

All TrainTicket copies, including RCAEval, Eadro and Nezha, are excluded from
shared fitting, preprocessing and calibration. Protected GAIA/TrainTicketTrace
holdouts remain excluded. The lab stays a frozen compatibility reference;
it does not count as an additional application or provide new labels.

## Healthy support recipes

TrainTicket: 1,800 seconds fitting, 3,600 seconds cutoff calibration, 420 seconds
initial warm-up and 420 seconds between portions within the same acquisition.
If the same recording also supplies evaluation, leave another 420-second purge.
B and C use the same target calibration portion when both are available.

SocialNetwork: one complete healthy acquisition for fitting and a different
complete healthy acquisition for calibration. Take the first 900 usable seconds
after a 420-second warm-up in each. Evaluate each fault acquisition separately;
never concatenate recordings to create rolling windows. Select acquisitions by
declared run ID order before scoring, never by measured detector performance.
Support under these recipes remains conditional: filenames are not certification.

Independent acquisitions need no artificial wall-clock purge between them, but
each keeps its own warm-up. Duplicate hashes, aliases of the same acquisition,
unverified independence, overlapping portions within an acquisition, and mixed
healthy/fault labels are rejected. Later healthy recordings may be used only in
the explicit retrospective mode, labeled **separate healthy acquisition, not
earlier history**. This supports a stored-data method comparison, not a claim
about what was knowable on the original fault date. Earlier-history mode still
requires support ending before evaluation, with a purge for the same acquisition.

## Frozen measurements and recipe

Both Isolation Forest and maximum absolute median/IQR deviation use train-only
median/IQR scaling with declared positive physical floors. Required numeric
columns and their semantic contract must match; missing masks never become
predictors. IF uses 256 trees, max_samples=256, contamination=auto, one worker,
random_state=42. No parameter search in this runner.

Healthy calibration uses a strict `score > threshold` upper order-statistic
cutoff targeting at most 2% exceedances in that sample. Ties are conservative.
Report actual exceedances, sample size and 1/n resolution: 15 rows cannot resolve
a 2% tail. Minimum 12 valid rows for fitting and calibration is an execution
floor, not evidence of adequate generalization. Report low calibration support
below 50 rows. Cap each fit/calibration matrix at 100,000 rows with deterministic
round-robin source/acquisition/entity sampling, and report exclusions.

Two consecutive valid 60-second bins confirm an alert. Missing bins, UNKNOWN,
acquisition changes and label boundaries break continuity. Count an event once
per continuous alarm streak. Bins are available only at their start + 60 seconds.
Fault recall uses confirmation within 300 seconds and a secondary 900 seconds
from documented onset; confirmations require two post-onset bins. Incomplete
follow-up is unavailable, never an assumed miss. Unlabeled recovery is excluded
from healthy denominators. Report valid/total coverage, UNKNOWN, healthy-row
exceedance, false events per scoreable entity-hour (and total healthy exposure),
per-episode delay and Wilson intervals for recall. Keep per-run outcomes for
cluster-aware interpretation; pooled row confidence is not independence proof.

## Review boundary

Implement the runner and validate only with isolated fabricated inputs. Stop for
review before public-data fitting/calibration/scoring. Actual numeric mappings,
healthy labels, acquisition independence, episode clocks and input provenance
still need review. Do not extract Eadro archives or infer its documented seven
TrainTicket hours from the listing. No router, lab access or model promotion.

After real experiments, review whether local fitting adds enough value before
building model-routing infrastructure. Final targets never choose thresholds,
features, recipes or routing preferences.
