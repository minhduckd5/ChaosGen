# Quyết định (b)/(c) — 14/10/2026 — CHƯA KÝ

Đã ghi câu trả lời trực tiếp của owner cho **D1–D7**. Mở viết code **(c) offline bằng fixture**; (b), capture và score thật vẫn chặn. Các amendment/chữ ký cuối chưa có.
Candidate manifest đã hash khớp: **527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c**.
Nguồn: summary baseline lịch sử + source hiện tại, không dữ liệu A1; full refs/hash trong [evidence](evidence/lab-domain-bc-decision-inputs-20261014.json).

**Task thật, kiểm 14/10 15:17:10 +07:** Ready; LastRun **13/10 23:04:03**, result **0**; NextRun **null**, missed **1**.
PT2M/P14D; Start **29/09 23:06:02 +07**, End null. Tại snapshot này, repetition đã hết **13/10 23:06:02** và chưa gia hạn; trạng thái hiện tại chưa đọc lại.
Accepted coverage **chưa xác minh**. Snapshot sau hạn là metadata, không phải bằng chứng interval. Không XML/actions/tài khoản hoặc sửa/Run task.

| Mục | Đề xuất | Căn cứ / hệ quả nếu sửa | Owner |
| --- | --- | --- | --- |
| **D1 NAR-02** | Chấp nhận có điều kiện: age **≤60s**, source gap **0.001–120s chỉ cho HTTP**; future/nonfinite/nonincreasing invalid. | HTTP baseline lag **18.877–18.908s**, interval **59.969–60.031s**. **Resource/pipeline giữ chặn**, cần đo độc lập; không kế thừa bound HTTP. Nhỏ hơn → nhiều UNKNOWN; lớn hơn → chấp nhận stale hơn. Không sửa từ A1. | Owner chấp nhận HTTP có điều kiện; role khác chặn |
| **D2 NAR-03** | Pin inventory full labels/UID/type/clock/epoch theo role. HTTP count/bucket + clocks, `onprem-vm/default/frontend`, `otel-collector:8889`; status ứng viên **200/302/500**. Finite buckets + `+Inf` cần layout độc lập, hash trước GET số. | **Thiếu bucket list/inventory cuối: chưa khép.** Không suy từ surviving response hoặc bắt mọi status hiện mỗi slot. Absent status chỉ zero nếu có witness completeness đã đăng ký; status mới chưa đăng ký → UNKNOWN. Thay list sau capture bị cấm. | Owner giữ chặn |
| **D3 NAR-05** | **0 hole**: 7 raw slots liên tiếp60s, cùng source/epoch; invalid/reset/missing truyền UNKNOWN. Numeric horizon **≤420s**, không phải bề rộng bin. | Bảy mốc `t−360` đến `t` span **360s**: sáu raw bins và predecessor counter. Source clock có thể cũ hơn mốc raw; source kiểm `t−earliest_source≤420s` (transform tolerance0.001s). Với HTTP age≤60s, 360+60=420 là cận bảo thủ, không phải mọi bin cần đúng420s. Giữ rolling6/min_periods3/std/masks, không fill/carry/interpolate; role khác chưa có bound độc lập. | Owner chấp nhận quy tắc; giải thích source trước ký |
| **D4 Quality660** | **660s pre-support +660s recovery**, numeric horizon vẫn420s; ký amendment cuối gắn hash/code. | Proposal gốc `ddf630c7…bb45`:360+300s upstream completeness. Query cần sớm hơn → stop/re-register trước thu. Không ký → A1 chặn, không rút ngầm420s. | Owner chấp nhận hướng; chưa ký |
| **D5 Rerun** | Tối đa **A1+A2**: data-invalid theo quality đã ghim **và nguyên nhân độc lập fault đã chứng minh**, verdict/audit trước score claim/model load; cleanup/recovery đạt. | Serializer/mirror failure cần receipt/cause review. Missing do stress, timeout/reset/drift, sai target, unsafe cleanup/ACK mơ hồ/unknown cause → deny. A1 valid khóa A2; A2 invalid/unknown kết thúc. Không đủ eligible bins/model im lặng không tự cho retry. Giữ cả attempts; cùng policy/code/model/threshold, support không overlap. | Owner chấp nhận; amendment chưa ký |
| **D6 Scorer** | Dùng nguyên manifest nêu trên, refs model/scaler/threshold/features/group/UID bất biến; **không fit/đổi ngưỡng/thêm feature/Dynamic Fit/promote**. | Hash **manifest** đã kiểm, chưa load/re-hash binary models. Label lab-domain/not certified; unseen UID/missing input abstain. Code (c) kiểm arithmetic/load bằng artifact tự dựng; chưa có quyền đọc/load/chấm artifact thật. Candidate khác cần registration/review mới trước thu. | Owner trực tiếp xác nhận candidate; chỉ mở (c) fixture |
| **D7 Attestation** | Owner chấp nhận **quyết định thiết kế: gap≤240s**, cadence danh nghĩa120s; **toàn phiên từ earliest implicit query support (bao gồm660s pre-support) tới hết recovery**, baseline quá khứ kiểm riêng. | Kiểm từng cặp observation/interval theo timestamp thực, hash chain, source/identity/boundary và audit. 240s cho một lần lỡ ở cadence đúng120s; hai lần cho360s bị chặn. result0/union audit_coverage không thay bằng chứng interval. Fault chỉ event/target/actor đăng ký, không CLEAN; khỏe/recovery kiểm riêng. Gap chạm support chặn, không backfill. Source default300s chưa đổi. | **Thiết kế240s đã chốt; amendment chưa ký** |

