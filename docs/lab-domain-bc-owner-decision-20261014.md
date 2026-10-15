# Quyết định (b)/(c) — 14/10/2026 — CHƯA KÝ

**Cập nhật quyền trực tiếp15/10 — FULL ACCESS TRONG PROJECT:** owner xác nhận
Codex có quyền đọc/sửa source, docs, tooling và chạy lệnh/test cần thiết trong
project, gồm viết/kiểm thử code adapter cục bộ. Quyền này cập nhật các giới hạn
phải xin riêng cho từng sửa đổi code trong các scope cũ bên dưới; không cần một
bên thứ ba phê duyệt lại quyền owner đã cấp. Giữ checkout/worktree hiện có và
không ghi đè công việc khác. Grant quyền truy cập không thay evidence D1/D2,
source/crypto/runtime verification, chữ ký amendment hoặc readiness để chạy A1.
Không đọc credentials/private keys/real records để lập plan. Các mục thiếu
evidence vẫn thiếu evidence, không đổi thành PASS bằng thay đổi permission.

Kế hoạch D1/D2 hiện hành:
[measurement plan15/10](lab-domain-d1-d2-measurement-plan-20261015.md).
Plan có owner, cửa sổ đề xuất16/10, nguồn/đầu ra/acceptance; **chưa đo**, chưa
confirm availability, không là lịch A1/A2 hoặc measurement receipt.

**Thực hiện tự chủ tiếp15/10:** tooling D1/D2 offline đã có code `b4d9a45`,
93 synthetic cases mới; full gate **1876 passed,5 skipped,0 failed/errors**,
**74.51018579830951% toàn package**, receipt full_gate_passed=true tại
[measurement verification](lab-domain-measurement-offline-verification-20261015.md).
Source map, schema, request budgets, acceptance và chi tiết trách nhiệm
owner tại [owner handoff](lab-domain-owner-handoff-20261015.md). Chưa đo lab,
chưa accepted D1/D2, chưa chọn private-key custody/provider hoặc mở A1.

**Projector bổ sung `88333f2`:** full gate1927 passed,5 skipped,0 failed/errors,
74.61234299891456% toàn package. Rows/bytes/projection nay tính từ exact saved
aggregate response bytes; chưa transport/source authentication hoặc D1/D2 thật.
Browser acceptance BLOCKED bởi URL policy, custody chưa chọn thiết bị. Xem
[projector readiness](lab-domain-projector-readiness-20261015.md) và receipt backup
snapshot riêng; không coi gate1876 là receipt của code projector mới.

Đã ghi câu trả lời trực tiếp của owner cho **D1–D7**. Runtime (b), capture và score thật vẫn chặn bởi readiness; các amendment/chữ ký cuối chưa có. Quyền code hiện hành theo cập nhật full access ở trên.
**Scope fixture lịch sử được owner duyệt trực tiếp15/10:** pure validators và synthetic
tests bằng fixture tự dựng, verifier giả qua interface. Không dependency mới,
live adapter, candidate thật, scheduler/lab hoặc mở(b)/A1. Giữ fixture guard và
strict scoring/certification; code/docs commit riêng, full gate mới và receipt.
Private-key storage phải chốt trước signer/verifier thật, không là việc của scope này.
**Kết quả scope bổ sung:** code `02f88b3`, full synthetic gate mới **1783 passed,
5 skipped,0 failed/errors;74.29324106475839% toàn chaosgen**, receipt full_gate_passed=true.
102 fixture cases mới; mock signature không là Ed25519 proof.373 source pins khớp,
371 source pins cũ giữ nguyên. Chi tiết/code/receipt tại
[verification15/10](lab-domain-admission-validator-verification-20261015.md).
Pure validators đã xong trong scope này; không nối(b), không load candidate thật.
Candidate manifest đã hash khớp: **527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c**.
Nguồn: summary baseline lịch sử + source hiện tại, không dữ liệu A1; full refs/hash trong [evidence](evidence/lab-domain-bc-decision-inputs-20261014.json).

