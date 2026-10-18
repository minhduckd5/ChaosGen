# Demo chạy đúng — plan hiện hành, 16/10/2026

Mục tiêu: Analyze đọc đúng dữ liệu, model trả kết quả có nghĩa, Advisor xử lý
đúng kết quả đó; sau smoke test không fault mới chạy A1 có stop/recovery.
Đây là demo một owner, DEMO-ONLY, không phải quy trình chứng thực/certification.
Plan này thay các yêu cầu demo cũ về chữ ký, custody, amendment và freeze.

## Đã bỏ và phần thay thế thực tế

| Bỏ khỏi đường demo | Trước đây nhằm bảo vệ gì | Giữ lại ở mức cần thiết |
| --- | --- | --- |
| Ed25519, private key/custody, independent public-key anchor | Chứng minh quyền ký và phát hiện thay payload sau duyệt | Owner vận hành phiên của mình; config/hash/log để đối chiếu phiên bản |
| Ký D4/D5/D7, H1–H5, DEMO-ONLY và named freeze release | Gắn quyết định với phiên bản và phạm vi chạy | Một cấu hình phiên rõ target/duration/model; dừng nếu cấu hình thực khác |
| Chữ ký projection/audit handoff, projector authentication | Chứng thực actor/origin và ancestry | Saved responses/hash và projector xác định; không tuyên bố source authenticated |
| Receipt/biên bản/chữ ký cho từng bước nhỏ | Hồ sơ truy nguyên chi tiết | Giữ output/test/log hữu ích; không bắt tạo manifest hay chạy lại full gate vì sửa docs |
| Scheduler attestation kéo dài, continuity giữa các phiên như điều kiện demo | Chứng minh coverage theo giao thức cũ | Quan sát đúng cửa sổ telemetry thực dùng; thiếu dữ liệu thì UNKNOWN/dừng |
| Đo/chứng minh bounds riêng từng role theo protocol nghiên cứu | Bảo vệ kết luận có độ chặt cao | D1/D2 gọn dưới đây; ghi rõ giới hạn DEMO-ONLY |

Đây là quyết định đã được user chốt; không xin xác nhận lại cho từng dòng.
Không gỡ API authentication, credential protection, HITL của thao tác fault,
fixture isolation hoặc strict certification/scoring của các route khác.

## D1/D2 gọn

1. Lấy metric/type/bucket layout từ cấu hình đang chạy, đối chiếu labels, đúng
   service/UID; histogram phải có finite buckets và +Inf, bucket/count nhất quán.
   Không đoán inventory từ những series tình cờ còn trả về.
2. Một lần quan sát read-only khoảng10 phút, cadence theo cấu hình hiện hành
   (source default60s). Kiểm timestamps hợp lệ/tăng, đủ warmup và số điểm liên
   tiếp mà feature transform thực sự cần, missing/reset và độ trễ/gap quan sát.
3. Giữ quality defaults hiện có làm điểm xuất phát; chọn khoảng age/gap demo từ
   cadence và số đo ngắn, có margin nhỏ được ghi cùng config. Nếu nguồn stale,
   thiếu hoặc reset thì sửa nguồn/UNKNOWN, không nới bounds để che lỗi. Không
   coi số đo ngắn là worst-case hoặc kế thừa mặc định HTTP cho mọi nguồn một
   cách im lặng. Không yêu cầu một chiến dịch đo/chứng minh độc lập từng role.
4. Giữ thiếu input/UID lạ là UNKNOWN và tie threshold là âm; không biến dữ liệu
   fault thành CLEAN, không quảng bá demo thành certified.

Đây là plan giản lược, chưa phải thay đổi runtime validator. Strict fixture-only
lab quality/admission modules không tự trở thành adapter thật bằng sửa docs.
Không buộc pipeline Analyze/Advisor thông thường đi qua protocol lab cũ.

## Đường ngắn nhất đến demo thật

1. **Dùng luồng hiện có trước:** `/v1/telemetry/analyze` gọi
   `run_gui_analysis_pipeline`: live/export collector → features → model →
   summaries → Advisor. Đừng viết lại collector/model/Advisor đã có.
2. **Smoke Analyze không fault:** trên nguồn lab/aggregate đã phân loại phù hợp,
   dùng window ngắn, `generate_scenarios=false`. Kiểm source/window, samples,
   quality, model_effective/model_fallback_reason, feature rows và output. Nếu
   muốn dùng model frozen thì phải đúng model đó; Dynamic Fit là mode khác,
   không được báo nhầm là candidate frozen đã chạy. Không đọc/load candidate
   thật hoặc holdout/test partitions ngoài phạm vi user đã nêu.
3. **Smoke Advisor:** cùng summaries, provider/model được cấu hình; kiểm output
   schema và attribution đúng service, lỗi provider hiện rõ. Đề xuất chỉ là
   đề xuất; không inject/arm tự động. Backend API có thể stage pending queue,
   nên test bằng phiên riêng và không dùng force để ghi đè việc chưa duyệt.
