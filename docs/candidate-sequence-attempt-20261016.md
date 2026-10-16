# Hai phiên candidate smoke — lượt16/10/2026

**Lịch sử lượt đầu.** Sau đó đã sửa label policy, chuẩn bị runtime đúng phiên bản
và hoàn tất cả hai phiên cùng Advisor thật. Xem
[kết quả mới](candidate-two-session-results-20261016.md). Nội dung dưới giữ lại
để mô tả đúng lần dừng ban đầu, không phải trạng thái hiện hành.

**Kết quả: phiên1 dừng ở ingestion; phiên2 và Advisor chưa chạy.** Không retry,
không sửa query để tiếp tục, không chạm holdout, scheduler hay fault. Đây chưa
phải kết quả load/score candidate hoặc phép thử hallucination.

User đã đổi quyết định chờ19/10 thành hai phiên ngay, lần lượt:

1. Sau holdout + support, tới hiện tại.
2. 168h tới cùng thời điểm hiện tại; user cho phép đọc live telemetry trong
   holdout cho riêng phiên2. Không bỏ protected range khỏi strict collector.

Planner chốt end tại **16/10/2026 15:54 (+07)**. Window1 chấm từ
**12/10 12:11**; query grid từ12:05 và implicit support từ12:00. Tổng support
660s gồm360s feature history và tối đa300s selector lookback, không cộng660s
hai lần. Window2 dự kiến chấm từ09/10 15:54, đủ168h. Vì bắt đầu sau09/10 12:00,
window2 này chỉ chồng phần cuối holdout, không bao trọn72h. Phiên2 chưa dispatch
nên dữ liệu holdout chưa bị dùng bởi lượt này.

## Đã thực hiện

- Read-only Kubernetes metadata qua context `default`, API `10.50.1.210:6443`,
  namespace `default`. Chỉ xuất name/UID/ownership/creation metadata; không đọc
  secret objects, raw logs hoặc sửa resource.
- Deployment UID hiện hành khớp toàn bộ entity trong frozen scaler.
- Gửi đúng **1 query range**, role `resource_raw`, tới Prometheus
  `10.50.1.220:9090`. Chunk grid12/10 12:05–18:04 (+07), step60s.
- Collector từ chối response với `ValueError: Unapproved source labels`.
  Lỗi ở allowlist/schema của collector mới; không chứng minh model lỗi hoặc
  nguồn stale. Response không được lưu, nên không suy đoán label nào gây lỗi.
- `model_effective=not_run`, `model_fallback_reason=null`; feature rows, clusters
  và UNKNOWN counts chưa tính. Không deserialize candidate, không refit.
- 9router/model `openclaw-full` đã được user chọn cho Advisor; chưa gọi provider
  và chưa gửi summaries. API key không được ghi vào file/config/log/repo.

## Code đã nối và kiểm bằng fixture

Main `/v1/telemetry/analyze` nhận `candidate_manifest_sha256` cùng `model_path`
trỏ manifest và `source=export`, `export_path` trỏ numeric capture. Nhánh này
gọi transform source-elapsed có sẵn → loader hash/version-checked → frozen
projection/scorer. Không chuyển sang GUI FeatureEngineer hoặc Dynamic Fit.
Analyze phải tắt `generate_scenarios`; Advisor là bước riêng, không stage queue.

Output mang model hashes, row/status counts và UNKNOWN entities. AnomalySummary
không dùng frozen score làm z-score, không gọi BELOW_THRESHOLD là CLEAN, không
suy ra root cause hay continuous incident duration từ các timestamp rời rạc.
Cluster theo entity chỉ là cách gom model indications để hiển thị.

Planner riêng giới hạn60s và tối đa6h/chunk. Ngoại lệ holdout chỉ nhận cho
session2; không đổi `PROTECTED`, fixture guards hay certification semantics.
Capture source chưa có independent pipeline-completeness evidence; transform
giữ HTTP thiếu bằng chứng ở UNKNOWN, không giả pipeline-drop=0.

Sau lỗi live, chỉ bổ sung diagnostic và test offline: lần lỗi label sau sẽ ghi
**tên label**, không ghi giá trị và không tự mở rộng allowlist. Chưa sửa allowlist
theo nguồn thật vì response gây lỗi không được giữ lại, và không query lại sau
điều kiện dừng. Chưa có runtime pass của đường thu đủ nguồn này.

Artifact cục bộ: `scratch/candidate-sequence-20261016/sequence-result.json`;
metadata projection và harness cùng thư mục. Artifact scratch không commit.
Focused tests cuối:46 passed,0 failures/errors; subset coverage21.56% không đạt
whole-package70%, không phải full gate. Log:
`scratch/candidate-main-integration-tests-diagnostic.txt`.

Full synthetic gate sau cùng: **1951 passed,5 skipped,0 failed/errors**,
whole-package coverage **74.70%**, exit0, `full_gate_passed=true`. Receipt:
`scratch/repo-synthetic-g3zys8ge/verification.json`; stdout:
`scratch/candidate-sequence-full-gate.txt`. Đây là regression proof bằng dữ liệu
tự dựng trên Windows, không phải pass live collector/candidate/Advisor.

Bước tiếp: xác định tên label thực và đối chiếu identity fields của transform,
sửa projection/allowlist bằng fixture rồi mới chạy một lượt mới. Không tiếp tục
phiên2 từ lượt đã dừng này. Chưa có output LLM nên danh sách claim không có căn
cứ hiện là **chưa đánh giá**, không phải đã kiểm và không tìm thấy hallucination.