**Task thật, kiểm 14/10 15:17:10 +07:** Ready; LastRun **13/10 23:04:03**, result **0**; NextRun **null**, missed **1**.
PT2M/P14D; Start **29/09 23:06:02 +07**, End null. Tại snapshot này, repetition đã hết **13/10 23:06:02** và chưa gia hạn; trạng thái hiện tại chưa đọc lại.
Accepted coverage **chưa xác minh**. Snapshot sau hạn là metadata, không phải bằng chứng interval. Không XML/actions/tài khoản hoặc sửa/Run task.

| Mục | Đề xuất | Căn cứ / hệ quả nếu sửa | Owner |
| --- | --- | --- | --- |
| **D1 NAR-02** | Chấp nhận có điều kiện: age **≤60s**, source gap **0.001–120s chỉ cho HTTP**; future/nonfinite/nonincreasing invalid. | HTTP baseline lag **18.877–18.908s**, interval **59.969–60.031s**. **Resource/pipeline giữ chặn**, cần đo độc lập; không kế thừa bound HTTP. Nhỏ hơn → nhiều UNKNOWN; lớn hơn → chấp nhận stale hơn. Không sửa từ A1. | Owner chấp nhận HTTP có điều kiện; role khác chặn |
| **D2 NAR-03** | Pin inventory full labels/UID/type/clock/epoch theo role. HTTP count/bucket + clocks, `onprem-vm/default/frontend`, `otel-collector:8889`; status ứng viên **200/302/500**. Finite buckets + `+Inf` cần layout độc lập, hash trước GET số. | **Thiếu bucket list/inventory cuối: chưa khép.** Không suy từ surviving response hoặc bắt mọi status hiện mỗi slot. Absent status chỉ zero nếu có witness completeness đã đăng ký; status mới chưa đăng ký → UNKNOWN. Thay list sau capture bị cấm. | Owner giữ chặn |
| **D3 NAR-05** | **0 hole**: 7 raw slots liên tiếp60s, cùng source/epoch; invalid/reset/missing truyền UNKNOWN. Numeric horizon **≤420s**, không phải bề rộng bin. | Bảy mốc `t−360` đến `t` span **360s**: sáu raw bins và predecessor counter. Source clock có thể cũ hơn mốc raw; source kiểm `t−earliest_source≤420s` (transform tolerance0.001s). Với HTTP age≤60s, 360+60=420 là cận bảo thủ, không phải mọi bin cần đúng420s. Giữ rolling6/min_periods3/std/masks, không fill/carry/interpolate; role khác chưa có bound độc lập. | Owner chấp nhận quy tắc; giải thích source trước ký |
| **D4 Quality660** | **660s pre-support +660s recovery**, numeric horizon vẫn420s; ký amendment cuối gắn hash/code. | Proposal gốc `ddf630c7…bb45`:360+300s upstream completeness. Query cần sớm hơn → stop/re-register trước thu. Không ký → A1 chặn, không rút ngầm420s. | Owner chấp nhận hướng; chưa ký |
| **D5 Rerun** | Tối đa **A1+A2**: data-invalid theo quality đã ghim **và nguyên nhân độc lập fault đã chứng minh**, verdict/audit trước score claim/model load; cleanup/recovery đạt. | Serializer/mirror failure cần receipt/cause review. Missing do stress, timeout/reset/drift, sai target, unsafe cleanup/ACK mơ hồ/unknown cause → deny. A1 valid khóa A2; A2 invalid/unknown kết thúc. Không đủ eligible bins/model im lặng không tự cho retry. Giữ cả attempts; cùng policy/code/model/threshold, support không overlap. | Owner chấp nhận; amendment chưa ký |
| **D6 Scorer** | Dùng nguyên manifest nêu trên, refs model/scaler/threshold/features/group/UID bất biến; **không fit/đổi ngưỡng/thêm feature/Dynamic Fit/promote**. | Hash **manifest** đã kiểm, chưa load/re-hash binary models. Label lab-domain/not certified; unseen UID/missing input abstain. Code (c) kiểm arithmetic/load bằng artifact tự dựng; chưa có thực chứng load/chấm artifact thật, runtime admission còn chặn. Candidate khác cần registration/review mới trước thu. | Owner trực tiếp xác nhận candidate; evidence hiện có chỉ là (c) fixture |
| **D7 Attestation** | Owner đã chấp nhận **gap≤240s**, cadence danh nghĩa120s. Lựa chọn thiết kế bổ sung của Codex15/10: continuity **từng attempt** từ earliest implicit query support (bao gồm660s pre-support) tới hết recovery; baseline quá khứ kiểm riêng. | Tolerance0s, integer microseconds; từng interval cần chain/source/identity/boundary/audit đúng. 240s cho một lần lỡ ở cadence đúng120s; hai lần cho360s bị chặn. result0/union audit_coverage không thay bằng chứng interval. Fault expected không CLEAN. Gap ngoài hai supports không tự chặn A2; fresh BEFORE và signed audit handoff vẫn bắt buộc. Source default300s chưa đổi. | **Gap240s đã chốt; scope từng attempt là lựa chọn thiết kế15/10, amendment chưa ký** |

