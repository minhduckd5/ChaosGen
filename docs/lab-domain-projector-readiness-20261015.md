> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# Saved-response projector và owner readiness — 15/10/2026

Code **`88333f2`** bổ sung projector offline. Owner không còn phải tự khai rows,
bytes hoặc tự ghép projection: tool parse/hash exact saved aggregate response
bytes và tính những trường này. Chưa transport đọc lab, source authentication
hoặc phép đo D1/D2 thật. Gate1876/1783 là các snapshot lịch sử.

## Projector và verification

Capture schema `lab-domain-measurement-capture/1` có đúng `schema`, `provenance`,
`manifest_sha256`, `request_plan_sha256`, `source_fingerprint`, `responses`.
Mỗi response có request ID, HTTP status, source fingerprint và `body_base64`
chứa nguyên bytes numeric aggregate đã lưu. Base64 không khử nhạy cảm hoặc chứng
minh nguồn. CLI thêm cặp `--capture`/`--capture-sha256`, loại trừ projection trực
tiếp. Hash CLI là hash bytes file; capture bind canonical manifest/request-plan
hash. Output giữ hash canonical capture và SHA256/bytes/rows từ từng body.

Projector reject duplicate/nonfinite JSON, unexpected labels/series, wrong grid,
duplicate request/slot, extra fields, numeric rounding và sub-microsecond clocks.
Decimal timestamps chuyển sang integer microseconds chính xác. Missing/error/
warning/empty responses tạo incomplete/UNKNOWN và BLOCKED; không fill hoặc retry.
Value/clock/epoch ghép theo inventory/grid rồi qua analyzer; không chọn bounds.

[Saved responses synthetic](evidence/lab-domain-measurement-synthetic-saved-responses-20261015.json)
đã qua CLI stdlib `-I -S`:48 body,144 rows,11514 bytes tính từ payload; status
REVIEW_REQUIRED, accepted D1/D2/execution false. Mọi metric/hash/timestamp/identity
trong ví dụ là bịa; không đổi provenance để biến thành evidence thật. Owner chỉ
bàn giao numeric aggregate đã phân loại/khử nhạy cảm, không raw logs/records/secrets.

Full repository gate Windows/Python3.12.5:

- **1927 passed,5 skipped,0 failures/errors**,1932 collected;428.43s.
- **74.61234299891456% toàn chaosgen**, unchanged70% gate, full_gate_passed=true.
- Module measurement **96.96969696969697%**,352/363 statements; denominator riêng.
- 51 projector cases mới; combined measurement cases144. Focused `7oppe21t` có143
  passed,0 failed/errors, exit1 vì subset coverage. Case decimal-exponent cuối
  được kiểm trong full gate, không gộp vào focused run.
- 377 Python source pins khớp;373 pins trước measurement giữ nguyên. Không thêm
  dependency hoặc đổi fixture guard/strict scoring/certification.
- 5 skips/62 warnings giữ giới hạn live/process/real export/Helm/POSIX trên Windows;
  không phải Linux containment proof.

Receipt `scratch/repo-synthetic-7tdh7tbo/verification.json`, SHA256
`0d5c4b35ca009221045f1a5c1cfd5c0f728f75ddd9be78b1dc1831421cd3cd96`.
[Verification JSON](evidence/lab-domain-projector-verification-20261015.json).
Parse đúng không chứng minh body đến từ endpoint thật hoặc source clock đáng
tin; owner vẫn kiểm acquisition context/provenance/ancestry độc lập.

## Browser acceptance: BLOCKED

Tool render mở được file, báo UA Chrome143/queue0; initial console không message,
log chỉ document file GET. Screenshot390px đi kèm API innerWidth1280 và computed
layout không khớp; không coi là verified viewport/keyboard acceptance. Chưa xác
minh browser engine/version độc lập. Ảnh giữ như limited tool render.

Codex In-app Browser chính thức từ chối `file:`: policy chỉ cho http/https và cấm
workaround/indirect execution/raw CDP/alternate surface. Sau từ chối không tiếp
tục UI qua surface khác hoặc tạo server để đi vòng. Receipt attempt tại
`scratch/advisor-browser-acceptance-20261015/receipt.json`, không acceptance pass.

Owner mở file bằng browser của mình, kiểm desktop/narrow, Tab/focus/Enter/Space,
lặp enqueue/decision, conflicting decision, download DTO và reload reset. Lưu
browser/version, viewport, HTML hash, từng case; DevTools kiểm console/storage/
outbound network. Phân biệt local document/blob download với network outbound.
HTML SHA256 `56d35896727d652b3a902a0a030124eed58e812c2240cc556be160dadbd8245b`.
Node harness qua lại, zero dispatch; không thay browser acceptance.

## Custody: UNDECIDED

Owner chưa chọn main encrypted storage hoặc independent recovery device; câu
trả lời mới chỉ nêu khuôn quyết định. Không tạo/đọc key hoặc chọn provider/version.
Thiết kế đề xuất: owner-only unlock/sign, key ngoài repo/worktree/cloud-sync,
encrypted recovery độc lập, public fingerprint ghim ngoài nơi agent sửa được.
Không tự ghi thiết bị chưa xác nhận; D: không tự được chọn làm key recovery.

## Backup snapshot và receipt sau snapshot

Recipe `scratch/projector-backup-20261015/backup-snapshot.ps1` đã kiểm syntax và
wrong-index-pin bị chặn trước copy (`preflight-negative.json`). Chỉ copy đúng
source/generated/sanitized artifacts theo manifest đã pin, verify tại D: rồi
restore riêng; reject escape/reparse/overwrite khác hash, có byte/free-space caps.
Không đọc backup cũ/key/records. Package không là full disk/Git-history backup.

Copy/restore thực hiện sau khi source/docs snapshot khóa. Kết quả thực ở
`scratch/projector-backup-20261015/receipt.json`: chỉ status PASSED và zero
destination/restore mismatches là hoàn tất. Receipt sinh sau snapshot, không nằm
trong chính manifest mà nó xác nhận. Đích nằm trong `D:/ChaosGen-Project-Evidence/`,
mỗi snapshot có thư mục riêng theo index hash. Windows metadata báo C: Disk3,
D: Disk1; chưa chứng minh off-host/offline/encrypted. Owner vẫn cần bản độc lập
ngoài failure domain máy dev.

Chi tiết owner tại [handoff](lab-domain-owner-handoff-20261015.md). Lab/scheduler/
candidate/key không bị đọc hoặc tác động. Fixture hypothesis đã kiểm: body/
labels/grid/precision/partial không thể tự tạo accepted D1/D2. Blast radius chỉ
source, fixtures và package đã chỉ định; không runtime target/state store đổi.
Rollback local: ngừng CLI/revert code và giữ receipts; không tuyên bố stop Z/
rollback live<60s đã đo.
