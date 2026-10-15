# D1/D2 gọn cho demo —15/10/2026

[Plan hiện hành](demo-working-plan.md). Không còn lịch đo/chữ ký/custody hoặc
một chiến dịch chứng minh từng role như điều kiện chạy demo.

1. D2: lấy danh sách metric/type/labels/buckets từ effective config của source,
   đối chiếu đúng service/UID; finite buckets/+Inf và count phải nhất quán.
2. D1: một quan sát read-only khoảng10 phút theo cadence cấu hình. Kiểm clock,
   sample count/warmup, missing/reset, age/gap; chọn defaults demo có margin nhỏ
   từ số đo đó và ghi ngắn trong config. Nguồn stale/thiếu thì sửa hoặc UNKNOWN,
   không nới bound để che. Không kế thừa HTTP bounds ngầm cho nguồn khác.
3. Đủ cho verdict có nghĩa, không phải chứng minh worst-case hoặc certified.
   Không dùng dữ liệu A1 để tinh chỉnh frozen candidate/threshold.

Owner hoặc công cụ thu từ nguồn đã được phân loại; Codex làm code/kiểm aggregate
đã khử nhạy cảm, không đọc credentials/raw records/logs. Saved-response projector
đã có để tránh tự khai projection/bytes/rows; các validator15-role cũ là công cụ
protocol chặt hơn, không bắt buộc cho main Analyze/Advisor hoặc demo gọn.

Không đo thật hay đổi runtime quality defaults trong lượt sửa plan. Source/model
adapter chọn theo flow hiện có; baseline/certification strict giữ nguyên.