**Hiện tại:** D6 đã kiểm (c) offline bằng fixture; load/chấm model thật còn thiếu readiness và admission.
(b) runtime/capture/load/score thật chỉ mở khi D1–D5/D7 + hợp đồng identity/event được chốt/pin; inventory thiếu phải deny. Full access mới cho phép chuẩn bị/viết/kiểm thử code trong repo trước đó.
Draft thiết kế identity/event và D7 nằm tại
[hợp đồng admission ngày15/10](lab-domain-demo-admission-contract-20261015-draft.md).
Draft có thể review trước phép đo, chưa phải quyết định owner/chữ ký hay quyền
triển khai(b). Typed live source adapter, real signer/model adapter và D7 demo
admission còn thiếu code; không chỉ chờ permission. Baseline strict/default300s
giữ nguyên. Quyền offline riêng cho pure validators/fixture tests đã được owner
cấp trong lượt15/10; sau đó owner mở full project access cho code adapter cục bộ.
Đây không phải adapter đã được implement, test hoặc triển khai lên lab.
Các lựa chọn thiết kế bổ sung15/10 nằm ở mục4/8 của draft: event map version1 do
projector cố định owner vận hành; detached Ed25519 owner signature bind actor/
registration/projection; D7 tolerance0s và continuity từng attempt thay scope
xuyên đêm.15 acceptance cases được ánh xạ vào fixture tests trong scope bổ sung;
Ed25519 cryptography/provider và source trust thật vẫn chưa triển khai. Full gate
mới phải gắn code commit/receipt riêng, không kế thừa gate190acb8. Chữ ký thực thi,
(b)/A1 và quyền scheduler vẫn chưa mở.
Trước capture thật còn metadata runtime/source-clock/type/UID/quota/cgroup, bucket/status witness/inventory,
bounds các family, Linux containment, catalogue, accepted attestation summary, chữ ký DEMO-ONLY/gói4/H1–H5/audit,
stop Z và named freeze release. Không coi trang chưa ký hoặc metadata-only là đã đủ nguồn/effective config.

**D7 phải đưa vào amendment cuối gắn hash/code:**
1. Đăng ký riêng từng attempt: `coverage_start = min(healthy_support_start, min(request.support_start for request in plan_requests(registration)))`, `coverage_end = max(recovery_end, registration.support_end)`. Bao gồm toàn660s pre-support và support recovery theo D4, mọi lookback/offset/rolling support; dùng `request.support_start`, không dùng `request.start` sau lookback. 660s phải nằm trong phạm vi đã đăng ký, không trừ thêm660s lần nữa nếu earliest support đã gồm nó. Support sớm hơn phải mở rộng/re-register trước thu. D4 vẫn chưa ký.
2. Mỗi interval chạm support cần observations bao đầu/cuối và cặp kề nhau tăng thời gian, chain/source/identity/boundary/audit hợp lệ, gap thực≤240s với tolerance0s (integer240000000us). 240.001s deny, không kế thừa D3 epsilon0.001s. Thiếu interval, gap quá240s hoặc chain/audit invalid chạm support đều chặn; không fill/backfill, không suy từ LastTaskResult0 hay union audit_coverage. Điều khoản A1 thật chưa được source thực thi; không đổi default300s của baseline reconciler.
3. Trước A1: cần gia hạn task để lịch tương lai phủ hết phiên, đọc lại metadata và xác minh accepted intervals liên tục từ boundary đã đăng ký tới hết recovery. Snapshot14/10 chỉ chứng minh repetition đã hết tại lúc đọc; gia hạn không sửa khoảng trống lịch sử. Các baseline quá khứ giữ window/source/hash riêng. Chữ ký cuối vẫn chờ bản gắn hash/code; thiết kế này không cho sửa scheduler, capture, score thật hoặc inject.

