# D1/D2 và readiness — bàn giao owner, 15/10/2026

## Trạng thái và thứ tự

Codex đã triển khai tooling offline ban đầu tại code commit `b4d9a45`: inventory/witness
validator, bộ tính request/row/byte budget, parser JSON gắn hash và analyzer
clock/sample theo series. Tool không dispatch HTTP/Kubernetes, đọc credentials,
load model, sửa scheduler hoặc chọn bounds. Fixture tests không thay phép đo.
Report sạch nhất của tool là `REVIEW_REQUIRED`, không phải accepted D1/D2.
Full gate mới1876 passed,5 skipped,0 failures/errors;74.51018579830951% toàn
package,97.5% module mới. Receipt/giới hạn tại
[verification](lab-domain-measurement-offline-verification-20261015.md).

**Cập nhật tiếp15/10, code `88333f2`:** đã bổ sung deterministic saved-response
projector; owner không còn phải tự tính projection/rows/bytes. Tool chưa có lab
transport hoặc source authentication. Xem
[projector và trạng thái browser/custody/backup](lab-domain-projector-readiness-20261015.md)
cho evidence hiện hành; gate1876 ở trên là snapshot trước projector.

Thứ tự owner: chốt nguồn/provenance → D2 độc lập → pin request plan/budgets → đo
D1 → review evidence/bounds → implementation/integration còn thiếu → readiness
vận hành → hash/code cuối và chữ ký → chọn lại A1/A2/attestation. Đề xuất16/10
trong measurement plan chỉ là cửa sổ ứng viên; không cần chờ ngày đó để chuẩn bị
hoặc bàn giao các đầu vào đã sẵn sàng. Không sử dụng lại slot A1/A2 đã rút.

## Source map đã đối chiếu

| Source | Vai trò và giới hạn |
| --- | --- |
| `chaosgen/ingestion/lab_domain_read_policy.py`: `validate_plan`, `request_for` | Fixed authorities/named metadata GET; không đường numeric D1 |
| `chaosgen/ingestion/lab_domain_source.py`: `validate_core` | Source/identity/ownership projection contract; hash không xác thực nguồn |
| `chaosgen/ingestion/lab_domain_bundle.py`: `ROLES`, `PROTECTED`, `plan_requests` | Roles/support/holdout/capture request planning hiện có; không dùng làm phép đo mới |
| `chaosgen/ml/lab_domain_quality.py`: `validate_policy`, `evaluate` | Strict fixture-only quality gate, global bounds; không đổi trong lượt này |
| `chaosgen/ingestion/lab_domain_measurement.py`: `prepare`, `review`, `pinned_json` | Tooling offline mới, structural inventory và clock diagnostics, không admission |
| `scripts/review_lab_domain_measurement.py` | Explicit pinned-file CLI; không scan folder, network hoặc ghi output file |

Nguồn phụ thuộc khi đo: kubelet/cAdvisor/native HTTP instrumentation và collector
trên lab, Prometheus TSDB/query API, independent clock/epoch và owner-operated
projection process. Không đưa Loki/raw log vào plan mặc định; partition/timeout
phải tạo failure thay vì retry hoặc đi đường credentials khác.

## 1. D2: owner vận hành nguồn và bàn giao inventory độc lập

**Người chịu trách nhiệm:** owner là người kiểm soát lab và provenance thực.
Codex kiểm source/schema/hash và phân tích projection đã khử nhạy cảm. Quyền
project không cung cấp credentials hoặc thông tin runtime chưa tồn tại.

Owner cần xác nhận các authorities đang dùng, không suy từ cấu hình repo:
Prometheus `.220:9090`, Kubernetes API `.210:6443`, source/collector/container
version và effective loaded configuration. Metadata reader hiện có chỉ dùng cho
metadata theo plan đã đóng; không dùng nó như numeric collector.

