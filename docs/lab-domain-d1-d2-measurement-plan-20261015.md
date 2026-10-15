# D1/D2 — kế hoạch đo và đầu ra, 15/10/2026

**PLAN, CHƯA ĐO.** Owner cấp full access trong project cho Codex; source/docs/
tooling/test cục bộ và code adapter trong repo không còn chờ duyệt riêng từng
sửa đổi. Bản này chuẩn bị việc đo, không ghi nhận một request lab đã thực hiện,
không ký amendment hay tạo quyền capture/load/score/fault từ kết quả fixture.

**Tiến độ local:** code `b4d9a45` đã triển khai pure inventory/witness validator,
request budget planner, pinned JSON parser, per-series clock analyzer và CLI
offline;93 synthetic cases mới, full gate **1876 passed,5 skipped,0 failed/errors**,
**74.51018579830951% toàn package**, full_gate_passed=true. Receipt tại
[verification](lab-domain-measurement-offline-verification-20261015.md). Không transport
numeric/projector raw response, không có phép đo D1/D2 thật. Chi tiết schema,
trình tự và trách nhiệm owner tại
[owner handoff](lab-domain-owner-handoff-20261015.md).

**Bổ sung code `88333f2`:** projector offline đã có, tự parse exact saved numeric
response bytes và tính projection/accounting thay JSON tự khai. Chưa transport
đọc lab, chưa source authentication. Evidence hiện hành tại
[projector readiness](lab-domain-projector-readiness-20261015.md); gate1876 phía
trên là lịch sử của bản tooling trước projector.

## Ai làm và khi nào

| Việc | Trách nhiệm | Cửa sổ đề xuất, Asia/Saigon |
| --- | --- | --- |
| Chuẩn bị source map, request plan, projection schema, acceptance và tools cục bộ | Codex | Tooling offline đã implement/test15/10; plan thực cần inventory độc lập của owner, chưa thu số |
| Xác nhận nguồn/identity/data provenance và khả năng đo | Owner trực tiếp, là người vận hành lab | Đề xuất16/10 13:30; chưa xác nhận availability hoặc tạo lịch/task |
| D2 inventory/config/type/bucket witness | Owner vận hành nguồn; Codex đối chiếu projection/hash | Đề xuất16/10 14:00–15:00, chỉ khi nguồn/provenance và bounded plan đã khép |
| D1 resource/pipeline clock observation | Owner vận hành nguồn; Codex phân tích aggregate/projection đã khử nhạy cảm | Đề xuất16/10 15:00–16:10: tối đa60 phút mẫu,10 phút đóng receipt; chỉ sau D2 và source clocks đủ |

Đây là ứng viên thời gian đo, không phải A1/A2 hay cam kết có kết quả ngày16/10.
Nếu thiếu nguồn clock/inventory độc lập, tooling chưa đủ hoặc owner không sẵn sàng,
giữ BLOCKED và chọn lại cửa sổ đo trước thu; không chuyển dữ liệu A1 thành phép
đo/tuning D1/D2. Các slot A1/A2 cũ20–21/10 vẫn đã rút.

## Nguồn và ranh giới

Các authorities được pin trong source `lab_domain_read_policy.py` là Prometheus
`http://10.50.1.220:9090`, Loki `http://10.50.1.220:3100`, Kubernetes API
`https://10.50.1.210:6443`; đây là cấu hình code, chưa xác minh runtime hiện tại.
Loki không cần cho D1/D2 mặc định. Target thiết kế là recommendationservice trên
worker .211; HTTP symptom frontend là identity khác, không alias hai entity.

D2 dùng named Kubernetes objects/owner UID chain, source instrumentation/config
độc lập và metadata image/effective config/type. Prometheus `/series` chỉ đối chiếu
series hiện hữu, không tự làm expected inventory hoặc bucket list hoàn chỉnh.
D1 cần numeric aggregate và source clock/epoch theo role: metadata-only runtime
hiện có không tự cấp hoặc thực hiện đường thu này. Bounded request plan mới phải
được review theo nguồn thực, không mở wildcard/list/watch/raw logs/config/secrets.
Credentials, private keys, customer/business records và raw sensitive logs không
là đầu vào AI; owner giữ nguồn thô, cung cấp projection/aggregate phù hợp policy.

