# Hướng coverage A1 chủ dự án chọn — điều khoản dự thảo chưa ký

Ngày ghi: 2026-10-14, Asia/Saigon. Owner trả lời trực tiếp lựa chọn coverage:
**“Trong phiên, bao gồm toàn bộ query support đến hết recovery; baseline quá khứ
kiểm riêng.”** Lựa chọn này chốt hướng soạn hợp đồng, không ký amendment, không
xác minh attestation và không cấp quyền capture, scoring hay fault.

Tham chiếu đề xuất `lab-domain-coverage-ssh-decision-20261014.md`, SHA256
`2548abea960c5a9e37f63edb02173bbb0b78f4f2ef3886b261df139e6afc0f6e`.
Đề xuất, báo cáo 5b, lineage cũ và source chương trình được giữ nguyên.

## Điều khoản để owner review trước ký

1. **Phạm vi phiên.** Đăng ký trước start/end/phase và support của A1. Với planner
   hiện tại, dùng `coverage_start = min(healthy_support_start,
   min(request.support_start for request in plan_requests(registration)))`, không
   lấy `request.start` là điểm đầu coverage vì nó đã nằm sau lookback. End là
   `max(recovery_end, registration.support_end)`. Bao gồm support của mọi role,
   offset và rolling window; không cắt bỏ phần không được hiển thị trên đồ thị.
2. **Continuity theo policy quan sát.** Observation trước/đầu và sau/cuối phải phủ
   các boundary tương ứng. Cặp kề nhau giữ thời gian tăng, hash chain, source/identity,
   source boundary và audit watermark; gap limit phải được chọn và ký riêng.
   Default 300 giây trong source là reference, chưa được chọn thay owner. Policy
   này không chứng minh health/source ở mọi thời điểm giữa hai observation.
3. **Health và fault phase.** Support khỏe và recovery đạt tiêu chí đăng ký riêng.
   Fault phase giữ coverage nguồn/audit nhưng không gọi là baseline CLEAN. Chỉ
   chấp nhận event đã đăng ký đúng phase, target, actor/approval reference theo
   hợp đồng cuối. Ngoài scope hoặc không đủ evidence đều chặn. Count mutation
   hiện tại không thay cho event identity và không được ignore toàn cục.
4. **Giữ kiểm dữ liệu.** NAR-01..07 và 08a phải hoàn tất trước mọi score. Source
   clock/series thiếu, pipeline refusal/export failure, reset hoặc drift không
   được miễn chỉ vì xảy ra trong fault phase. Giữ điều khoản rerun tối đa một lần
   chỉ khi đủ nguyên nhân độc lập với tác động fault và trước nhìn bất kỳ score.
5. **Typed pipeline_drop.** Coverage phiên không mở rộng chứng cứ trước/sau thành
   continuous effective configuration hoặc end-to-end loss-free. Giữ nghĩa và
   temporal scope của hợp đồng typed cuối; file config hash không chứng minh loaded config.
6. **Baseline quá khứ kiểm riêng.** Nếu có historical certificate hợp lệ, giữ đúng
   source/window/hash/lineage và model binding của nó. Không tự yêu cầu một dải
   gap-free kéo từ baseline đó tới A1 theo lựa chọn này. Không tự xác nhận đã có
   certificate, không xóa gap, không bỏ điều kiện source/model compatibility hay
   các yêu cầu continuous/total của baseline certificate vốn đã ký.
7. **Hệ quả gap.** Gap được chứng minh ngoài support A1 phải khai theo lineage cuối
   và kiểm nguồn phù hợp; không tự hủy chứng cứ quá khứ. Gap chạm support/healthy
   phase/recovery của A1 sẽ chặn window đó. Không backfill hoặc nối bằng một lần
   task chạy lại/gia hạn. Chưa có dữ liệu để kết luận gap hoặc đặt ngày A1 mới.

## Những điểm chưa chốt

| Trường/quyết định | Trạng thái |
| --- | --- |
| Coverage direction | Owner selected: session including all query support through recovery |
| Start/end/phase timestamps của A1 | Chưa đăng ký |
| Gap limit cuối | Chưa chọn/ký; source default 300s không tự thành quyết định |
| Healthy support/recovery thresholds và duration | Chờ tiêu chí cuối |
| Registered event identity/approval/audit schema | Cần review; mutation count chưa đủ |
| Task attestation thực và accepted intervals | UNKNOWN; chưa nhận output/diff |
| Historical baseline certificate và source/model binding | Chưa có reference đã xác minh trong lượt này |
| Candidate/model/scaler/features/threshold đóng băng | Chờ owner xác nhận; không tìm/load/fit model thật |
| Triển khai offline (a)→(b)→(c) | Chưa có lời duyệt trực tiếp; phần trả lời là lời khuyên “quyết định của bạn” |
| Amendment/H1–H5, freeze release và quyền live | Chưa ký/chưa cấp |

Source hiện vẫn fixture-only cho typed capture/scorer. Cần session coverage
admission riêng theo điều khoản cuối; không sửa baseline reconciler nhận chaos,
không dùng audit_coverage đơn lẻ để bỏ source/chain/gap checks, không relabel fixture.
Phần (b) chờ hợp đồng cuối, (c) chờ candidate đóng băng; không coi lựa chọn coverage
này là đã mở hai blocker. Viewer vẫn hoãn. Chuẩn bị SSH stdin không cấp quyền SSH.

Lượt này chỉ ghi một dự thảo local và hash, chưa sửa source hoặc chạy test mới,
không mạng/lab/live/holdout/scheduler/LLM/download/push/restart/inject. Freeze giữ
nguyên. Không append mẫu power lineage hoặc bắt owner điền dữ liệu chưa cung cấp.
Không có runtime/coverage/cleanup Z proof hoặc đo rollback <60s từ dự thảo này.