| Owner thu/xác nhận | Đầu ra bàn giao đã khử nhạy cảm | Điều kiện hoàn tất |
| --- | --- | --- |
| Named namespace/Deployment/ReplicaSet/Pod/container/node, ownership UID và source fingerprint | Projection UID/labels, runtime/image/config refs và witness hash | Chuỗi ownership đầy đủ; không alias recommendationservice với HTTP frontend; không suy từ response còn sống |
| Instrumentation/effective config và metric type/temporality | Inventory theo từng role, exact metric/label selector, source review hash | Bao đủ15 roles của tool; `pipeline_drop` là profile filtering absence riêng, không numeric0 |
| Histogram/status layout độc lập | Mỗi count identity có finite buckets và `+Inf`; status/absence policy và completeness witness nếu muốn zero | Không buộc status200/302/500 đều hiện; thiếu witness thì absent vẫn UNKNOWN |
| Original clock và epoch cho mỗi series | Exact clock/epoch selectors, provenance/ref của clock review | Không dùng evaluation timestamp, `timestamp()` hoặc scrape cadence để giả thành original clock |

Không gửi Env, kubeconfig, token, private key, raw logs, customer/business records
hoặc backup nhạy cảm. Hash chỉ gắn bytes/assertion; owner vẫn phải đối chiếu
nguồn và cấu hình thực đang chạy. Thiếu instrumentation hoặc clock độc lập thì
bàn giao rõ thiếu gì; không bịa một metric để làm schema qua.

## 2. Manifest và request plan có thể review

Schema chuẩn là `lab-domain-measurement-manifest/1`; ví dụ đi kèm
[synthetic manifest](evidence/lab-domain-measurement-synthetic-manifest-20261015.json)
chỉ có giá trị minh họa cấu trúc. Các hash, metric, labels, source và timestamps
trong ví dụ đều bịa; không được đổi provenance để dùng như evidence thật.
Một [projection synthetic âm](evidence/lab-domain-measurement-blocked-synthetic-projection-20261015.json)
đi kèm có partial response để minh họa exit2/BLOCKED, không phải input thực.

| Trường | Hợp đồng |
| --- | --- |
| `provenance`, `run_id`, `source_fingerprint` | `operator_supplied_sanitized` chỉ cho projection thực đã khử nhạy cảm; synthetic giữ `generated_synthetic_only` |
| `window_start_us`, `window_end_us`, `step_us` | UTC epoch integer microseconds, start nguyên giây, sau vùng holdout; grid60s, tối đa3600s, bao hai đầu nên60 phút có61 mốc |
| `source_support_start_us` | Earliest permitted original timestamp, pin trước thu; tối đa660s trước grid đầu. Đây là giới hạn support, không phải age bound tự chấp nhận |
| `witness` | Basis độc lập, inventory/ownership/instrumentation/clock-review/pipeline-filter SHA256; observation trước window; absence UNKNOWN hoặc completeness hash riêng |
| `inventory` | Mỗi ID/role có exact `labels`, type/temporality, `clock_labels`, `epoch_labels`, original origin và `source_ref_sha256`; không wildcard/regex selector |
| `budgets` | Owner review max requests/rows/bytes/timeout theo capacity thực; tool áp hard caps128 requests,100000 rows,1MiB/response,128MiB tổng,10s/request |

Mặc định fixture dùng timeout3s là giá trị thiết kế chưa đo. Request plan là một
GET query_range cho mỗi selector phân biệt, không retry hoặc redirect. Hash
manifest pin toàn bộ window/inventory/witness/budgets. Tool tính rows theo số
selector × số mốc và bytes theo số request × cap/response; đó là hard caps,
không bảo đảm endpoint hoàn thành hoặc response vừa cap. Nếu budget không đủ,
review lại plan trước thu; không mở rộng ngầm khi đang đo.

CLI dùng stdlib, chạy được với `-I -S`, không khởi tạo HTTP dependency:

```powershell
& 'H:/Project/AIO-Chaos-Tool/.venv/Scripts/python.exe' -I -S `
  'scripts/review_lab_domain_measurement.py' --help
