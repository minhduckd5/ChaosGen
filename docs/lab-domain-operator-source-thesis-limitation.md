# Đoạn giới hạn nguồn đề xuất cho luận văn

Đây là snippet riêng; Codex chưa sửa file luận văn.

Trong đường thu metadata operator-run, người vận hành tự thực thi các bộ đọc đã
review bằng tài khoản của mình và cung cấp projection cùng SHA256, thời gian và
reference phiên. Provenance `operator_supplied_projection` thể hiện nguồn do
operator khai, thay vì chữ ký hoặc attestation độc lập của quá trình thu. Hash và
mirror bất biến bảo vệ toàn vẹn kể từ thời điểm hash được công bố; chúng không
chứng minh ai thu, nội dung đúng với nguồn hoặc không bị sửa trước thời điểm đó.
Vì cùng một người vận hành hệ thống và cung cấp bằng chứng, mức độc lập của quan
sát giảm; kiểm schema, UID/config, BEFORE/AFTER và chất lượng không loại bỏ giới
hạn này. Code/test synthetic chưa chứng minh transport hoặc dữ liệu thật.

Hash file cấu hình và mount/image identity của collector không tự chứng minh
process đã nạp đúng bytes đó. Projection ba cờ Prometheus tại thời điểm thu không
loại trừ can thiệp lịch sử. Theo compose đã review, remote-write receiver và
lifecycle được bật; guard IP nguồn hạn chế các địa chỉ được tới cổng, không phân
biệt đọc và ghi. Không có bằng chứng ở review này rằng chức năng đó đã bị lạm dụng;
nhãn baseline CLEAN không dựa vào việc cổng chặn ghi. Effective flags/config,
digest image và continuity vẫn cần evidence riêng trước tuyên bố nguồn tương ứng.

Metadata admission có scope riêng và giữ `fit_certified=false`,
`capture_authorized=false`, `scoring_allowed=false`. Nó không thay chữ ký amendment,
gia hạn attestation, cleanup Z, release freeze hoặc kiểm NAR/consumer của A1.