**Hiện tại:** D6 đã mở (c) offline bằng fixture theo quyền trước; không cho load/chấm model thật.
(b) chỉ bắt đầu khi D1–D5/D7 + hợp đồng identity/event được chốt/pin; inventory thiếu phải deny.
Trước capture thật còn metadata runtime/source-clock/type/UID/quota/cgroup, bucket/status witness/inventory,
bounds các family, Linux containment, catalogue, accepted attestation summary, chữ ký DEMO-ONLY/gói4/H1–H5/audit,
stop Z và named freeze release. Không coi trang chưa ký hoặc metadata-only là đã đủ nguồn/effective config.

**D7 phải đưa vào amendment cuối gắn hash/code:**
1. Đăng ký `coverage_start = min(healthy_support_start, min(request.support_start for request in plan_requests(registration)))`, `coverage_end = max(recovery_end, registration.support_end)`. Bao gồm toàn660s pre-support và support recovery theo D4, mọi lookback/offset/rolling support; dùng `request.support_start`, không dùng `request.start` sau lookback. 660s phải nằm trong phạm vi đã đăng ký, không trừ thêm660s lần nữa nếu earliest support đã gồm nó. Support sớm hơn phải mở rộng/re-register trước thu. D4 vẫn chưa ký.
2. Mỗi interval cần observations đầu/cuối và cặp kề nhau tăng thời gian, chain/source/identity/boundary/audit hợp lệ, gap thực≤240s. Thiếu interval, gap quá240s hoặc chain/audit invalid chạm support đều chặn; không fill/backfill, không suy từ LastTaskResult0 hay union audit_coverage. Điều khoản A1 thật chưa được source thực thi; không đổi default300s của baseline reconciler.
3. Trước A1: cần gia hạn task để lịch tương lai phủ hết phiên, đọc lại metadata và xác minh accepted intervals liên tục từ boundary đã đăng ký tới hết recovery. Snapshot14/10 chỉ chứng minh repetition đã hết tại lúc đọc; gia hạn không sửa khoảng trống lịch sử. Các baseline quá khứ giữ window/source/hash riêng. Chữ ký cuối vẫn chờ bản gắn hash/code; thiết kế này không cho sửa scheduler, capture, score thật hoặc inject.

**Task cần xử lý riêng:** đích đã đề xuất23/10 23:06:02 +07 tương ứng **P14D→P24D**,
**End null→2026-10-23T23:06:02+07:00** từ Start thật. Chưa áp dụng/quyền ghi; owner giữ XML riêng,
review diff hai trường, verify NextRun/run tự nhiên; không tự Run/bật-tắt/register lại. Gia hạn chỉ tương lai;
**23/10 là đích có điều kiện, chưa phải đích đủ đã chứng minh.** Trước chọn end/duration, phải ghim cửa sổ support đầy đủ của A1 và latest A2 nếu giữ quyền retry: mỗi attempt gồm toàn660s pre-support,660s recovery theo D4 và mọi implicit query support sớm hơn/muộn hơn. A2 support không chồng A1. Đích gia hạn phải vượt boundary cuối của mọi attempt còn được phép, có buffer owner chọn cho observation bao phủ boundary cuối và read-back/verify; LastRunResult0 không thay accepted intervals. Không tự cộng660s lần nữa nếu boundary đã bao gồm nó.
Nếu chưa ghim được latest A2 end/buffer, chưa khẳng định23/10 đủ; owner chọn đích muộn hơn trước gia hạn và tính Duration từ StartBoundary thật tới đích đó, không giữ P24D khi đổi đích. A2 trượt khỏi cửa sổ/coverage đã đăng ký phải chặn và review/re-register trước thu, không mở rộng sau bằng backfill. Chưa chọn đích mới, ngày A1/A2 hoặc buffer; chưa sửa scheduler.

Summary HTTP là aggregate trước partition, không chứng minh train/validation riêng hoặc resource freshness;
không dùng làm certification/tuning model. Thiếu bucket/resource/pipeline evidence giữ blocker.
Đối chiếu D3: `lab_domain_quality.py` kiểm bảy slots/clock sớm nhất; `lab_domain_transform.py` rolling6 và đo tuổi bằng timestamp nguồn, không thêm bề rộng bin. Không sửa arithmetic hay bound khi ghi quyết định này.
Giữ một trang quyết định; source thật/config/thesis, hồ sơ cũ và freeze giữ nguyên; không push/LLM/lab/live/model thật/holdout/test partitions.
Rollback là ngừng dùng trang, giữ evidence; không can thiệp hệ thật hoặc suy cleanup<60s.
