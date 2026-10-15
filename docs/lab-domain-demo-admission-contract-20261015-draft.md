# Identity/event và D7 cho demo admission — 15/10/2026

**DRAFT, CHƯA KÝ, CHƯA TRIỂN KHAI.** Phạm vi lượt này là thiết kế dựa trên source,
không sửa Python/tests, chạy suite, đọc candidate thật, lab, scheduler hoặc audit
thật. Không thay điều kiện mở (b) ở trang quyết định D1–D7. Lịch20–21/10 và các
mốc18–19/10 giữ nguyên điều khoản review/bỏ lịch; không cam kết xong code trước đó.

## 1. Ranh giới và source đã đối chiếu

Đây là hợp đồng đề xuất cho một consumer DEMO-ONLY cách ly; không phải route HTTP
mới và không được nới strict scoring/certification. Nguồn đối chiếu trong worktree:

- `chaosgen/ingestion/lab_domain_source.py`: identity Deployment và ownership chain.
- `chaosgen/ingestion/lab_domain_contract.py`: typed source hiện chỉ nhận fixture.
- `chaosgen/evaluation/baseline_attestation.py`: interval reasons, hash chain,
  source/boundary/audit checks; default300s, mutation không tạo healthy window.
- `chaosgen/evaluation/lab_domain_demo.py`: consumer/retry hiện chỉ nhận fixture.
- `chaosgen/ml/lab_domain_frozen_demo.py`: loader chỉ nhận artifact tự dựng.
- `chaosgen/storage/demo_journal.py`: session/attempt/actor/target binding,
  transition chain và immutable two-volume journal; không xác thực actor thật.

Dependencies: source observer, K3s/target/Chaos Mesh, OTel/Prometheus, frozen model,
attestation/audit, primary/backup evidence roots và stop Z của owner. State stores
là evidence mirrors dự kiến, không thêm database/queue. Owner giữ credentials và
raw operational logs. Codex chỉ nhận projection đã khử nhạy cảm theo quyền riêng;
không dùng real-data access để hoàn thiện thiết kế này.

## 2. Quy tắc identity có thể review ngay

| Binding | Quy tắc đề xuất | Phần cần evidence trước admission thật |
| --- | --- | --- |
| Session/attempt | Một session group, chỉ A1/A2; attempt ID không tái sử dụng; registration/code/policy/model/threshold và retry policy đã ghim trước support | Hash bản cuối, chữ ký/approval có hiệu lực và mirrored claim |
| Source | Khớp connect ID, cluster/source fingerprint, source boundary manifest/fingerprint và configuration references qua observations | Nguồn độc lập/effective config/runtime/source trust; hash không tự xác thực origin |
| Entity | Giữ `namespace/Deployment/name/entity_uid` và Pod UID → ReplicaSet UID → Deployment UID; không fallback từ tên sang UID mới | Deployment/Pod/ReplicaSet UID hiện tại và đầy đủ D2 inventory |
| Fault target | Tách khỏi HTTP symptom frontend; target thiết kế vẫn recommendationservice trên worker .211, đúng pod/container/node/quota/cgroup đã đăng ký | Placement, container ID, helper PID/process group/cgroup và quota thực; không điền UID suy đoán |
| Actor | Opaque actor ID theo allowlist đã đăng ký; giữ format bounded của journal; có bằng chứng actor/authority riêng | Phương thức xác thực signer/operator và approval/freeze release đúng scope; boolean/hash không thay authentication |
| Artifact/output | Candidate/code closure/dependency versions/output roots bất biến; đọc/load đúng bytes đã kiểm sau admission và claim | Binary pins, loader adapter thật, mirror/backup independence và quyền load riêng |

Quy tắc so sánh/chống substitution không phụ thuộc phép đo D1/D2. Giá trị UID,
inventory, clocks, buckets, config và trust binding thật vẫn phụ thuộc evidence;
thiếu bất kỳ binding bắt buộc nào thì deny, không lấy từ surviving response.
Giữ policy qua A2 theo D5; runtime identity thay đổi không được sửa registration
hồi tố. Nếu không khớp identity đã đăng ký thì dừng/review, không tự cấp A2.