## Quyết định lịch sau review15/10 — DEFERRED, CHƯA CÓ NGÀY THAY THẾ

Codex rút các slot thiết kế A1 **20/10 14:00**, A2 **21/10 14:00** và các mốc
chuẩn bị **18/10 18:00**, go/no-go **19/10 18:00** khỏi lịch đang theo đuổi.
Lý do: hồ sơ quyết định/verification hiện chưa có evidence D1 resource/pipeline
và D2 inventory/bucket được chấp nhận, chưa có kế hoạch đo ghi owner/thời điểm/
deliverables cụ thể tại thời điểm rút lịch; code adapters/verifier khi đó chưa
được mở scope. Full project access và measurement plan mới được ghi ở đầu trang,
nhưng chưa thay evidence/runtime readiness. Đây là kết luận về hồ sơ, không khẳng định owner chưa
làm bất kỳ việc gì ngoài chat. Không ép các gate hoặc công việc chưa được phép
vào deadline cũ. Không chọn ngày mới thay bằng một ước lượng chưa có căn cứ.

**23/10/P24D chỉ còn tham chiếu số học lịch sử, không phải candidate gia hạn để
áp dụng hiện hành.** Khi có windows mới phải tính lại support của mọi attempt
còn được phép, observation/read-back buffer và Duration từ StartBoundary thật.
Không giữ23/10 mặc định, không sửa/query scheduler để thực hiện quyết định docs.

| Việc để lập lại lịch | Bằng chứng/đầu ra cần có | Trạng thái trong hồ sơ |
| --- | --- | --- |
| Kế hoạch owner cho D1/D2 | Named owner, scope/nguồn độc lập, thời điểm dự kiến, projection allowlist, provenance dữ liệu, deliverables và acceptance | Đã có measurement plan15/10, cửa sổ16/10 là đề xuất; chưa đo/chưa confirm availability |
| Đóng D1/D2 | Resource/pipeline bounds riêng và inventory/status/bucket completeness độc lập, có refs/hash để pin trước capture | Chặn; HTTP bounds/fixtures không thay bằng chứng này |
| Kế hoạch/code thật còn thiếu | Provider/version, private-key custody, implementation + synthetic acceptance và source/runtime evidence gắn code thật | Full project access đã mở việc viết code adapter trong repo; implementation/thực chứng thật còn thiếu, pure fixture validators đã xong |
| Readiness vận hành | Containment, catalogue, stop Z, backup D:, browser acceptance, source/runtime metadata; amendment/registration/freeze release theo scope riêng | Chưa đủ evidence, không chuyển thành done từ gate Windows |

Khi các evidence và kế hoạch implementation cho phép ước lượng đáng tin, owner
chọn một future window mới; ghim registration/code/model/query/support và ký bản
cuối trước earliest support. Sau quyền scheduler riêng, owner áp/verify lịch đủ
sớm để sửa lệch metadata và có accepted observations bao support từng attempt.
Go/no-go mới phải đặt trước cửa sổ mới, không thu trước rồi ký/backfill sau.
Giữ design fault600s, pre-support/recovery660s, A2 theo D5, gap240s tolerance0 và
buffer30 phút làm lựa chọn đã ghi; thay bất kỳ giá trị nào cũng phải review/pin
lại. Lịch rút không mở(b)/A1 hoặc thay quyền vận hành. Rollback docs là lập một
quyết định lịch mới có evidence, không khôi phục slot cũ tự động hoặc can thiệp task.
Index của quyết định docs mới: `scratch/readiness-replan-20261015/SHA256SUMS.json`.
Index snapshot verification tại5ad84be và mọi raw gate receipts giữ nguyên; code
02f88b3 và373 source pins vẫn khớp full gate, không chạy lại suite cho docs-only.

