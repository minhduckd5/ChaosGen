# Analyze smoke trên telemetry lab — 16/10/2026

Đã chạy một lượt read-only, không fault, trên `http://10.50.1.220:9090`.
Window: **14:56:30–15:06:30 ngày16/10/2026 (+07)**, cadence60s.

| Kiểm tra | Kết quả |
| --- | --- |
| API | `/v1/telemetry/analyze`, HTTP200, `generate_scenarios=false` |
| Nguồn | Aggregate frontend/checkoutservice theo pack `boutique_otel_app` |
| Queries | Request rate, error rate, latency p95; 3/3 thành công, không retry |
| Dữ liệu | 6 series,66 samples; không query rỗng/lỗi/partial/truncated |
| Quality | passed=true, coverage0.9091, max gap60s, freshness khoảng60s |
| Model | model_effective=dynamic_fit, model_fallback_reason=null |
| Output | 24 feature rows,2 anomaly clusters,2 summaries,0 experiments |
| Source binding | Chưa xác minh; causal_passed=false: unbound telemetry source |

Đây là real telemetry đi qua feature transform/model/pipeline và route thật,
trong một app ASGI in-process cô lập. Collector được cấu hình riêng chỉ cho ba
aggregate queries; client Prometheus không đọc credentials, không Loki, không
legacy-query fallback. Không kiểm chứng cấu hình/factory mặc định hoặc server
đang triển khai. Chọn Dynamic Fit ngay từ đầu, không load frozen candidate.
Hai cluster không chứng minh có fault hay incident thật.

Giới hạn quan sát: feature transform cảnh báo latency p95 được gộp vào
`other__*` vì chưa có declared signal. Cần đối chiếu mapping này trước khi diễn
giải output latency. Audit guard cũng chặn các lần mở file ngoài allowlist;
report chỉ lưu loại denial, không lưu path, nên chưa xác định từng thư viện
đã thử đọc gì. Không nới guard hay chạy lại live để che các giới hạn này.

Không gọi provider, gửi summaries ra ngoài, đọc raw logs/secrets/holdout, load
candidate, chạy fault hoặc sửa lab/scheduler. Lần kiểm này chưa chứng minh
Advisor với provider thật hay A1 hoạt động.

Output cục bộ: `scratch/smoke-prometheus-20261016/live/analysis.json`;
harness và stdout nằm trong cùng thư mục cha. Các artifact scratch không được
commit. Harness đã kiểm offline bằng fixture trước lượt live duy nhất.

API trước đây chỉ nhận số giờ nguyên, tối thiểu1h. Sửa request/schema để nhận
window từ1 phút đến168h và chặn NaN/Infinity; giữ mặc định24h. Bộ test liên quan
đạt30 passed,0 failures/errors. Subset exit1 vì coverage toàn package19.33%
không đạt ngưỡng70%; đây không phải full gate mới. Log:
`scratch/smoke-short-window-tests.txt`.
