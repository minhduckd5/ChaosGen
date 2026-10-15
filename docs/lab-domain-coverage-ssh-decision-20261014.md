> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# Coverage A1 và SSH stdin — đề xuất chờ owner, 14/10/2026

Scope: đối chiếu source và thiết kế offline, chưa triển khai reader/admission/scorer,
chưa test mới. Không SSH/lab/live/holdout/scheduler/LLM/download/push/restart/inject;
freeze giữ nguyên. Source HEAD trước lượt này là `60c67d8e326a03ebdb3fc506842c9843e8c21429`.
Review trước và index `db0df0f4997bee6abbce3a87edf1a365297fcfa86667f29c48f689c55a6bd7e4`
được giữ nguyên. Đoạn duyệt trong lời khuyên mới có điều kiện “nếu bạn duyệt”, chưa
được ghi thành quyết định trực tiếp của chủ dự án.

## 1. Source chưa quyết định coverage của A1

`baseline_attestation.reconcile_observations` dựng interval từ cặp observation
kề nhau, kiểm hash/schema và genesis, khoảng thời gian tăng, default gap tối đa
300 giây, previous_hash, identity/source boundary, audit watermark, health/inventory
và mutation count. Các trường trả về có ý nghĩa khác nhau:

| Trường | Điều kiện source | Giới hạn khi dùng cho A1 |
| --- | --- | --- |
| `healthy_windows` | Không có bất kỳ reason từ cặp observation | Có mutation `chaos_or_operator_event` thì không là baseline sạch; không đòi nhãn CLEAN trong toàn bộ phiên bơm lỗi |
| `audit_coverage` | Audit exists/size/prefix/malformed delta đạt | Được append trước health/mutation checks và không đòi toàn bộ reason rỗng; không tự chứng minh gap-free/source chain/identity |
| `mutation_windows` | Mutation count khác 0 | Chỉ có count, chưa chứng minh event nào đúng phiên, mục tiêu hoặc quyền đã đăng ký |
| `intervals[].reasons` | Giữ nguyên các reason | Phải xét cùng policy và evidence, không chỉ lấy union của audit_coverage |

`lab_domain_bundle.validate_registration` kiểm support interval, query support,
source/code binding và protected window; typed contract và scorer vẫn fixture-only.
Không có lựa chọn “coverage từ baseline” hay “coverage chỉ phiên” cho A1 thật được
thực thi trong các admission này. Vì vậy đây là quyết định hợp đồng mới, không phải
quyền suy ra từ một boolean sẵn có hoặc bằng chứng pipeline_drop trước/sau.

Không dùng “baseline CLEAN đã chứng nhận” như dữ kiện mới: chưa có certificate
thật được owner cung cấp trong lượt này. Baseline quá khứ **nếu** có evidence hợp lệ
được giữ với window/source/hash của chính nó; không tự coi metadata-only 5b là chứng nhận.

## 2. Điều khoản đề xuất ưu tiên, chưa ký

Chọn coverage nguồn/audit liên tục **trong cửa sổ A1**, tách khỏi nhãn baseline CLEAN:

- Đăng ký trước `coverage_start = min(healthy_support_start, earliest query-support
  timestamp của mọi request)` và `coverage_end = max(recovery_end, support_end)`.
  Không bỏ phần lookback/offset/rolling support trước thời điểm hiển thị điểm.
- Observation đầu phải bao phủ start, observation cuối phải bao phủ end; các cặp
  cần thiết phải tăng thời gian, giữ chain/source/boundary và audit watermark,
  không có hole vượt policy gap cuối đã ký. Default 300 giây của source không tự
  trở thành policy được owner chọn, và đây là continuity theo policy quan sát,
  không chứng minh mọi thời điểm giữa hai mẫu đều khỏe.
- Clean/healthy support trước lỗi và recovery theo tiêu chí đăng ký cần được chứng
  minh riêng. Trong giai đoạn lỗi, không gọi interval là CLEAN; chỉ cho phép event
  của fault đã đăng ký trong đúng phase/target/approval. Các mutation ngoài scope,
  thiếu source/clock, identity/boundary drift và audit gaps vẫn là blocker.
- Count hiện tại không xác thực event identity. Cần metadata đã lọc hoặc reference
  audit sự kiện của phiên để phân biệt fault đúng đăng ký với thao tác ngoài scope;
  bổ sung schema/admission phải review và test, không ignore mutation_count toàn cục.
