# Diagram checks

Archify architecture diagrams, source revision `bf4a2f506c824f43cc595ee43427c15b4ca050a4`. No application runtime was contacted.

| Diagram | Artifact checks | Desktop containment / visual review | Correction rounds |
|---|---|---|---|
| [01-routes](01-routes.html) | 9/9 showcase; 0 errors, 0 warnings | Failed: vertical page overflow at all four desktop sizes; readable scrolling map retained. | 2 |
| [02-components](02-components.html) | 9/9 showcase; 0 errors, 0 warnings | Passed: all four sizes; light/dark screenshots inspected. | 1 |
| [03-data-flow](03-data-flow.html) | 9/9 showcase; 0 errors, 0 warnings | Passed: all four sizes; light/dark screenshots inspected. | 0 |
| [04-proposed-main-flow](04-proposed-main-flow.html) | 9/9 showcase; 0 errors, 0 warnings | Passed: all four sizes; light/dark screenshots inspected. | 0 |

Sizes: 1440×900, 1600×1000, 1920×1080, 2048×1320. Structural artifact acceptance and desktop containment are separate checks.

The route map is the exact last-good delivered specification/artifact. Two focused compact-layout repairs did not pass the full gates; neither rejected candidate is delivered. Its `visual_review: failed` reflects vertical overflow, not a claim that the topology is invalid. The other three have `visual_review: passed`.

Delivery receipts bind both editable JSON and HTML with SHA-256 and byte counts. Automated visual receipts say `visualReview: pending`; the visual-review judgments above come from direct image inspection. Viewer interaction/export behavior was not manually exercised.

Generated screenshot/contact-sheet evidence is retained locally outside the branch; it is not application or lab evidence.
