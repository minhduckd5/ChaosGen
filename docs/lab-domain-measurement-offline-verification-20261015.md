# D1/D2 tooling offline — verification, 15/10/2026

Code commit **`b4d9a450d4558541009207648afb1fc3aa56cb60`**. Đã hoàn tất phần
chuẩn bị local của measurement plan: source map, schema/validator, request budget
planner, pinned-input CLI, per-series clock diagnostics, synthetic acceptance và
owner handoff. Không có phép đo D1/D2 hoặc accepted bounds/inventory thực.

| Phần | Đã làm / bằng chứng |
| --- | --- |
| Source map | Đối chiếu metadata policy/source/bundle/quality, ghi giới hạn và downstream dependencies trong owner handoff |
| Independent inventory contract |15 roles, type/temporality, source/clock/epoch selectors, witness refs, finite/+Inf buckets, status absence rules |
| Request planning | Exact GET query_range, bounded post-holdout window/support, integer grid, budgets, timeout, zero retries/redirects; không dispatch |
| Projection/review | Pinned bounded JSON, reject duplicate/nonfinite input; per-series age/gap, missing/reset/epoch/future/drift/partial failures; không tự chọn bounds |
| CLI/examples | `-I -S` stdlib startup qua; output deterministic; synthetic plan48 GET/144 rows/cap48MiB; negative example BLOCKED vì partial response |
| Acceptance |93 cases mới; full repository gate mới qua; không đổi371/373 source pins cũ, fixture guard, strict scoring hoặc coverage gate |
| Owner handoff | Có thứ tự, schema, đầu ra/acceptance, custody decision, browser/backup và readiness còn thiếu |

Full gate trên Windows, Python3.12.5, unchanged70% whole-package threshold:

- **1876 passed,5 skipped,0 failed/errors**,1881 collected;528.74s.
- `full_gate_passed=true`; coverage **74.51018579830951% toàn chaosgen**.
- Module mới `lab_domain_measurement.py`: **97.5%** (234/240 statements).
  Đây là denominator riêng, không dùng package coverage thay module coverage.
- **376 source pins** khớp code đang báo cáo, **373 pins trước đó giữ nguyên**;
  chỉ thêm module, CLI và test file. Không thêm dependency/production integration.
-5 skips giữ giới hạn cũ: service/process/network integration, real export,
  Helm unavailable/unverified và2 POSIX permission cases trên Windows.62 warnings
  có sẵn trong full run; không diễn giải chúng thành Linux/runtime proof.

Receipt gốc:
`scratch/repo-synthetic-3ejbhl3v/verification.json`
SHA256 `8f205beb9afbffc0ddfed8799c5a5f28258c05422dfd51be71024d63626d1e3d`.
Coverage/JUnit/output/gate-config được giữ cùng run; summary có hash/refs tại
[verification JSON](evidence/lab-domain-measurement-offline-verification-20261015.json).

Diagnostics được giữ: `tbi633qn`84 cases, `h2gkvgcy`91 và `nn2la29r`93; tất cả
0 failed/errors. Chúng chạy subsets nên exit1 vì whole-package coverage dưới70%,
không phải full gates. Hai lượt đầu là intermediate source/CLI revisions; chỉ
full receipt cuối chứng minh code commit nêu trên. Lượt đầu chạy CLI `-I -S`
phát hiện eager package import đòi HTTP dependency; đã sửa CLI load trực tiếp
module stdlib và retest, không sửa package init hoặc thêm dependency.

Node static Advisor harness cũng qua, zero network dispatch; receipt
`scratch/measurement-static-ui-check.txt`. Đây là synthetic DOM/state evidence,
không visual/keyboard/download browser acceptance.

Ví dụ bàn giao:
[manifest synthetic](evidence/lab-domain-measurement-synthetic-manifest-20261015.json)
và [projection synthetic bị chặn](evidence/lab-domain-measurement-blocked-synthetic-projection-20261015.json).
Mọi metric/label/hash/timestamp trong ví dụ đều tự dựng. Projection cố ý có một
partial response; CLI trả exit2/BLOCKED, accepted D1/D2/execution đều false.
Không đổi provenance để biến ví dụ này thành bằng chứng thật.

Giới hạn: chưa có numeric transport hoặc raw-response projector, authenticated
source/owner, independent real inventory/clocks, accepted family bounds, real
signer/loader/adapters, Linux containment hoặc browser/backup receipt. Review
JSON không chứng minh reported rows/bytes/sample ánh xạ trung thực endpoint;
owner giữ và review nguồn/projector/provenance thực. Report không cấp CLEAN,
chữ ký Ed25519, capture/load/score/fault authority, A1 hoặc scheduler coverage.
Hướng dẫn owner chi tiết ở [handoff](lab-domain-owner-handoff-20261015.md).

Hypothesis fixture đã qua: missing/stale/reset/drift không tự nâng thành accepted
D1/D2; source age trong preregistered support được thống kê, không nhầm với
out-of-support. Blast radius chỉ source/docs/artifacts synthetic worktree.
Rollback là ngừng dùng CLI/revert commit local và giữ receipts; không thay state
lab/TSDB/scheduler, không tuyên bố rollback live hoặc stop Z dưới60s đã đo.
