# Can unknown units feed a shared model?

Knowing gauge versus counter alone is insufficient for this project's existing
shared-model contract. Meaning is essential; numerical scale must also be made
compatible by a verified conversion or a separately defined relative profile.
No admission gate is relaxed by this review.

## Why median/IQR does not automatically solve the current transfer case

The current comparison fits one source-derived center/denominator and freezes
them for target inference. Experiment B only changes the cutoff. Its transform
is `(target_value - source_median) / source_IQR` (subject to the floor).
A unit change applied only to the target is not cancelled by source statistics.
For example, source healthy values 1, 2, 3 have median 2 and IQR 1. The normal
value 2 maps to zero. Its equivalent value `2 * 2**30` under a different unit
maps to `2 * 2**30 - 2` with the same frozen source scaler.

The [scikit-learn 1.8 scaler documentation](https://scikit-learn.org/1.8/modules/generated/sklearn.preprocessing.RobustScaler.html)
describes fitting feature statistics on training samples and retaining them
for later transforms. Our implementation uses explicit NumPy median/IQR and
floors in `fit_detector`, not a RobustScaler instance; the same frozen-statistics
distinction applies.

For positive constant gain `a`, per-system normalization would instead give
`(a*x - a*median) / (a*IQR) = (x - median) / IQR`. This is an algebraic property,
not evidence that the Eadro exports differ only by a constant. It requires the
baseline statistics to be transformed/fitted in that same system's scale and
zero/tiny-IQR floors to behave consistently. Fixed absolute epsilon floors can
break exact scale invariance. This alternative needs target healthy support;
it is not the existing A transfer experiment with no target baseline.

## What still needs verification

| Question | Why it matters |
| --- | --- |
| What quantity is exported? | A memory fraction, working-set size and allocated memory are different even when all are gauges |
| Gauge, cumulative counter, precomputed rate or quantile? | Counter resets, rate differentiation and quantile aggregation require different treatment |
| Export/query formula and denominators? | CPU percentage of one core versus a host, normalized memory, and pre-scaled network series cannot be equated by a name |
| Sampling and aggregation? | Stored one-second rows may contain repeated scrape values; mean, sum, rate interval and smoothing change the signal |
| Scope and inventory? | Per-container, per-service and host totals describe different entities; deployment copies are not interchangeable |
| Numerical compatibility? | Either establish a common scale/conversion or version and validate a dimensionless baseline-relative representation |
| Healthy support and transfer evidence? | Fit baselines only on allowed healthy support; test genuinely held-out applications/acquisitions and drift |

If meanings match and every dataset normalizes against its own separately
declared healthy baseline, exact physical unit names may be unnecessary for
some deviation-only features. A new relative contract could make that a useful
shared-model experiment. It must define baseline scope, cold-start behavior,
zero-IQR handling and immutable versions, and be evaluated separately.

Capacity features still require a verified capacity denominator. No scaling
argument establishes headroom or a physical limit. Eadro's unknown exporter
formulas therefore remain local-only in the current lane; gauge/counter
verification by itself does not unblock A/B. This review proposes a possible
future experiment, not a preprocessing change or a claim of transferability.