```

Để tạo plan, truyền `--manifest` và SHA256 **bytes file** qua
`--manifest-sha256`. Để review, thêm cả `--projection` và
`--projection-sha256`. Đường được ưu tiên cho phép đo mới là `--capture` cùng
`--capture-sha256`, để projector tự tính projection từ body aggregate đã lưu;
không truyền đồng thời capture và projection. File phải là JSON đã khử nhạy cảm;
CLI đọc đúng bytes
được hash, giới hạn16MiB, reject duplicate keys/nonfinite JSON và không ghi file.
Kết quả stdout là JSON; exit2 nghĩa là BLOCKED/input sai; exit0 chỉ nghĩa là
plan hợp lệ hoặc report cần review, không phải accepted gate.

Hash bytes đầu vào CLI có thể khác `manifest_sha256` canonical trong output nếu
file có whitespace khác; dùng canonical hash output để bind projection, giữ
cả hai loại hash trong receipt. Không dùng hash source thay source authentication.

## 3. D1: owner thu và review clocks, không chọn bounds trước

Chỉ bắt đầu khi D2 và request plan đã pin, dữ liệu được phân loại phù hợp policy
và owner có công cụ thu numeric aggregate đã được review. CLI **đã có projector
offline** từ exact saved aggregate response bytes, chưa có transport đọc lab.
Owner vận hành phần thu theo exact plan, giữ raw/config/audit nhạy cảm ở nơi do
owner kiểm soát; chỉ bàn giao numeric aggregate đã phân loại/khử nhạy cảm phù hợp.
Nếu chưa có đường thu original clock/epoch, ghi BLOCKED và xác định thay đổi
instrumentation cần làm, không chạy collector A1 để thay cho bước này.

Capture schema `lab-domain-measurement-capture/1` có provenance/source,
canonical `manifest_sha256`, canonical `request_plan_sha256`, và `responses`.
Mỗi response có request ID, HTTP status, source fingerprint và `body_base64`
chứa **nguyên bytes** response numeric aggregate đã lưu. Không nhập rows/bytes/
complete; projector tự parse/hash/tính các trường này. Base64 chỉ bảo toàn bytes,
không khử nhạy cảm hoặc xác thực nguồn. Metric/label ngoài inventory bị reject.
Missing response, HTTP error, empty matrix hoặc warnings không thành complete.

Ví dụ [saved responses synthetic](evidence/lab-domain-measurement-synthetic-saved-responses-20261015.json)
giữ nguyên provenance bịa. Projector tự tạo projection bên dưới; đường nhập
projection trực tiếp giữ tương thích và chỉ kiểm consistency của assertion.

Projection schema `lab-domain-measurement-projection/1` gồm:

1. Cùng provenance/source, `manifest_sha256` canonical từ request plan.
2. Một `request_receipts` cho mỗi request ID: reported rows/bytes, complete bool
   và source fingerprint. Partial/error/timeout/source drift phải lưu failure,
   không biến request thiếu thành complete. Không retry tự động.
3. `series` theo inventory ID; từng sample gồm `observed_at_us`,
   `source_at_us`, `epoch_us`, `value`. Observed time tăng theo grid, không trùng.
   Missing dùng null hoặc để thiếu slot; không fill/carry/interpolate. Đây là
   scalar aggregate đã khử nhạy cảm, không raw source/business data.

Analyzer báo count/min/p95/max của age/gap bằng microseconds cho từng series;
p95 dùng nearest rank. Nó phát hiện missing, future/out-of-support/nonincreasing
clock, epoch change/counter reset, pipeline unhealthy và original-clock mismatch.
Projector tính projection/receipt từ body đã pin, không chứng minh body thực sự
đến từ endpoint hoặc context acquisition tự khai là thật; owner kiểm nguồn,
request/response ancestry và mapping instrumentation. Histogram numeric consistency,
rolling quality và actual source admission vẫn là các gate riêng.

Owner cần review số mẫu, cửa sổ thực và các failures; chọn bound resource/pipeline
riêng dựa trên dữ liệu đó, jitter/reset/missing và giới hạn clock trust. Không
mượn age60s/gap120s HTTP; quan sát60 phút không chứng minh worst-case toàn thời
gian. Bàn giao bảng bound đề xuất + lý do + refs/hash + limitations. Policy runtime
hiện còn fixture-only/global bounds; Codex chỉnh contract/validator và test theo
evidence được chốt trước tích hợp, không gán bound thật từ fixture.

## 4. Private-key custody: việc owner phải chốt trước signer thật

Đề xuất thiết kế: dedicated signing key do owner giữ trên storage đã mã hóa,
ngoài repo/worktree/cloud-sync; bản recovery mã hóa trên thiết bị độc lập. AI chỉ
nhận public key/trust-anchor đã pin độc lập và detached signatures cần review.
Chưa tạo key, chưa đọc key, chưa chọn provider/version, chưa test Ed25519 thật.
Câu trả lời owner bổ sung15/10 chưa chọn thiết bị thực; custody vẫn UNDECIDED.
Phân quyền owner-only không thay một thiết bị/storage/recovery đã được xác nhận.

Owner cần ghi quyết định: thiết bị/storage nào, ai có quyền unlock/sign, cơ chế
backup/recovery, rotation/revocation và cách pin public key độc lập. Không gửi
đường dẫn nhạy cảm/secret vào receipt public. Lưu custody decision reference,
public-key fingerprint và quy tắc ký lại khi code/registration/projection hash
đổi. Không ký D4/D5/D7 hoặc DEMO-ONLY/H1–H5 từ hash/code chưa cuối.

## 5. Browser acceptance và backup D: độc lập với D1/D2

**Browser — owner:** mở `web/demo-offline/advisor.html` trong browser do owner
kiểm soát; giữ offline. Kiểm desktop và narrow viewport, đọc nhãn synthetic/
execution_authorized=false, Tab/Shift+Tab/focus/Enter/Space, enqueue hai lần không
trùng, approve hai lần không trùng, quyết định đối nghịch bị deny, export chỉ DTO
synthetic và reload xóa state. Kiểm DevTools không request mạng/storage, console
không lỗi; lưu browser/version, viewport, thời gian, HTML hash, kết quả từng case
và ảnh synthetic. Node DOM harness chỉ bổ trợ; owner visual/keyboard/download
acceptance còn phải làm. Viewer kết quả demo riêng vẫn deferred.
Cập nhật15/10: browser tool có initial render nhưng layout API không nhất quán;
Codex In-app Browser từ chối `file:` theo URL policy và cấm workaround/alternate
surface. Receipt chỉ ghi attempt bị chặn, không ghi acceptance pass.

**Backup — owner:** kiểm D: là nơi lưu độc lập phù hợp, đủ dung lượng và có quyền
truy cập. Dùng manifest evidence mới để copy đúng package source/docs/receipt
được chỉ định sang đích owner chọn, không gộp secrets/model/real-data backup vào
package AI. Verify SHA256 tại đích, phục hồi sang thư mục kiểm riêng, so lại hash
và ghi receipt source/destination identity, counts, failures, time và restore
result. Không overwrite backup cũ hoặc coi hash tại nguồn là bằng chứng restore.
Nếu D: cùng failure domain, ghi giới hạn và chọn bản thứ hai do owner quản lý.
Codex không duyệt dữ liệu/backup khác trên D:; chỉ đọc lại những file package vừa
tạo để verify/restore theo manifest.
Cập nhật15/10: có recipe copy/verify/restore cho đúng package source/evidence
theo manifest, không đọc backup cũ hoặc secret; kết quả thực được lưu riêng tại
`scratch/projector-backup-20261015/receipt.json` sau khi snapshot khóa. Receipt
backup là artifact sau snapshot, không nằm trong chính manifest mà nó xác nhận.

## 6. Trước khi mở A1

Owner cung cấp evidence Linux containment, source/runtime identity/type/catalogue,
target/container/cgroup mapping, independent stop Z và recovery trong partition,
accepted attestation intervals, browser/backup receipt, trust/load review binary,
custody/provider review và các chữ ký cuối. Code live source/model adapter,
projector live/verifier thật và integration acceptance còn cần implementation
gắn contract thật; projector offline đã làm không hoàn tất những adapter đó.

Chỉ khi đủ thông tin mới chọn A1/A2 future windows và buffer; tính lại end từ
earliest support/recovery của từng attempt, không cộng660s hai lần, A2 support
không chồng A1 và phải fresh BEFORE/audit handoff. Scheduler cần read-back/run tự
nhiên/coverage evidence theo plan cuối; task result0 không tự chứng minh D7.

Blast radius lượt hiện tại là code/docs và artifact synthetic trong worktree.
Không hạ tầng/state store/network target thay đổi. Hypothesis đã test bằng
fixture: missing/stale/reset/drift không trở thành accepted D1/D2. Rollback local
là ngừng dùng CLI/revert commit tương ứng, giữ receipts; thời gian rollback live
và stop Z chưa đo, không tuyên bố đạt<60s.