## Tham chiếu lịch sử — đích task cũ, chưa áp dụng

Đích đã đề xuất23/10 23:06:02 +07 tương ứng **P14D→P24D**,
**End null→2026-10-23T23:06:02+07:00** từ Start thật. Chưa áp dụng/quyền ghi; owner giữ XML riêng,
review diff hai trường, verify NextRun/run tự nhiên; không tự Run/bật-tắt/register lại. Gia hạn chỉ tương lai;
**23/10 là đích có điều kiện, chưa phải đích đủ đã chứng minh.** Trước chọn end/duration, phải ghim cửa sổ support đầy đủ của A1 và latest A2 nếu giữ quyền retry: mỗi attempt gồm toàn660s pre-support,660s recovery theo D4 và mọi implicit query support sớm hơn/muộn hơn. A2 support không chồng A1. Đích gia hạn phải vượt boundary cuối của mọi attempt còn được phép, có buffer owner chọn cho observation bao phủ boundary cuối và read-back/verify; LastRunResult0 không thay accepted intervals. Không tự cộng660s lần nữa nếu boundary đã bao gồm nó.
Nếu chưa ghim được latest A2 end/buffer, chưa khẳng định23/10 đủ; owner chọn đích muộn hơn trước gia hạn và tính Duration từ StartBoundary thật tới đích đó, không giữ P24D khi đổi đích. A2 trượt khỏi cửa sổ/coverage đã đăng ký phải chặn và review/re-register trước thu, không mở rộng sau bằng backfill. Lựa chọn thiết kế bên dưới đã được Codex chốt trong phạm vi lập plan; owner chưa ký amendment hay duyệt candidate scheduler; chưa sửa scheduler.

## Lịch thiết kế cũ20–21/10 — ĐÃ RÚT SAU REVIEW15/10, CHỈ LỊCH SỬ

Toàn bộ bảng/mốc thời gian và lý do chọn đích bên dưới thuộc phương án đã rút.
Giữ để đối chiếu phép tính và lịch sử quyết định, không là lịch đang theo đuổi.

Codex chọn ở mức thiết kế: A1 ngày20/10 lúc14:00, giữ cửa sổ A2 có điều kiện D5
ngày21/10 lúc14:00, fault600s, envelope13:00–15:00 mỗi ngày và buffer cuối30 phút.
Mọi giờ dưới đây dùng Asia/Saigon (+07). Owner yêu cầu cân nhắc và cho phép chốt
phương án thiết kế; không ghi điều đó thành chữ ký amendment, phê duyệt candidate
scheduler hoặc quyền thực thi. Ngày chạy vẫn có điều kiện, không phải cam kết
các blocker sẽ xong. Fault600s là duration chọn cho thiết kế, chưa được ký và
không bảo đảm helper tự dừng sau600s.
Nguồn duration ban đầu: `.codex/plans/lab-domain-cpu-cleanup-Z-worker-20261010-proposal.md`
trong checkout gốc `H:/Project/AIO-Chaos-Tool`; file này không có trong worktree.

| Mốc dự kiến | A1 | A2, chỉ khi đủ điều kiện retry |
| --- | --- | --- |
| Ngày | 20/10/2026 | 21/10/2026 |
| Envelope dự trù cho toàn support | 13:00–15:00 | 13:00–15:00 |
| Bắt đầu fault | 14:00 | 14:00 |
| Kết thúc effect danh nghĩa, nếu fault600s | 14:10 | 14:10 |
| Mốc pre-support danh nghĩa, fault_start−660s | 13:49 | 13:49 |
| Hết recovery danh nghĩa, fault_end+660s | 14:21 | 14:21 |
| Hết buffer30 phút tính từ cuối envelope | 15:30 | 15:30 |

