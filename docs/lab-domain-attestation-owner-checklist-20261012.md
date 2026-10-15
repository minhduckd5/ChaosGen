# Attestation: checklist metadata và diff điều kiện — chưa chạy/chưa áp dụng

Ngày: Thứ Hai 2026-10-12, Asia/Saigon (+07). Owner giữ quyền vận hành/scheduler.
Không query task, export task thật, đọc capture/log/holdout, sửa scheduler hay
kích hoạt capture trong lượt này. Việc chuẩn bị không ký amendment hoặc release freeze.

**Cập nhật sau review15/10 — lịch DEFERRED:** các slot20–21/10 và mốc18–19/10
đã được Codex rút ở mức thiết kế, chưa có ngày thay thế. Đích23/10/P24D và các
diff/ngày bên dưới chỉ còn minh họa lịch sử, không phải candidate để owner áp dụng.
Chờ kế hoạch/evidence D1/D2 và readiness/code scopes rồi lập future windows mới,
tính lại đích/Duration từ StartBoundary thật trước diff/approval riêng. Không
query, áp, bật/tắt hoặc Run task để thực hiện quyết định tài liệu này.

Ghi cũ tại `.codex/plans/lab-domain-attestation-extension-decision-20261009-draft.md`
mô tả Task “ChaosGen Baseline Attestation”, StartBoundary 2026-09-29 23:06:02 +07,
Interval PT2M, Duration P14D, StopAtDurationEnd true, EndBoundary trống. Đây là
ghi ngày 09/10, không phải kiểm chứng task hiện tại. Mốc hết hạn dự kiến là
2026-10-13 23:06:02 +07. Không khẳng định task hiện nay vẫn P14D, P24D hoặc Ready.

Mục tiêu lịch sử đã rút: bao phủ tới **2026-10-23 23:06:02 +07**, khi đó còn chờ
ghim registration/query support thật, diff thật và quyền ghi riêng. Lịch và
buffer đã có lựa chọn thiết kế ngày15/10 ở trang quyết định; chưa ký/thực thi.

**Lịch sử — kế hoạch ngày12/10, không còn hiệu lực:** owner từng ưu tiên xác minh
sau12:00 và hoàn tất trước18:00 ngày12/10 nếu được duyệt và khả thi, để còn
29h06m02s trước hạn repetition **13/10 23:06:02 +07**. Hạn này đã qua; snapshot
14/10 15:17:10 +07 ghi nhận repetition đã hết và chưa gia hạn tại lúc đọc.
**Khoảng đệm29h06m02s không còn.** Đây không phải kiểm chứng trạng thái task hiện
tại hoặc accepted coverage; chưa đọc lại scheduler. Gia hạn chỉ có hiệu lực
tương lai, không bù gap lịch sử. Kế hoạch cũ không cấp quyền đọc live/lab hoặc
chứng minh lịch scheduler đã được áp dụng.

**Làm rõ thiết kế14/10: đích23/10 chỉ có điều kiện.** Trước chốt diff gia hạn,
owner ghim support windows đầy đủ của A1 và latest A2 nếu giữ quyền retry, mỗi
attempt gồm660s pre-support,660s recovery theo amendment D4 và toàn implicit
query support. A2 support không chồng A1; không cộng660s hai lần vào boundary
đã gồm nó. Đích phải phủ cả attempt cuối còn được phép và buffer owner chọn cho
observation bao phủ boundary cuối, read-back/verify. Không chỉ so với cuối A1.
Nếu latest A2 end/buffer chưa ghim, chưa chứng minh23/10 đủ; chọn đích muộn hơn
qua quyết định owner trước áp dụng. Duration tính từ StartBoundary thật tới đích
đã chọn: P24D dưới đây chỉ ứng với đích23/10 và Start29/09 cùng instant/offset.
A2 trượt khỏi cửa sổ/accepted coverage đã đăng ký bị chặn, phải review/re-register
trước thu; gia hạn tương lai không backfill gap. Trang quyết định chốt thiết kế
ngày15/10: A1 ngày20/10, A2 có điều kiện ngày21/10, envelope13:00–15:00 mỗi ngày,
fault14:00/600s và buffer cuối30 phút. Đây là lựa chọn thiết kế của Codex theo
yêu cầu lập plan; owner chưa ký amendment hay duyệt candidate scheduler, chưa
cấp quyền ghi. Với envelope đó, cuối A2
cộng buffer là21/10 15:30 +07, sớm hơn đích23/10 23:06:02 +07 là2 ngày7 giờ36
phút2 giây; đây chỉ là kiểm số học. Cần tính lại từ registration/query support
thật và giữ D5 trước dùng slot A2. Trạng thái/snapshot task đã quan sát nằm trong
`docs/lab-domain-bc-owner-decision-20261014.md`; checklist ngày12/10 không phải
kiểm chứng scheduler hiện tại hay accepted interval coverage.