- Giữ NAR-01..07 và 08a trước mọi score. Đặc biệt thiếu clock/series, reset, pipeline
  refusal/export failure không được tự miễn vì “do fault”; nguyên nhân đủ điều kiện
  rerun phải độc lập với tác động fault và được quyết định trước khi nhìn score.
- Giữ temporal_scope `before_after_only` của typed pipeline_drop khi đó vẫn là giới
  hạn bằng chứng được ký; không nâng hai snapshot thành continuous effective config
  hoặc end-to-end loss-free. Coverage nguồn/audit không tự mở rộng nghĩa pipeline_drop.
- Historical baseline/model binding phải được pin riêng và phù hợp nguồn đăng ký.
  Không fit lại, thay threshold hoặc tự promote khi một gap làm baseline không đủ.

Code tương ứng là một admission/session coverage policy **riêng**, giữ reconciler
baseline hiện tại và strict certification. Không sửa `healthy_windows` để nhận
chaos, không dùng audit_coverage làm shortcut, không đổi provenance fixture thành thật.
Đề xuất này có thể cần tăng scope của phần typed admission so với estimate cũ;
chưa chốt estimate mới trước lựa chọn hợp đồng và evidence event/coverage.

### Nếu owner chọn continuity từ baseline

Phải ký rõ điểm bắt đầu baseline, evidence và identity liên quan; yêu cầu source/audit
liền mạch tới cuối recovery A1, vẫn không coi fault phase là CLEAN. Gap nằm giữa
baseline và A1 sẽ chặn cách khai continuous đó. Cần một baseline/window đăng ký lại
hoặc quyết định hợp đồng khác trước phiên; không nối bằng gia hạn scheduler, không
backdate và không vá chuỗi bằng observation giả.

### Hệ quả gap với lựa chọn chỉ phiên

Gap được chứng minh ngoài coverage A1 không tự xóa chứng nhận quá khứ, nhưng phải
khai lineage và kiểm identity/source/model phù hợp trước window mới. Gap chạm query
support, healthy support hoặc recovery của A1 chặn phiên theo policy đã ký. Chưa
có output task/accepted interval summary để xác định gap, continuity hoặc ngày A1.
LastRunTime/NextRunTime/Result một thời điểm không giải quyết việc này. Gia hạn nếu
cần chỉ tác động tương lai; giữ evidence cũ và không backfill.

## 3. SSH stdin: khả thi theo thiết kế, chưa đo/triển khai

Mục tiêu phù hợp là không lưu **file reader** trên VM và không cài project/ML
dependencies. Không khẳng định “không có file nào nằm lại”: SSH/Docker/OS có thể
ghi auth/system logs, cache hoặc artifacts khác; runtime có thể bị cấu hình khác.
Không xóa log hoặc thay cấu hình để làm footprint trông sạch.

Chuỗi đơn giản “SSH → python3 đọc source từ stdin” chưa thay được reader cũ:
Python tiêu thụ stdin làm source nên không còn kênh JSON/GO thông thường, và không
có file script để parent re-launch worker/hash `__file__`. Không trộn payload sau
source rồi hy vọng hai parser tự tách; tránh PowerShell text pipeline chuẩn hóa
encoding/newlines khi cần hash đúng bytes.

Thiết kế đề xuất cho owner transport:

1. Owner dùng SSH riêng, fixed host/command, strict host-key verification, no PTY
   và không forwarding. Không đưa SSH identity/key/config cho Codex, không thêm SSH
   manager giữ credentials vào project hoặc observer.
2. Một bootstrap stdlib cố định, pin byte hash, đọc framed binary input có giới hạn:
   version/header length, script length, script SHA256, spec/binding payload length
   và hashes. Kiểm length/hash trước thực thi script được owner review. Không remote
   shell interpolation từ container name/path hoặc arbitrary command payload.
3. Bootstrap và reader tự chứa chạy với Python isolation/no-site/no-bytecode-write.
   Source bytes/hash được giữ trong memory; worker dùng bootstrap mode cố định và
   nhận lại đúng sealed source/frame, không dựa vào file project hay `__file__`.
   Không `site-packages`, `.pth`, pip, raw env/config output hoặc retry.
