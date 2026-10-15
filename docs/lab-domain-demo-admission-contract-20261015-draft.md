# Identity/event và D7 cho demo admission — 15/10/2026

**Quyền mới sau scope fixture:** owner đã cấp full access trong project, gồm
source/docs/tooling/test và code adapter cục bộ; không còn chờ duyệt riêng từng
sửa đổi repo. Xem cập nhật quyền và measurement plan ở trang quyết định. Các
kết quả verifier/source/runtime thật và readiness vẫn phải được kiểm chứng;
không hồi tố scope grant mới thành evidence của những lượt fixture đã chạy.

**DRAFT CHO LIVE, CHƯA KÝ.** Owner đã duyệt riêng15/10 pure validators và synthetic
tests bằng fixture tự dựng, verifier giả qua interface, không dependency mới.
Implementation riêng tại `chaosgen/evaluation/lab_domain_admission.py` và
`tests/test_lab_domain_admission.py`; không nối consumer/live adapter, đọc candidate
thật, lab, scheduler hoặc audit thật. Giữ fixture guard và strict semantics.
Code/docs commit riêng, full gate/receipt mới bắt buộc. Không đổi gate(b)/A1.
Private-key storage chốt trước signer/verifier thật, chưa tạo/đọc key. Sau review
readiness15/10, lịch thiết kế20–21/10 và các mốc18–19/10 đã rút; chưa chọn ngày
thay thế. Đích23/10 chỉ còn tham chiếu lịch sử, không candidate scheduler hiện hành.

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
- `chaosgen/storage/audit.py`: AuditEvent v1 có actor/run/event ID, không có full
  target UID; actor resolution từ tên cấu hình không phải authentication.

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
Thiết kế mapping/signature đã được chọn tại mục8, không còn để lựa chọn ngầm.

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
   **≤240s**, dung sai **0s**; thiếu observation bao đầu/cuối hoặc gap>240s chạm support đều deny.
   Không kết luận từ LastTaskResult0, union `audit_coverage`, số lần chạy hoặc
   một cặp BEFORE/AFTER metadata. Không fill/backfill để nối khoảng trống.
3. Continuity/source/audit integrity là một kết quả riêng; health/expected event
   theo từng phase là kết quả khác. Không trả `healthy_windows` cho fault chỉ vì
   event được cho phép. Recovery đạt và baseline lịch sử CLEAN đều kiểm riêng.
4. Admission demo chỉ có thể nhận expected fault đã bind sau structural checks;
   không xóa reason `chaos_or_operator_event` để biến baseline reconciler thành
   demo admission. Giữ baseline default300s và semantics strict hiện có; truyền
   policy240s riêng cho phiên demo khi code được phép triển khai.
5. Chọn continuity **riêng từng attempt**, thay yêu cầu xuyên khoảng giữa attempts
   của draft trước. Gap hoàn toàn ngoài hai supports không tự chặn A2, nhưng
   không được dùng làm CLEAN/numeric support. Mỗi support phải có observations
   bao cả boundaries và mọi cặp kề nhau chạm support đều phải có gap≤240s.
6. A2 cần fresh BEFORE, source/entity/boundary đúng pins, A1 cleanup/recovery và
   complete signed event projection/audit ancestry từ A1 terminal tới BEFORE A2.
   Thiếu handoff hoặc sai identity vẫn deny; không reset trust chỉ vì mở window
   mới. A1 valid vẫn khóa A2; các điều kiện D5 khác giữ nguyên.

D7 projection dùng integer epoch microseconds, threshold đúng240000000us.
240s đạt riêng gap check;240.001s (240001000us) deny. Không dùng float isclose,
epsilon0.001s hoặc làm tròn vào bound. Source adapter phải chuyển lossless hoặc
reject precision không hỗ trợ. D3 tolerance0.001s không áp dụng cho D7; source
timestamp/baseline API hiện có không bị thay trong lượt thiết kế.

Fixture validator dùng interval nửa mở `[previous.timestamp_us,current.timestamp_us)`:
chỉ kiểm gap limit khi interval có phần giao dương với support. Cặp kết thúc đúng
support_start nằm ngoài support; observation tại support_start có thể mở cặp tiếp
theo. Cặp bắt đầu trước support_start nhưng kết thúc sau nó vẫn chạm support và
phải đạt240s. Luôn cần observations bao cả hai boundaries, không dùng quy ước này
để bỏ fresh BEFORE hoặc audit handoff. Handoff A2 ghim BEFORE record hash cùng
audit head hash; audit_end_us phải đúng BEFORE timestamp và malformed delta bằng0.

## 5. Acceptance phải viết bằng fixture sau quyền triển khai