Envelope là ngân sách thời gian dự trù, không tự điền registration hoặc thay
`plan_requests(registration)`. Phải tính coverage_start/coverage_end theo công
thức D7 ở trên từ registration thật đã ghim và toàn query support. 660s không
cộng hai lần; không dùng riêng fault_start−660s nếu implicit support sớm hơn.
Chỉ giữ lịch này khi toàn support từng attempt nằm trong envelope tương ứng;
support A2 phải bắt đầu sau support_end A1 thực, đúng điều kiện nghiêm `>` của
consumer, không chỉ sau fault_end/recovery danh nghĩa. Nếu cleanup/recovery kéo
dài hoặc support vượt envelope, dừng kế hoạch này và review/re-register trước
capture; không coi30 phút buffer là quyền kéo dài fault hoặc sửa evidence.

Với fault_start cố định14:00, từ đó tới15:00 còn60 phút; trừ11 phút recovery
chỉ còn49 phút cho fault về mặt hình học. Con số98 phút bằng120−11−11 chỉ đúng
nếu dời fault_start về13:11 và không có support bổ sung. Cả hai con số đều không
phải duration được phép: thiết kế vẫn đúng600s, không tận dụng envelope để tăng
intensity/duration hoặc chấp nhận stress tail chưa kiểm chứng.

**Phép tính có điều kiện:** cuối envelope A2 là21/10 15:00; cộng30 phút ra
**2026-10-21T15:30:00+07:00**. Đích đề xuất giữ nguyên
**2026-10-23T23:06:02+07:00**, dư **2 ngày7 giờ36 phút2 giây** sau mốc đó.
Từ StartBoundary **2026-09-29T23:06:02+07:00** tới đích23/10 là **P24D**.
Các giá trị này được kiểm bằng phép tính instant có offset, không đọc task.
Đổi StartBoundary, support, duration, ngày retry hoặc buffer phải tính lại trước
review diff. Đích23/10 đủ về số học cho đề xuất này; chưa chứng minh lịch/task,
accepted coverage, readiness hay quyền gia hạn thật.

**Lý do cũ giữ đích23/10, nay chỉ lịch sử:** chọn có chủ đích để dành headroom lịch scheduler, không
phải yêu cầu tối thiểu của hai attempts. Headroom không cấp quyền trượt ngày,
chạy lại hoặc kéo dài registration; thay lịch phải review/re-register trước thu.
Lịch task tồn tại tới23/10 khác với khoảng accepted coverage dùng xét A1/A2:
thiết kế bổ sung15/10 giữ continuity riêng mỗi envelope, có observation bao cả
hai boundaries; không yêu cầu240s qua22 giờ giữa hai envelopes. A2 cần fresh
BEFORE và audit handoff đầy đủ, không reset identity/trust. Nếu A1 valid thì A2
khóa, coverage cho session kết thúc theo
boundary A1 đã ghim. Chưa đăng ký thêm requirement accepted coverage tới23/10;
các lần task chạy tiếp sau session do owner quản lý theo scope riêng, không
phải evidence tự động được dùng cho phiên khác. Không tự stop/disable task sau A1.

**Trình tự và điểm dừng của lịch cũ đã rút:**
1. Trước **19/10 18:00 +07**, owner review lịch, duration600s, quyền A2 và
   buffer30 phút; khép D1 resource/pipeline, D2 inventory/bucket, chữ ký D4/D5/D7,
   H1–H5/DEMO-ONLY, Linux containment, catalogue, stop Z, browser acceptance,
   backup D: và named freeze release theo phạm vi riêng. Binary candidate chỉ
   được re-hash/load sau quyền riêng; pin binary trước load. Chưa khép đủ thì
   bỏ lịch dự kiến này, không tự chuyển A2 thành A1 hoặc chọn ngày mới.
