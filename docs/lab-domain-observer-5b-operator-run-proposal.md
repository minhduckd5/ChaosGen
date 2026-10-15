> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# Gói 5b operator-run — đề xuất thu hẹp, chưa duyệt triển khai

Ngày: 2026-10-12, Asia/Saigon. Tham chiếu bản đầy đủ
`docs/lab-domain-observer-5b-plan.md`, SHA256
`4f8a29268257c3a36c4e20991be055cade01a86a320e44de516edede09b56c2a`.
Bản đó và báo cáo/index đã review được giữ nguyên. Không có script mới trong
lượt này; freeze, amendment và H1–H5 vẫn chưa ký. Viewer hoãn sau 5b.

## Kết luận và điều kiện

Operator-run phù hợp để giảm phần điều phối và bằng chứng danh tính, nếu chủ dự án
chấp nhận nguồn do operator khai thay cho chữ ký mật mã có thể kiểm độc lập.
Giữ đầy đủ allowlist, projection phía nguồn, giới hạn byte/thời gian, BEFORE/AFTER,
hash/code binding, phán quyết chất lượng trước điểm và các cổng an toàn A1.
Đây là giảm phạm vi triển khai, không phải bằng chứng tương đương bản đầy đủ.

Bản 27–44 giờ vốn đã không cho Codex giữ credentials. Script operator-run vẫn có
transport thật để gọi kubectl/HTTP khi operator chạy; bỏ adapter điều phối live
trong observer, không bỏ mọi transport. Không viết bộ ký/xác minh chữ ký, SSH client,
dịch vụ projector thường trú hay tích hợp credentials vào môi trường AI.

Source hiện tại: `admit` trong `lab_domain_observer.py` và builder/exporter trong
`lab_domain_metadata.py` đều từ chối context ngoài fixture. Vì vậy không thể đưa
file thật vào đường hiện có, đổi nhãn thành synthetic_fixture rồi coi là live proof.
Phải có importer và admission được review riêng trước A1. Nếu hợp đồng cuối bắt
buộc chữ ký mật mã, phương án không chữ ký vẫn bị chặn cho tới khi sửa hợp đồng;
owner_confirmed=true trong JSON không thay được quyết định của chủ dự án.

## Phân công và luồng đề xuất

1. Codex soạn source và kiểm bằng dữ liệu tự dựng trong worktree offline; không chạy
   các lệnh đọc thật, không nhận kubeconfig/private key/token/raw inspect/config.
2. Operator review hash script, phạm vi và binary/tool identity; tự chạy trên máy
   của mình và VM với credentials của mình, chỉ sau quyền riêng và mốc cho phép.
3. Reader chiếu trong tiến trình operator, chỉ ghi projection theo schema; không
   lưu raw, env, annotation, secret, config nội dung, HTTP headers hoặc stderr thô.
4. Operator giữ nguyên output, tính hash và khai trực tiếp qua kênh duyệt của mình:
   run/phase/challenge, hash script/output, cửa sổ chạy, target và kết quả/timeout.
   Không dùng một JSON tự khai như bằng chứng xác thực actor.
5. Importer tương lai chỉ đọc file projection được chủ dự án nêu cụ thể cùng hash;
   không mở đường mạng. Kiểm schema/budgets/hash/UID/config/phase/window, quyết định
   admission rồi lưu hai mirror bất biến. File chứa dữ liệu ngoài allowlist bị từ chối.

Tên provenance đề xuất là operator_supplied_projection; không giả nhận chữ ký hoặc
tự chứng nhận CLEAN. Hash chứng minh toàn vẹn từ mốc owner xác nhận hash, không
chứng minh nội dung đúng, ai thu hay đã bị sửa trước mốc đó. Sự độc lập của quan sát
giảm vì operator vừa vận hành vừa cung cấp bằng chứng; phải khai giới hạn này.
Demo-only không tự miễn cổng dữ liệu/source/safety; strict certification không được
sửa ngầm. Việc chấp nhận route này cho A1 cần gắn với hợp đồng/amendment cuối.

## Phạm vi tối thiểu và giờ kỹ sư