## 3. Event contract đề xuất, không phải schema đã implement

Projection event phải đóng, bounded và không chứa command, credential hoặc raw log.
Phải bind session/attempt, registration hash, target hash, actor, timestamp, sequence,
event kind và evidence reference; có chain/ancestry và proof of completeness cho
audit interval. Fault CR UID chỉ bind sau receipt xác minh; thiếu/ACK mơ hồ giữ
UNKNOWN, không suy ra chưa dispatch để retry. Không fabricated receipt/UID.

Mapping giữa audit mutation events và journal phases phải được ghim/versioned trước
support: journal phase không tự bằng một fault event, count không thay actor/target,
và không đếm một action hai lần qua hai nguồn. Mapping/actor trust adapter thật
chưa tồn tại trong consumer hiện tại; chưa có cơ chế chứng minh đầy đủ thì deny.

- Healthy pre-support: không có mutation ngoài envelope đã đăng ký; health/source
  phải đạt độc lập theo policy, không suy CLEAN từ absence của event projection.
- Fault: chỉ event kind/actor/target/time đã đăng ký và khớp state transition mới
  được nhận là expected fault. Không cho wildcard actor/target hoặc miễn mọi event
  chỉ vì nó thuộc `MUTATING_EVENTS`. Event expected vẫn không phải CLEAN.
- Cleanup/recovery: cleanup phải đúng owned identity, đúng authority/stop Z riêng;
  giữ đầy đủ receipt và health/recovery evidence. Từ `cleanup_confirmed` tới
  `complete` vẫn theo journal hiện có, không coi CR absent là helper đã dừng.
- Unknown kind/actor/target, ngoài registered scope, projection thiếu/count không
  đối chiếu được hoặc audit gap: chặn admission; giữ evidence, không sửa history.
  Owned cleanup khi cần vẫn theo quyền vận hành riêng, không phụ thuộc scorer.

## 4. D7 trong admission, tách continuity khỏi CLEAN

Giữ công thức đã chốt trên trang quyết định:
`coverage_start = min(healthy_support_start, min(request.support_start for request in plan_requests(registration)))`;
`coverage_end = max(recovery_end, registration.support_end)`.
Bao toàn660s pre-support/recovery và implicit support, không trừ660s lần nữa khi
boundary đã gồm nó. Envelope lịch không thay kết quả planner thật.

1. Kiểm observations và ancestry, timestamp hữu hạn/tăng nghiêm, source/identity,
   boundary, content hashes và audit watermark/complete event delta. Source guard
   không được bỏ vì interval có expected fault.
2. Kiểm mọi cặp kề nhau có interval chạm support, bao cả hai boundaries. Gap thực
   **≤240s**; thiếu observation bao đầu/cuối hoặc gap>240s chạm support đều deny.
   Không kết luận từ LastTaskResult0, union `audit_coverage`, số lần chạy hoặc
   một cặp BEFORE/AFTER metadata. Không fill/backfill để nối khoảng trống.
3. Continuity/source/audit integrity là một kết quả riêng; health/expected event
   theo từng phase là kết quả khác. Không trả `healthy_windows` cho fault chỉ vì
   event được cho phép. Recovery đạt và baseline lịch sử CLEAN đều kiểm riêng.
4. Admission demo chỉ có thể nhận expected fault đã bind sau structural checks;
   không xóa reason `chaos_or_operator_event` để biến baseline reconciler thành
   demo admission. Giữ baseline default300s và semantics strict hiện có; truyền
   policy240s riêng cho phiên demo khi code được phép triển khai.
5. Nếu giữ A2 thì continuity theo lựa chọn thiết kế bao cả khoảng giữa attempts;
   A1 valid khóa A2. Hạn task23/10 không tự mở rộng support hay registration.

## 5. Acceptance phải viết bằng fixture sau quyền triển khai

Tất cả case dưới đây **CHƯA CHẠY/CHƯA IMPLEMENT TRONG LƯỢT NÀY**, không kế thừa
pass của scorer(c). Synthetic actor/source/artifact tự dựng; không đọc audit thật.