Mốc chuẩn bị thiết kế cũ đã rút: owner áp dụng diff đã được duyệt riêng, verify read-back,
NextRun và ít nhất một run tự nhiên trước **18/10 18:00 +07**, để còn thời gian
xử lý sai lệch trước go/no-go19/10 18:00. Chưa đạt thì review lại lịch; không
tự Run hoặc rút verification. Accepted observations phải bao đầu envelope A1
13:00 ngày20/10 và mọi support đã ghim; run tự nhiên trước đó không tự chứng minh
continuity. Đích23/10 là headroom scheduler, không cho trượt lịch tự động hoặc
bắt buộc accepted coverage tới23/10 cho session hiện tại. Continuity của session
theo từng attempt boundary đã ghim ở trang quyết định; lựa chọn thiết kế15/10
thay yêu cầu continuity xuyên đêm trước đó. Khoảng15:00 ngày20/10 tới13:00 ngày21/10
là22 giờ: gap hoàn toàn ngoài support không tự chặn A2, nhưng fresh BEFORE,
identity/source đúng pins và signed audit handoff từ A1 terminal vẫn bắt buộc.
Gap240s là hard bound với tolerance0s;240.001s deny, không dùng D3 epsilon.
Không tự stop/disable task giữa attempts hoặc khi session xong. Amendment chưa ký.
Fault vẫn600s: tại giờ bắt đầu14:00, giới hạn hình học trước15:00 trừ660s recovery
là49 phút, không phải98 phút và không phải quyền tăng duration. Gap lịch sử sau
13/10 không được backfill; support A1 phải hoàn toàn sau gap và được kiểm riêng.

## 1. Xác minh bằng metadata, không chạy task

- Owner chọn đúng task qua Task Scheduler UI hoặc tool read-only theo quyền đã
  duyệt; ghi exact TaskPath + TaskName. Không chọn task đầu tiên theo fuzzy match.
  Nếu identity không khớp, dừng đề xuất ghi và giữ nguyên task.
- Giữ export XML gốc trong nơi owner quản lý, ngoài nguồn dữ liệu AI; tính SHA256
  và lưu dấu thời gian. Không gửi XML thô, action arguments, account ID, mật khẩu,
  env hay nội dung capture cho Codex. Hash/export không đòi quyền sửa task.
- Owner tạo projection đóng bên dưới. Codex chỉ review projection đã khử bí mật,
  hash và diff hai trường; không cần raw export hoặc credentials.
- Không dùng Run/Start-ScheduledTask, capture_once, test scheduler, restart/stop,
  bật/tắt task hay đăng ký lại task để “xác minh”. Thiếu quyền xem được báo nguyên trạng.

## 2. Allowlist projection để owner review

| Nhóm | Trường được ghi trong projection | Giới hạn |
| --- | --- | --- |
| Observation | schema/version, observed_at với offset, nguồn clock/timezone của host scheduler, task identity, export_sha256 | Không sửa hoặc backdate observed_at |
| Task state/info | Enabled, State, LastRunTime, NextRunTime, LastTaskResult numeric, NumberOfMissedRuns | Task-info-only, không event log/capture output |
| Triggers | số lượng, stable ID/index và loại; Enabled; StartBoundary/EndBoundary; Repetition.Interval/Duration/StopAtDurationEnd; RandomDelay nếu có | Ghi đầy đủ trigger metadata liên quan; không tự áp cùng diff cho mọi trigger |
| Settings | StartWhenAvailable, MultipleInstancesPolicy, ExecutionTimeLimit, RunOnlyIfLoggedOn nếu có trong mô hình đọc, điều kiện idle/power và các cờ enabled liên quan | Không tự chuẩn hóa missing thành false; logon semantics thực đọc từ principal metadata tương ứng |
| Principal | LogonType, RunLevel; fingerprint subtree principal do owner tính | Không chuyển UserId/GroupId/account/credential |
| Actions | số action, loại action, fingerprint subtree Actions do owner tính | Không command/arguments/working-directory thô; hash không chứng minh action đúng |
| Comparison | fingerprint XML còn lại sau khi loại đúng hai node được phép sửa; fingerprint source-binding/script do owner cung cấp nếu đã có | Hash-only, không mở script/data/secrets của task để suy ra |

Projection phải nêu unknown cho trường không đọc được, không dùng tên trường giả
như property Windows thật. Ví dụ “RunOnlyIfLoggedOn” là giá trị suy từ LogonType/UI
nếu có, không yêu cầu một node XML không tồn tại. Dùng đúng namespace/schema thực
của export để chọn trigger và node. Không enumerate task khác hoặc full environment.
Thông tin đọc nguồn scheduler local là metadata; không đồng thời chạm .220/K3s.

Ready, LastTaskResult=0 hoặc một LastRunTime gần đây không chứng minh mọi capture
thành công hay coverage liên tục: action pythonw có thể còn child behavior.
Nếu cần bằng chứng gap/coverage, owner cung cấp summary được duyệt theo bước riêng;
không đọc raw log/evidence trong checklist này. Gia hạn không sửa khoảng trống đã xảy ra.

## 3. Diff chỉ được tạo sau projection thật