| Phần đề xuất / file | Kiểm synthetic bắt buộc | Giờ |
| --- | --- | --- |
| `scripts/read_lab_domain_metadata.py`, `chaosgen/ingestion/lab_domain_read_policy.py`: named kubectl GET, HTTP GET và projector dùng lại | Exact resource/host/path; POST/config/list/watch/exec/redirect/proxy/shell bị từ chối; secret canary không ra output | 4–6 |
| `scripts/read_lab_vm_metadata.py`: reader cố định chạy cục bộ trên .220 do owner vận hành | Tên container/path cố định; image digest, config hash; không env/inspect/config dump; identity đổi bị từ chối | 3–5 |
| `chaosgen/ingestion/lab_domain_reader_deadline.py`: supervisor/byte budgets của reader | Process treo, chậm và stderr flood; thời gian dừng/reap đo được với child tự dựng, không mạng | 3–5 |
| `chaosgen/ingestion/lab_domain_operator_import.py`, CLI importer riêng: hash-bound offline admission/mirror | Wrong phase/run/challenge/code/window/hash; stale/duplicate/partial mirror; không nâng fixture thành live proof | 3–5 |
| Test reader/importer và cập nhật guard đúng child synthetic cố định | Target + suite Python đầy đủ, coverage >=70%; admission fixture cũ giữ nguyên | 3–5 |
| Handoff/runbook và review ranh giới dữ liệu | Owner thao tác thủ công; phân biệt code/test, nguồn do owner khai và live acceptance | 2–3 |
| **Tổng** | **Source, fixture, review offline** | **18–29** |

Ước lượng mới giảm 9–15 giờ khi so cận tương ứng với 27–44 giờ (khoảng một phần ba).
Hai khoảng còn giao nhau; không bảo đảm một lần thực hiện cụ thể sẽ tiết kiệm đúng
số đó. Đây là phân rã kỹ thuật chưa triển khai, không phải thời gian đo được hay ngày
hẹn. Giả định dùng lại projector/envelope, một runtime đã có, không dependency mới,
không cơ chế ký, không remote SSH wrapper và không dịch vụ thường trú.
Việc owner thao tác, quyền/setup thật, catalogue closure, amendment, attestation,
cleanup Z và nghiệm thu thật nằm ngoài 18–29 giờ. Không dời giờ của operator vào
nhãn “đã tiết kiệm” hoặc coi A1 tự mở sau khi code xong.

## Những gì giữ và mất

| Giữ | Bằng chứng/phần vận hành bị mất hoặc chuyển sang owner |
| --- | --- |
| Exact GET, scope, projection, timeout và byte caps | Observer không kiểm được môi trường thực thi/transport của owner |
| BEFORE/AFTER do owner thu riêng, đối chiếu UID/image/config | Không tự reacquire; thời gian và nơi thu vẫn do owner khai |
| Code/output hashes, challenge, window, immutable claims | Không có chữ ký độc lập chứng minh signer hoặc origin; hash không chống sửa trước khi owner công bố |
| VM metadata reader và review config binding | Owner phải tự chạy tại VM; không bỏ VM reader bằng một dòng khai image tag |
| Quality trước điểm, giới hạn rerun, mọi cổng A1 | Thiếu bằng chứng bắt buộc vẫn chặn, không dùng manual override cho UNKNOWN |

Reader vẫn cần supervisor thực, không chỉ request-timeout hoặc đo sau callback.
Giữ đề xuất 10s/read, 120s/pass, 64 reads, 1MiB/projection, 8MiB tổng; giới hạn raw
và stderr trước projection. Overshoot dừng/reap mục tiêu <=1s phải đo bằng child
cục bộ tự dựng trước promotion, rồi owner xác minh reader thật theo quyền riêng.
Timeout không được nhập một file success đã có từ lần trước. Không tự retry.

VM đọc hash file mount không đủ chứng minh effective config đã được tiến trình nạp;
binding đó vẫn phải được review hoặc để unknown. Cờ Prometheus chỉ là ba boolean
được chiếu, không `/api/v1/status/config`; đối chiếu hiện tại không loại trừ sửa lịch sử.
Client allowlist không thay được ACL đọc/ghi ở nguồn hoặc TLS identity thực.

## Quyết định còn chờ và giả thuyết kiểm

Chủ dự án cần chấp nhận route nguồn do operator khai và duyệt triển khai offline
18–29 giờ nếu chọn phương án này; chưa có quyền đó trong lượt đánh giá hiện tại.
Mọi lần đọc thật/helper setup/RBAC vẫn cần phạm vi riêng, sau 2026-10-12 12:00 +07
và điều kiện freeze/holdout liên quan. Mốc giờ không tự cấp quyền. Không LLM, push,
scheduler, restart hay inject từ đề xuất này.

Giả thuyết: reader cố định không xuất trường bí mật và dừng được khi nguồn treo;
importer không nâng dữ liệu thiếu/UNKNOWN thành đủ điều kiện A1. Negative fixtures
và measured child cancellation là evidence offline; owner-run source proof là
evidence riêng. Blast radius bản nháp này chỉ là tài liệu local. Nếu reader thật lỗi,
owner dừng đúng tiến trình reader, giữ failed output và không bắt đầu A1; không
dừng collector/service. Cleanup Z của stress là quy trình khác, chưa có cận dừng
<60s được chứng minh. Có thể bỏ/revert tài liệu local; không có rollback hệ thật.