## Thu gì, tạo gì, điều kiện khép

| Gate | Input độc lập cần có | Deliverable và acceptance |
| --- | --- | --- |
| D2 entity/source inventory | Namespace/Deployment/ReplicaSet/Pod/container/node UID chain, labels, endpoint, source fingerprint; runtime/config refs | `inventory` đóng theo role với labels/type/temporality/clock_labels/epoch_labels theo `lab_domain_quality.validate_policy`; không suy từ surviving response; owner pin trước numeric capture |
| D2 HTTP buckets/status | Instrumentation hoặc effective config/type witness độc lập cho finite buckets và+Inf, status admission/absence semantics | Bucket/status inventory cuối cùng, witness refs/hash; absence chỉ zero khi có completeness witness. Không buộc200/302/500 xuất hiện mọi slot từ danh sách ứng viên cũ |
| D1 resource clocks | Original source timestamp và epoch/restart identity cho CPU/memory/capacity tương ứng; host clock/timezone/skew provenance | Aggregate age/gap distribution, sample count/window, missing/nonfinite/reset/future-clock cases; đề xuất bound riêng có căn cứ. Không lấy Prometheus evaluation time thay source clock |
| D1 pipeline clocks/semantics | Exact endpoint/label inventory, source type/temporality/clock/epoch cho up/refuse/export-failures; exact-version semantics | Bounds/pairing và completeness report độc lập resource/HTTP; phân biệt counter/refusal/export failure. Typed pipeline_drop là configured filtering absence, không numeric0 hoặc end-to-end loss-free |

Mục tiêu thiết kế lấy cadence60s trong tối đa60 phút, ghi số mẫu thật từng series;
đây không phải lời hứa có60 samples đầy đủ hoặc bằng chứng worst-case toàn thời
gian. Chọn age/gap bounds chỉ sau review clock provenance, jitter, restart/missing
và giới hạn quan sát; không gán sẵn60s HTTP cho resource/pipeline. Nếu không có
source clock/epoch độc lập thì gate vẫn BLOCKED, không fabricate value/zero/fill.

Trước GET số: pin inventory/catalogue/queries/window/support/source/code refs;
tính số requests/rows/bytes từ cardinality đã xác nhận và dùng budgets/timeouts
đã review. Vượt budget, partial response, source drift, clock không tin được,
restart/reset hoặc lỗi authority → stop, giữ sanitized failure receipt; không
auto retry/đổi query/bounds sau thu. Không fault injection hoặc workload thật mới.

## Receipt, review và bước sau

Owner giữ source/config/audit thô theo quy trình riêng. Handoff được phép gồm
projected identity/type/inventory, bucket/status witness, aggregate clock summary,
observed_at/window/sample counts, exact request/code refs, failure/limitations và
SHA256 manifests. Source hash không tự chứng minh origin/effective loaded config.
Codex kiểm consistency/format và đề xuất policy/code; owner chốt accepted evidence.

Output D1/D2 chưa tồn tại trong lượt lập plan, chưa có measurement receipt hoặc
accepted bounds/inventory mới. Policy hiện có dùng bounds global; nếu evidence
yêu cầu per-family bounds thì cần chỉnh contract/validator cục bộ có tests trước
tích hợp, không gộp ngầm resource/pipeline vào HTTP bound.

Sau D1/D2 và kế hoạch implementation/acceptance đủ tin cậy mới lập A1/A2 future
windows, rồi tính lại attestation end/Duration/buffer. Private-key custody/provider,
binary trust/load admission, Linux containment, stop Z, backup/browser acceptance,
chữ ký cuối và named freeze release giữ trạng thái theo evidence riêng. Full
project access mở việc làm trong repo, không biến các evidence còn thiếu thành đạt.

Blast radius kế hoạch/tooling: source/docs và fixtures local; không endpoint dispatch, scheduler, key,
candidate hoặc hạ tầng bị đổi. Hypothesis cần verify: inventory độc lập và original
source clocks phát hiện missing/stale/reset mà surviving response có thể che.
Chưa có runtime test cho hypothesis này. Rollback là bỏ/chỉnh window/request plan
chưa dùng, giữ failure/evidence; không reset project/TSDB hoặc suy cleanup<60s.