| ID | Fixture / expected result | Owner triển khai/retest |
| --- | --- | --- |
| ID-01 | Đúng tuple source/entity/actor/target và pins → qua identity check, chưa cấp capture/score | Codex sau quyền offline riêng |
| ID-02 | Đổi UID, source, actor, registration hoặc target dù tên giống → deny | Codex |
| EV-01 | Expected fault đúng tuple và phase → không bị chặn chỉ vì mutation, nhưng không CLEAN | Codex |
| EV-02 | Unknown/wrong/out-of-window event, thiếu mapping/completeness hoặc ACK mơ hồ → deny/no retry | Codex |
| D7-01 | Gap240s bao đủ boundaries, hashes/chain/source/audit hợp lệ → continuity đạt | Codex |
| D7-02 | Gap>240s, gồm240.001s/300s/360s, chạm support → deny | Codex |
| D7-03 | Union audit coverage đầy nhưng một interval invalid, thiếu endpoint, chain/source/boundary drift → deny | Codex |
| D7-04 | Mutation expected không che health/source/audit failure; strict baseline vẫn từ chối CLEAN | Codex |
| B-01 | Thiếu D1/D2, typed live proof/authentication hoặc signature binding → deny, không dispatch/load | Codex |
| B-02 | Synthetic approval/artifact không được dùng làm quyền load candidate thật; invalid/empty không load | Codex |
| RET-01 | A1 valid khóa A2; cause unknown/score claim/unsafe cleanup/A2 invalid không mở retry | Codex |

Sau thay đổi code cần negative cases và full synthetic gate mới theo receipt/code
closure tương ứng. Gate1681 tests tại190acb8 chỉ là evidence của code cũ, không
chứng minh admission đề xuất hoặc live/Linux correctness.

## 6. Thứ tự triển khai và phần vẫn chờ

1. Review/chốt các quy tắc identity/event và D7 ở đây, gồm mapping/authentication
   contract. Đây là công việc thiết kế có thể làm trước phép đo.
2. Chỉ sau quyền offline riêng: triển khai pure validators và fixture acceptance;
   deny mọi live input còn thiếu binding. Không bỏ fixture guard hiện có để
   shortcut qua adapter thật. D1/D2 thiếu vẫn phải deny trong mọi fixture thiếu.
3. Đóng D1/D2 và typed source/runtime/trust evidence, chữ ký gắn hash/code; hoàn
   thiện live source/model adapter theo phạm vi code được duyệt. Code skeleton
   hoặc passing pure validator không tự mở capture/load/scoring.
4. Owner giữ scheduler/backup/containment/stop Z/browser acceptance/named freeze
   release và preflight; A1/A2 chỉ theo quyền phiên riêng sau gates. Lịch19/10 là
   mốc quyết định, không là cam kết bỏ gate để chạy đúng ngày.

Typed-source adapter thiếu được xác nhận tại `lab_domain_contract.validate_profile`;
real signature verification và model adapter cũng chưa có trong consumer. Vì vậy
không gọi phần việc còn lại chỉ là phép đo/chữ ký. Identity tuple/rule có thể chốt
trước, nhưng một registration thật hoàn chỉnh không độc lập với D1/D2/runtime.

## 7. Hypothesis, blast radius và rollback

Hypothesis: sai actor/UID, source/audit discontinuity hoặc gap>240s không thể tạo
score claim/load; expected fault đúng registration không trở thành CLEAN và không
nới strict certification. Case fixture ở trên là kế hoạch xác minh, chưa có kết quả.

Blast radius hiện tại chỉ docs local, không tài nguyên/chi phí mới. Khi partition,
deny dispatch/load tiếp và giữ uncertainty/evidence; không auto retry. Owned fault
cleanup do owner theo Z riêng, không phụ thuộc journal ACK/UI/ML và chưa có bound
<60s hay self-expiry600s đã đo. Rollback của tài liệu là ngừng dùng draft hoặc
revert đúng hunk docs, giữ source/evidence; không reset checkout, xóa mirrors hay
can thiệp task/cluster. Không có đo thời gian rollback trong lượt này.
