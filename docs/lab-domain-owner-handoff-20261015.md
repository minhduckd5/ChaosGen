# Owner cần làm gì cho demo — cập nhật15/10/2026

[Plan hiện hành](demo-working-plan.md) thay checklist chứng thực trước đây.
Không tạo private key, không chọn custody, không ký amendment/H1–H5/freeze hoặc
receipt. Code/tests tiếp tục tự chủ trong project, không chờ các thủ tục đó.

1. **Nguồn để smoke test:** đúng lab/service; cung cấp effective metric/bucket
   config và một window numeric aggregate ngắn đã phân loại/khử nhạy cảm, hoặc
   owner chạy live Analyze và báo output phù hợp. Không gửi secrets/raw records/
   logs/holdout. Source/projector không tự chứng minh origin chỉ bằng hash.
2. **Kiểm Analyze rồi Advisor:** xem quality, số sample/features, model_effective/
   fallback, score/UNKNOWN, provider output và attribution. Dynamic Fit là mode
   bình thường nếu được chọn, không phải frozen candidate. Không chạy fault để
   tìm xem analysis/provider có làm việc hay không.
3. **Browser khoảng5 phút:** mở web/demo-offline/advisor.html bằng Chrome/Edge,
   kiểm desktop/narrow, Tab/focus, enqueue/decision lặp không trùng, export DTO,
   F5 reset. DevTools console không lỗi, không outbound requests/persistent
   storage. Document file/blob download không phải network ra ngoài. Nút bị
   disable sau quyết định là hành vi đúng; conflicting decision được unit test
   kiểm, không cần ép thao tác qua console. Báo ngắn pass/lỗi là đủ.
4. **Trước fault:** xác minh recommendationservice worker .211, Pod/container,
   resource cap/duration<=600s, stop độc lập và recovery; baseline khỏe. Chọn
   lịch A1 sau smoke no-fault. Lỗi thì abort/cleanup trước thử lại.
5. **Backup:** snapshot source/evidence trước đã copy/verify/restore470 files
   sang D:/ChaosGen-Project-Evidence/projector-20261015-76dd042d6525, zero mismatch.
   C: và D: khác disk, chưa là off-host. Bản độc lập ngoài máy hữu ích nhưng
   không phải gate để sửa code, kiểm frontend hoặc chạy smoke demo không fault.

Main telemetry Analyze/Advisor có code thật; advisor.html là trang static riêng.
Các test hiện có chỉ chứng minh phần chạy trong môi trường synthetic; chưa thay
một smoke run live với telemetry/provider của bạn. Không còn việc owner chọn key.
