# Hợp đồng demo tối thiểu —15/10/2026

Thay draft chứng thực cũ theo yêu cầu trực tiếp của user. Xem
[plan hiện hành](demo-working-plan.md). Không còn yêu cầu ký, key custody,
public-key pin hoặc signed amendment/projection/audit handoff.

## Trước phân tích

- Ghi source/window/service, model mode/version, feature layout và config đang
  dùng. Đúng UID khi route/model phụ thuộc UID; không alias source/target.
- Kiểm metric/type/bucket từ effective config, count/+Inf consistency, timestamps,
  đủ warmup/sample và missing/stale/reset. Quan sát ngắn để chọn demo defaults,
  không tự nhận worst-case/certification. Thiếu input → UNKNOWN/giải thích lỗi.
- Hash/log/test để đối chiếu phiên bản; không cần hồ sơ có chữ ký.
- Frozen mode không tự fit/đổi threshold; Dynamic Fit của Analyze thông thường
  phải được báo đúng mode, không giả thành kết quả frozen candidate.

## Trước fault A1

- recommendationservice worker .211, xác minh Pod/container/cgroup thực.
- Resource cap, fault duration tối đa600s, baseline khỏe và monitor đang chạy.
- Có stop độc lập khỏi đường API/network bị fault; cleanup/recovery rõ ràng.
- Không tác động holdout/test partitions, dữ liệu hoặc candidate thật ngoài
  phạm vi đã nói; một fault tại một thời điểm; abort khi target/health lệch.

Không có nghi thức freeze/chữ ký. Owner chọn run bình thường sau smoke no-fault;
API auth/HITL, runtime safety và strict certification route khác vẫn giữ nguyên.
Schema/code lab fixture cũ chưa được sửa thành một live adapter trong lượt docs
này; không dùng mock-signature checker làm gate bắt buộc cho flow demo mới.
