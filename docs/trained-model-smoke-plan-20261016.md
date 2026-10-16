# Smoke bằng model đã train

**Cập nhật16/10:** quyết định chờ bên dưới đã được user thay bằng hai phiên ngay,
có ngoại lệ holdout riêng phiên2. Candidate đã nối vào main Analyze qua numeric
capture. Lượt live dừng ở query resource đầu, chưa load/score candidate. Xem
[kết quả mới](candidate-sequence-attempt-20261016.md); các đoạn trạng thái dưới
đây là snapshot trước lượt nối này.

User chọn giữ đủ168h và chạy sau **19/10/2026 12:00 (+07)**. Không tự đặt
scheduler hoặc automation. Chưa chạy collection hay Advisor trong lượt này.

## Model đã chọn

Thư mục artifact: `H:/Project/AIO-Chaos-Tool/scratch/lab-domain-fit-A-20261008/`.
Đã re-hash các file dưới đây; tất cả khớp manifest. Chưa deserialize candidate.

| Artifact | SHA256 |
| --- | --- |
| fitted manifest | `527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c` |
| frontend-models.joblib | `a25b270b1836166b377f9edb90b3c2171a9748fd9ff1393134c092025ee36275` |
| resource_health-models.joblib | `6ad0a0e53ecd84268a355a72382427c28752b507b28b4fc4ac9cd77dc4fb4228` |
| resource_health_log-models.joblib | `9ca263b2c8928bc7d9dd64325ec96080a33e5e6bba314ffad212c7b5d3343d32` |
| scalers.json | `5c351ada491b5b846ac50890f3df6dd42f1504dc69de8f2b70b2093fa6fec68c` |
| thresholds.json | `9baf0122758c1bb5ba72dcdf703235d382368970ca3008815acfed751b1abce7` |

Đây là ba model theo nhóm, không phải một state file của GUI AnomalyDetector.
88 cột nguồn gồm44 giá trị và44 mask; từng nhóm dùng projection được pin trong
prefit spec. Không suy ra compatibility chỉ từ số cột. Counter/source clock,
resource capacity, readiness, UID và log aggregate phải đi qua transform
source-elapsed đã có. Không thay bằng rate/quantile có sẵn trong pack OTel.

## Phần code đã chuẩn bị

- Schema B `otel_latency_p95/p99` map vào cột `latency_p95/p99` đã có, không vào
  `other`. Main feature semantics tăng từ2 lên3 để model GUI cũ không nhận âm
  thầm dữ liệu có nghĩa khác; việc này không đổi transform/scaler candidate.
- Main Analyze dừng khi đường dẫn model được chọn không tồn tại hoặc loader
  từ chối layout/semantics; không tự fit evaluation window. Khi không chọn
  model, Dynamic Fit vẫn là mode riêng được phép.
- `chaosgen/ml/lab_domain_candidate.py` có loader kiểm toàn bộ hash trước lần
  deserialize đầu tiên và kiểm numerical versions khi dùng loader thật.
  Adapter nhận frame source-elapsed88 cột cộng identity metadata, gọi lại
  `frozen_projection`, score theo nhóm, strict `score > threshold`. UID lạ/
  thiếu input trả UNKNOWN; BELOW_THRESHOLD không đồng nghĩa CLEAN.
- Adapter mới chỉ kiểm bằng fixture. **Chưa có caller trong main Analyze và
  chưa có integration thu toàn bộ nguồn live cho candidate.** Chưa thể coi
  việc chọn manifest là đã nối xong model vào API. Còn phải nối source transform,
  adapter và summaries trước smoke; không đợi đến ngày chạy mới kiểm phần này.

## Window và lượt chạy tiếp

Holdout được code bảo vệ là09/10 12:00–12/10 12:00 (+07), khác với baseline
train29/09–06/10. Window168h kết thúc16/10 chồng holdout nên chưa truy vấn.
Khi chạy sau19/10 12:00, kiểm **mọi lookback/source support** của đầu window
cũng nằm ngoài holdout. Nếu kết thúc đúng19/10 12:00 thì warmup trước đầu window
có thể vẫn chạm holdout; phải lùi thời điểm kết thúc thêm đủ warmup thực dùng,
không bỏ warmup hay rút ngắn168h một cách im lặng.

Giữ step60s:168h có10.081 timestamp nếu tính cả hai đầu. Chia query theo budget
thực tế nếu cần, nối chính xác và kiểm gap/duplicate; không tự đổi semantics,
retry vô hạn hoặc coi lỗi nguồn là zero. Chỉ aggregate đã duyệt; không raw logs,
secrets, holdout/test files, fault, lab/scheduler mutations.

Sau Analyze thành công đúng candidate, gửi summaries aggregate đã rà soát cho
provider thật. Đối chiếu từng claim về service, metric, con số, thời gian và
nguyên nhân với input. Nêu riêng nguyên nhân chỉ là giả thuyết, claim không có
căn cứ và incident không được chứng minh. Chưa có provider output nên chưa có
kết luận hallucination. Không stage/arm/execute fault từ đề xuất.

Kết quả runtime hiện tại: `model_effective=not_run`, không fallback, feature
rows/clusters/UNKNOWN counts chưa đo. Các hash trên là byte verification,
không phải kết quả load/score hay kết luận sức khỏe lab.

Kiểm code:66 tests liên quan passed,0 failed/errors. Subset exit1 do whole-package
coverage18.54% dưới70%, không phải full gate. Log:
`scratch/trained-model-adapter-tests-final.txt`. Test dùng fixture, verifier/
estimator tự dựng, kiểm hash hỏng trước deserialize, biên ngưỡng, UNKNOWN,
schema thiếu cột, scaler lỗi và chặn refit; không load artifact thật.
