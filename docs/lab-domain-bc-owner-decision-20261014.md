# Quyết định demo hiện hành — cập nhật15/10/2026

User chốt demo một người dùng: project hoạt động đúng, không dùng quy trình
chứng thực. [Plan hiện hành](demo-working-plan.md) thay các scope/requirements
cũ ở file này; chi tiết cũ giữ trong Git và report kiểm chứng lịch sử.

- Bỏ Ed25519, private key/custody, public-key anchor và mọi gate chữ ký demo.
- Bỏ ký amendment D4/D5/D7, H1–H5, DEMO-ONLY và named freeze release. Đây từng
  là cơ chế provenance/authority/versioning; giờ dùng config/hash/log đơn giản.
- D1/D2 dùng cấu hình đang chạy + một quan sát ngắn, giữ input/clock/bucket có
  nghĩa; không yêu cầu chiến dịch chứng minh riêng từng role cho demo.
- D4 giữ đủ warmup/lookback/recovery theo feature transform thực, không cộng
  660s hai lần; D5 chỉ rerun sau cleanup và sửa lỗi, không auto retry fault.
- D7 giữ kiểm thiếu/stale/gap của dữ liệu dùng để phân tích; không yêu cầu
  scheduler attestation/chain audit dài ngày để demo được chạy.
- Giữ target recommendationservice worker .211, fault cap600s, resource cap,
  stop/recovery độc lập và dữ liệu ngoài holdout/test/real records bị loại trừ.
- Giữ DEMO-ONLY, frozen model/threshold khi mode đó được chọn, UNKNOWN cho thiếu
  input/UID lạ. Không nới strict certification hoặc bỏ auth/HITL production.

Không chờ giấy ký/custody để viết hoặc test code. Lịch A1 chọn sau smoke Analyze
và Advisor không fault; chưa có lịch thay thế và chưa chạy A1 trong lượt này.
Main live Analyze/Advisor đã có implementation; lab frozen route là nhánh riêng.