Các case dưới đây được map vào pure fixture tests theo scope15/10; full gate và
receipt/code binding mới quyết định pass, không kế thừa scorer(c). AUTH-01 chỉ
kiểm nhánh verifier giả; cryptographic verification chưa implement/test. Mọi
actor/source/artifact tự dựng, không đọc audit thật. Live claims vẫn blocked.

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
| MAP-01 | Sai mapping version/hash/projector, duplicate/missing event refs hoặc join chỉ theo timestamp/infer UID từ tên → deny | Codex |
| AUTH-01 | Generated-key signature đúng anchor/domain/payload → qua signature check; sai key/domain/payload/signature hoặc expired/rebound approval → deny | Codex sau review provider; mock không là crypto proof |
| D7-05 | Gap hoàn toàn ngoài supports không tự chặn A2; gap chạm support, thiếu fresh BEFORE hoặc audit handoff → deny | Codex |
| D7-06 | Integer240000000us đạt;240001000us deny; noninteger/bool/nonfinite/precision-loss reject, không kế thừa D3 epsilon | Codex |

Sau thay đổi code cần negative cases và full synthetic gate mới theo receipt/code
closure tương ứng. Gate1681 tests tại190acb8 chỉ là evidence của code cũ, không
chứng minh admission đề xuất hoặc live/Linux correctness.

## 6. Thứ tự triển khai và phần vẫn chờ

1. Lựa chọn thiết kế đã ghi ở mục4/8: mapping versioned owner-operated, owner
   signature, continuity từng attempt và zero tolerance. Chưa thay chữ ký owner.
2. Quyền offline riêng đã có15/10: triển khai pure validators và fixture acceptance;
   deny mọi live input còn thiếu binding. Không bỏ fixture guard hiện có để
   shortcut qua adapter thật. D1/D2 thiếu vẫn phải deny trong mọi fixture thiếu.
3. Đóng D1/D2 và typed source/runtime/trust evidence, chữ ký gắn hash/code; hoàn
   thiện live source/model adapter theo phạm vi code được duyệt. Code skeleton
   hoặc passing pure validator không tự mở capture/load/scoring.
4. Owner giữ scheduler/backup/containment/stop Z/browser acceptance/named freeze
   release và preflight; A1/A2 chỉ theo quyền phiên riêng sau gates. Mốc19/10 của
   lịch cũ đã rút; go/no-go mới chọn trước future window sau readiness review.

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

## 8. Ba lựa chọn thiết kế sau review15/10 — chưa ký/thực thi

### 8.1. Event map v1, projector cố định do owner vận hành

Chọn design ID `lab-domain-demo-event-map/1`. Document mapping đóng gồm schema,
audit schema_version1, journal schema `demo-local-journal/1`, rules và projector
code closure. Registration được ký ghim mapping hash trước earliest support;
khác version/rules/code thì deny, không runtime migration. Codex viết projector
sau quyền offline riêng; owner review/vận hành tại chỗ trên audit/journal thật
theo scope riêng. AI không đọc raw log hoặc chạy projector trên real data.
Không LLM/fuzzy matching. Owner review và ký projection allowlist trước handoff.

| AuditEvent.event_type | Mapping/corroboration | Không được suy ra |
| --- | --- | --- |
| `approved` | Permission reference cho `intent`, đúng actor/run/signed registration; có thể được tạo trước support | Không là dispatch/effect hoặc chữ ký thay thế |
| `inject_started` | Action ref cho `dispatch_started` | Không chứng minh helper/cgroup/effect |
| `inject_finished` | Execution-result ref sau dispatch, đúng action/outcome | Không là cleanup/recovery proof |
| `rollback` | Cleanup-action ref cho `cleanup_requested` | Không là helper đã dừng |
| `ssh_host_action` | Chỉ stop Z action/actor/target đã đăng ký chính xác, gắn `cleanup_requested` và independent receipt | Không miễn mọi SSH action cùng actor |
| `hatch_used`, `orphan_sweep` | Unexpected intervention: deny admission, giữ evidence | Không ngăn owner cleanup khẩn cấp theo quyền riêng; không cho retry |
| `queued`, `rejected`, `llm_resolve` | Known non-fault metadata, giữ trong scoped completeness accounting | Không tạo quyền dispatch/load/score |

Không ép mapping1:1: `effect_confirmed` cần owned-effect receipt,
`cleanup_confirmed` cần owned-stop receipt, `complete` cần recovery/health receipt.
`receipt_uncertain` giữ UNKNOWN/no retry; `aborted` trước dispatch không là complete.

Projected action có action ID, source event IDs, journal sequence/hash refs để
join chính xác. Một event ID chỉ xuất hiện một lần mỗi nguồn; action được hai
nguồn corroborate chỉ tính một mutation. Không join chỉ theo timestamp. AuditEvent
v1 thiếu target UID hoặc run ID phải có receipt binding độc lập được ký, không
suy từ experiment_name/namespace/tên gần giống. Thiếu binding thì deny.
Projection ghim source head/prefix/byte counts/record counts và đầy đủ scoped
event refs; không chỉ mutation count. Event bị bỏ không accounting thì deny.
Mapping không phát hiện chắc chắn action chưa từng được ghi ở bất kỳ nguồn nào;
không gọi projection có chữ ký là universal detector hoặc source authentication.