2. Owner xử lý gia hạn theo checklist hai node và quy trình riêng trước earliest
   support đã đăng ký. Mốc chuẩn bị thiết kế là **18/10 18:00 +07**: owner hoàn
   tất áp dụng và read-back cùng ít nhất một run tự nhiên đã kiểm chứng, chỉ sau
   khi candidate hash/diff và quyền ghi riêng được duyệt. Mốc này để còn thời
   gian xử lý lệch metadata trước go/no-go19/10; không phải quyền tự áp dụng.
   Chưa đạt mốc thì review lại lịch, không rút verification hoặc tự Run task.
   Xác minh NextRun, metadata sau áp dụng, observations tự nhiên và
   accepted interval có observation bao đầu support; không tự Run task. Với
   envelope13:00, cần observation hợp lệ tại/trước13:00, không chờ đến14:00.
   Nếu giữ cả A1/A2, duy trì continuity riêng từng envelope, không đòi240s suốt
   22 giờ giữa hai attempts; lấy observation bao boundary cuối trong buffer.
   A2 cần fresh BEFORE và signed audit handoff từ A1 terminal; task không bị tự
   stop/disable giữa hai attempts. Mỗi gap chạm support≤240s, tolerance0s, chain/source/identity/audit hợp
   lệ; buffer30 phút là dự trù, không bảo đảm scheduler chạy hay verify kịp.
   Gap sau hạn13/10 không tự làm invalid support A1 hoàn toàn sau gap, nếu mọi
   điều kiện liên tục cho support mới đều đạt; không bù gap cũ hoặc chứng nhận
   baseline quá khứ. Baseline lịch sử vẫn kiểm riêng theo D7.
3. A1 chỉ chạy sau preflight và quyền vận hành riêng. Cuối A1, giữ verdict/audit
   trước score claim/model load; model alarm không phải tiêu chí thành công.
   A1 valid khóa A2. A1 invalid chỉ mở review retry khi nguyên nhân độc lập fault
   được chứng minh và cleanup/recovery đạt; invalid/unknown không tự cho retry.
4. Trước **21/10 12:00 +07**, owner phải khép review D5 cho A2 và xác minh support
   không overlap, policy/code/model/threshold giữ nguyên cùng coverage hợp lệ.
   Thiếu bằng chứng hoặc chưa xong review thì bỏ slot A2; không ép chạy đúng giờ.
   A2 invalid/unknown kết thúc, không A3. Giữ cả attempt receipts.

**Giả thuyết và kiểm chứng resilience:** với lịch được duyệt và observations
accepted bao toàn support, một lần lỡ observation ở cadence120s có gap240s còn
đạt D7; hai lần lỡ liên tiếp tạo gap360s thì phải chặn admission. Đây là giả
thuyết theo cadence danh nghĩa; dùng timestamp thực, không suy từ số lần task
chạy. Kiểm bằng fixture/summary interval đã được phép, không tạo mất observation
hoặc partition trên hệ thật để thử lịch. Chưa chạy test mới trong lượt lập plan.

**Blast radius và rollback của đề xuất:** chỉ tài liệu local; không thay source,
candidate, scheduler, lab, credentials hoặc chi phí hạ tầng. Loại bỏ phần đề xuất
lịch bằng diff tài liệu nếu owner đổi lịch; giữ decision/evidence cũ. Không có
đo thời gian rollback<60s. Khi hệ thật mất metric, identity, audit hoặc đường stop,
owner abort theo runbook Z đã review; tail có thể vượt600s nếu partition/VM hang,
không hứa cleanup có bound từ duration hoặc buffer. D2/D1 và các chữ ký còn thiếu
vẫn chặn (b)/A1; lịch không thay named freeze release hay cấp quyền AI truy cập
dữ liệu thật.

Summary HTTP là aggregate trước partition, không chứng minh train/validation riêng hoặc resource freshness;
không dùng làm certification/tuning model. Thiếu bucket/resource/pipeline evidence giữ blocker.
Đối chiếu D3: `lab_domain_quality.py` kiểm bảy slots/clock sớm nhất; `lab_domain_transform.py` rolling6 và đo tuổi bằng timestamp nguồn, không thêm bề rộng bin. Không sửa arithmetic hay bound khi ghi quyết định này.
Giữ một trang quyết định; source thật/config/thesis, hồ sơ cũ và freeze giữ nguyên; không push/LLM/lab/live/model thật/holdout/test partitions.
Rollback là ngừng dùng trang, giữ evidence; không can thiệp hệ thật hoặc suy cleanup<60s.