4. Remote deadline phải bắt đầu cả trước đọc frame để partial/hung input không giữ
   process vô hạn. Remote supervisor chịu trách nhiệm Docker child/process group,
   raw/stderr byte caps, monotonic deadline và stop/reap; local SSH timeout chỉ giữ
   local client, **không chứng minh** remote worker đã dừng.
5. Mất SSH, EOF nửa frame, broken stdout/backpressure, worker hang/flood hoặc cleanup
   không chứng minh được đều là failure; owner giữ failed local claim/evidence và
   không dùng file success cũ. Linux isolated measurements là điều kiện promotion;
   Windows fixture không thay được kiểm remote containment. Không dựa vào logout/HUP.
6. VM artifact v2 ghi script và bootstrap hashes thực, spec/binding/phase, deadline
   mechanism/evidence và provenance operator_supplied_projection. Reference project
   contract hash phải tách khỏi hashes đã đo trên VM; không khai full-repo map như
   VM đã kiểm toàn project. Bridge v2 còn cần code/policy pins theo review trước.

Prerequisites chưa xác minh: Python phù hợp đã có trên VM (thiết kế >=3.10), Docker
CLI/binary pin, Unix socket permission, đúng mount read-only, config path, SSH access
của owner và runtime containment. Không cài/sửa VM nếu thiếu theo phạm vi hiện tại.
Chạy process dù memory-only vẫn là hoạt động trên máy nguồn: ghi code/binary hashes,
delivery method, read time/scope/failure vào lineage theo fingerprint cuối; không tự
tuyên bố không drift hoặc nguồn sạch từ việc không có file reader trên disk.

| Delivery | Ưu điểm | Chi phí/giới hạn |
| --- | --- | --- |
| Copy file đã pin, owner chạy local | Self-file hash/worker launch đơn giản, dễ review parity | Có VM file write cần quyền riêng và lineage; không tự sửa telemetry paths |
| SSH framed stdin, owner chạy | Không cần persist reader/project trên VM | Thêm bootstrap/framing/source-in-memory, remote timeout và disconnect tests; không bảo đảm toàn hệ không có writes |

SSH stream implementation/fixture checks có thể thêm **2–4h** vào base 6–10h reader
và bridge, chưa gồm Linux environment, SSH setup/owner hay thực nghiệm thật. Estimate
8–14h cho (a) khi chọn cả streamed delivery là planning, không phải cam kết lịch.
Đề xuất support memory-only delivery nếu kiểm được lifecycle; giữ delivery rõ ràng
thay vì bắt mọi owner setup dùng SSH khi prerequisites chưa biết.

## 4. Phạm vi cần owner duyệt trực tiếp

Thứ tự proposed: (a) reader stdlib + VM bridge v2, đánh giá/support framed SSH stdin
chỉ bằng fixture; (b) typed operator-source admission/capture theo coverage/contract
cuối được chọn; (c) scorer DEMO-ONLY thật với candidate/threshold đóng băng. Viewer
hoãn. Commit riêng, target synthetic và full gate >=70%, không tải dependency,
push/LLM/lab/live/holdout/scheduler hoặc gọi SSH/reader thật; freeze và chữ ký giữ nguyên.

Trước (b), chốt điều khoản coverage và identity/event evidence schema; không mở
capture bằng boolean do một JSON tự khai. Trước (c), owner cần xác nhận candidate
lab-domain, model/scaler/feature-policy/threshold hashes, numeric threshold, source
baseline/model binding và reference approval tương ứng. Không tìm/load model thật
hoặc điền Dynamic Fit/candidate từ trí nhớ; không fit/LLM/promote. Thiếu input thì
report blocker và chỉ làm phần độc lập đã được duyệt.

Task attestation vẫn UNKNOWN, chưa nhận diff/metadata thật và không query scheduler.
Mẫu power lineage cũ vẫn draft tùy owner; không append, không ép owner điền thời gian
hoặc tự suy no-impact. Browser acceptance và bundle D: vẫn là owner items chưa có
evidence. Không thêm baseline/lineage record hoặc sao lưu từ proposal này.

Blast radius đã thực hiện là đọc source/tài liệu local. Giả thuyết source audit,
session coverage và streamed reader vẫn cần test sau duyệt; không có live proof.
Rollback proposal là revert/bỏ tài liệu theo review, không đụng hệ thật; không claim
cleanup Z hoặc rollback fault <60s từ reader timeout. Mọi chữ ký gắn bản cuối/code
hash cuối, không gắn đề xuất này như một amendment đã ký.