### 8.2. Detached Ed25519 owner signature, actor là alias được cấp quyền

Chọn owner signature trên registration cuối; actor ID chỉ là alias được owner
ủy quyền trong payload. Không thêm account/OAuth cho demo một owner. Owner giữ
private key ngoài repo/AI; Codex không tạo/đọc/xuất/ký bằng key thật. Public key32
bytes/fingerprint SHA256 được owner pin qua kênh review độc lập với payload.
Không nhận key tự khai trong registration như trust anchor hoặc TOFU tự động.

Payload là exact canonical JSON bytes theo `lab_domain_bundle.canonical`, closed
keys, reject duplicate/nonfinite JSON; kiểm canonical bytes và hash trước dùng.
Registration bind session/attempt policy, actor/action/target allowlist,
   source/code/model/query/mapping hashes, output roots, validity và support windows.
Envelope đề xuất `lab-domain-owner-signature/1` đóng với fields `schema`, `purpose`,
`key_id`, `payload_sha256`, `signature_hex`; key_id là pinned key fingerprint,
signature_hex là128 ký tự hex lowercase (64 bytes). Thiếu anchor/verifier thì deny.

Signed message cho registration là ASCII `ChaosGen DEMO registration v1`, byte
NUL, rồi32 payload digest bytes. Event projection dùng domain ASCII riêng
`ChaosGen DEMO event projection v1`, byte NUL, rồi32 projection digest bytes.
`purpose` chỉ nhận `registration`/`event_projection` đúng domain. Không reuse
signature giữa purposes; không dùng boolean hoặc mock làm chữ ký thật.

Owner ký thêm projection sau review để bind actor/action receipts với registration
hash. Chữ ký chứng minh owner attested payload, không chứng minh actor alias là
OS account đã thực thi, raw source trung thực, thời gian trusted bên thứ ba hay
key chưa lộ. Runtime/source trust/H1–H5 vẫn riêng. A2 cần signed decision và
registration mới trước support A2, link A1 terminal, giữ frozen group policy.

Implementation phải dùng Ed25519 library đã review/pin; không tự viết crypto
hoặc tải dependencies trong phạm vi này. Project chưa khai báo Ed25519 provider
trực tiếp; provider/version và generated-key verifier tests cần khép trước claim
signature acceptance. Mock trust chỉ kiểm control flow, không kiểm cryptography.

Scope offline15/10 chỉ thực hiện phần mock của AUTH-01: exact-match verifier double
nhận public-key bytes/signature bytes/message đã đăng ký trong fixture; không tạo
Ed25519 keypair hoặc signature thật. Missing/wrong key, purpose, payload, fake
signature, verifier exception hoặc truthy non-bool đều bị deny. Không ghi mock
success thành `real_signature_verified=true`.

### 8.3. Per-attempt continuity và handoff, không nối CLEAN xuyên đêm

Ví dụ số học của lịch cũ đã rút: D7 continuity áp từng envelope20/10 13:00–15:00 và21/10
13:00–15:00, cùng observations bao biên. Khoảng giữa là **22 giờ**, không phải23
giờ. Không bắt gap≤240s suốt khoảng này; gap hoàn toàn ngoài support không tự
làm A2 invalid. Nếu query support thật chạm vào khoảng đó thì phần chạm vẫn cần
D7; không dời boundary sau khi thấy gap. Fresh BEFORE/audit handoff ở mục4.6
vẫn bắt buộc; task không bị stop/disable giữa hai attempts và không backfill.
Đây là thay đổi thiết kế so với draft xuyên đêm tại `dab4e7a`/`3b14f04`, chưa
phải amendment đã ký hoặc quyền vận hành. D7 gap240s, D4/D5 và các gate khác giữ.

## 9. Implementation fixture được phép, không là adapter thật

Source mới đứng riêng, không import vào consumer/route/collector hoặc thay schema
raw AuditEvent/DemoJournal/baseline. API `assess_fixture` chỉ nhận canonical bytes
và objects trong memory; fixture registration/projection có schema riêng. Guard
synthetic runner là bắt buộc. Không file/HTTP/subprocess/model loading; verifier
được inject bắt buộc có provenance fixture. Đây không là OS security sandbox.

Các references D1/D2/source/amendment/freeze, receipts và actor authority trong
fixture đều tự dựng. Validator kiểm presence/schema/binding/state/ancestry, không
xác minh nội dung receipt thật, source truth, health measurement hoặc chữ ký thật.
Kết quả luôn giữ CLEAN, source authentication, real signature, capture/model load/
score/fault authority và fit certification bằngfalse, dù mọi fixture check đạt.
Không persistent score/retry claim và không tự dispatch A2.

Verification/code binding mới nằm tại
`docs/lab-domain-admission-validator-verification-20261015.md`; receipt mới mới
quyết định full gate. Kết quả không mở(b)/A1, không thay các pending live gates.