4. **Nếu demo cần frozen lab scorer riêng:** tận dụng loader/collector hiện có,
   viết phần chuyển đổi schema tối thiểu còn thiếu. Lab route fixture/certification
   không phải flow live đã hoàn tất. Kiểm feature layout/group/UID/model version,
   giữ arithmetic/threshold và không refit candidate để cho ra kết quả đẹp.
5. **A1 sau khi smoke ổn:** recommendationservice trên worker .211, đúng Pod/
   container/cgroup, fault tối đa600s, resource cap theo target thực; baseline
   khỏe, script dừng độc lập và cleanup/recovery dùng được khi mất API/network.
   Một fault tại một thời điểm; lỗi/target lệch/cleanup không rõ thì abort.
   Lưu config, log và kết quả. Chọn lịch khi đường này chạy được; không giữ lịch
   20–21/10 hay đích scheduler23/10 như một yêu cầu.

Code và test cục bộ tiếp tục tự chủ trong project. Thu dữ liệu thật theo policy
nguồn/aggregate, không secrets/raw records/logs; fault thật cần đúng target và
stop/recovery đã sẵn sàng. Plan này không tự chạy fault hoặc sửa scheduler.

## Trạng thái đúng theo source

- Double-check18/10: hai service không có restart mới trong12–16/10; container
  start từ20/09, limit CPU/RAM và generation khớp06/10. Tuy nhiên memory median
  thấp hơn train10,61% (recommendation)/22,61% (productcatalog); cảnh báo87,17%/
  55,19% tái hiện, không thấy lỗi số học memory/saturation trong đối chiếu raw.
  Giữ model/threshold, chưa refit hoặc kết luận FPR. Xem
  [kiểm metadata, distribution và độ nhạy](candidate-drift-double-check-20261018.md).
- Đã sửa evidence Advisor và replay riêng phiên1: frontend chấm được6014/6016
  rows, tổng coverage99,8882%; model/hash không đổi, không fallback. 9router thật
  chọn21 evidence IDs hợp lệ trong7 summaries,0 unsupported selection,3 abstain.
  Output mới bị giới hạn schema, không tương đương phép kiểm prose tự do cũ.
  HTTP consistency mới chỉ mở eligibility demo, không chứng minh pipeline không
  co-loss. Recommendation vẫn cảnh báo87,17%, productcatalog55,19%; chưa thể gọi
  false positive nếu chưa biết khoảng lab bình thường. Xem
  [báo cáo replay và tỷ lệ từng entity](candidate-evidence-retest-20261016.md).
- Đã hoàn tất hai phiên candidate thật: sau holdout rồi168h có ngoại lệ riêng.
  Model hash/version khớp, không refit/fallback, coverage chấm được90,80%/90,78%.
  9router openclaw-full trả output thật nhưng còn claim error/latency không có
  căn cứ trong input. Chưa chạy fault; chưa kiểm server đang triển khai/browser
  acceptance. Xem
  [kết quả và bước tiếp](candidate-two-session-results-20261016.md).
- Main Analyze/Advisor có implementation thật, không phải chỉ advisor.html.
- Main Analyze hỗ trợ live/export và model load hoặc Dynamic Fit; Advisor gọi
  provider thật khi được bật. Việc có code không chứng minh runtime đang khỏe.
- advisor.html là static synthetic UI riêng; model/provider/telemetry không nối.
- Full synthetic gate gần nhất1978 passed/5 skipped,0 failures/errors,
  coverage74,8037%, code `808ba20`; không phải live proof.
- Route lab frozen/demo A1 vẫn thiếu integration/runtime test; mock-signature
  module chỉ là test protocol cũ, không có caller trong production pipeline.
- Smoke Analyze read-only ngày16/10 đã chạy trên Prometheus lab:3/3 queries,
  66 samples,24 feature rows,HTTP200,Dynamic Fit không fallback. Chạy qua route
  ASGI cô lập với collector giới hạn aggregate, chưa kiểm server đang triển khai.
  Quality đạt nhưng source binding chưa xác minh; chưa gọi provider/chạy fault.
  Chi tiết và giới hạn tại [kết quả smoke](analyze-smoke-20261016.md).
- Kiểm lại main pipeline:14 tests GUI Analyze/Advisor integration passed,
  0 failed/errors, export tự dựng và FakeProvider. Diagnostic log tại
  `scratch/demo-simplification-main-pipeline-check.txt`; subset exit1 do coverage
  toàn package, không phải assertion failure; không gọi đây là full gate mới.

Browser acceptance: owner mở HTML, check nhanh layout/narrow/keyboard/enqueue/
decision/export/reload và console/storage/outbound network. Ghi ngắn kết quả
hoặc báo lỗi là đủ, không cần receipt ký. Browser tool đang bị file-URL policy
chặn; không tìm cách đi vòng. Backup D: của snapshot trước đã copy/verify/restore
470 files; không biến việc backup/key/browse thành điều kiện chặn sửa code.