Điều kiện trước diff: exact task/trigger đã xác định; Interval đúng kỳ vọng; clock
và offset được xác minh; StopAtDurationEnd đã true; action/principal/settings/source
binding đúng và được owner giữ nguyên. Nếu bất kỳ điều kiện nào sai/unknown, nêu
blocker; không sửa thêm trường cho đủ điều kiện.

| Node dưới đúng trigger đã chọn | Giá trị cũ | Giá trị đích đề xuất |
| --- | --- | --- |
| Repetition/Duration | Lấy từ export thật, không suy từ ghi cũ | Tính từ StartBoundary thật tới đích mới sau khi owner chốt future windows/buffer |
| EndBoundary | Lấy từ export thật, có thể absent/empty | Đích mới được review riêng; chưa có candidate hiện hành |

Đối chiếu ví dụ lịch sử đã rút: nếu StartBoundary thật vẫn **2026-09-29T23:06:02+07:00**, duration tới đích23/10 tương ứng là
**P24D** (24 ngày). Chỉ trong trường hợp export cũng khớp ghi cũ, diff mẫu là:

```diff
- <Duration>P14D</Duration>
+ <Duration>P24D</Duration>
- <EndBoundary></EndBoundary>
+ <EndBoundary>2026-10-23T23:06:02+07:00</EndBoundary>
```

Đây là minh họa hai node, **không phải XML export thật, task runnable, diff đã ký
hay lệnh apply**. Nếu node EndBoundary absent, thao tác dự kiến là thêm node đúng
vị trí/schema; nếu đã có giá trị, thay đúng node đó. Không tự thêm một trigger mới.
Nếu StartBoundary khác, tính duration mới từ các instant có offset rõ ràng và
review lại; không ép P24D. Không kéo lịch hiện có dài hơn mục tiêu về sớm hơn.
Nếu hai giá trị đã ở đích thì no-op; nếu Duration/EndBoundary đang mâu thuẫn,
không coi đó là gia hạn idempotent thông thường.

Giữ nguyên: StartBoundary, Interval PT2M nếu đó là giá trị thật đã review,
StopAtDurationEnd true, trigger identity/type/count, action/arguments/working dir,
principal/logon/run level, Hidden, power/idle/instance/retry/execution-limit settings,
task identity và source binding. Không gia hạn cửa sổ baseline training/holdout,
đổi fingerprint nguồn hoặc cho dữ liệu fault/recovery vào CLEAN tự động.

Owner tạo candidate XML/diff cục bộ từ export gốc, tính hash candidate và cung cấp
diff projection trước/sau. So sánh cây XML theo namespace, thuộc tính và text để
phát hiện mọi thay đổi ngoài hai node; thay đổi spacing/serialization không được
dùng để che đổi Actions/Principal/Settings. Không gửi các subtree thô có thể chứa
bí mật. Codex review hash/projection có giới hạn: không chứng minh candidate thô
chỉ sửa hai node nếu không được xem nó. Owner chịu trách nhiệm đối chiếu đầy đủ tại chỗ.

## 4. Sau quyền ghi riêng: owner tự áp và verify

Chỉ sau khi chủ dự án duyệt đúng candidate hash và scope hai trường, owner tự áp.
Không đề nghị Codex dùng credentials hoặc thực hiện Register/Set/Unregister task.
Giữ export gốc; áp một lần nếu khác đích; không disable/re-enable hoặc chạy ngay.

Đọc lại metadata và export sau áp dụng: Duration/EndBoundary ở đích; mọi field/hash
ngoài allowlist không đổi; task còn enabled theo trạng thái cũ; NextRunTime hợp lý
với clock/trigger/Interval; không action đổi hoặc task mới. Theo dõi lần chạy tự
nhiên dưới quy trình của owner, không chèn capture để làm bằng chứng. Nếu không
verify được, trạng thái là applied_unverified và chưa coi coverage được nối.

Nếu có gap, owner khai mốc/summary theo evidence được duyệt, không backfill giả.
Nếu hạn cũ đã qua hoặc quyền/apply chậm, giữ nguyên sự thật coverage bị đứt; đừng
đăng ký A1 chỉ dựa vào một task đang Ready.

Rollback chỉ do owner thực hiện sau review: phục hồi đúng hai field gốc, đối chiếu
phần còn lại; không overwrite toàn export nếu có thay đổi khác sau đó. Nếu hạn gốc
đã qua, phục hồi có thể làm ngừng tương lai: cần quyết định recovery riêng, không
tự rollback mù hoặc dừng tiến trình đang chạy. Giữ exports/hash/diff và lỗi.

Blast radius bản nháp: chỉ tài liệu local; chưa có hiệu ứng scheduler/hệ thật.
Giả thuyết verify: sửa đúng hai node sẽ giữ action/identity/source và kéo dài lịch
tương lai; phải được metadata read-back xác minh, không suy từ phép tính P24D.
Không có đo thời gian rollback <60s hoặc xác nhận coverage liên tục trong lượt này.
