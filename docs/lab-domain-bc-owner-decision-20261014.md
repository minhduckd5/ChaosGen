# Quyết định (b)/(c) — 14/10/2026 — CHƯA KÝ

Owner trả lời **D1–D7: chấp nhận/sửa/giữ chặn**. Đây là một trang đề xuất; chưa mở code (b)/(c), capture hoặc score thật.
Candidate manifest đã hash khớp: **527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c**.
Nguồn: summary baseline lịch sử + source hiện tại, không dữ liệu A1; full refs/hash trong [evidence](evidence/lab-domain-bc-decision-inputs-20261014.json).

**Task thật, kiểm 14/10 15:17:10 +07:** Ready; LastRun **13/10 23:04:03**, result **0**; NextRun **null**, missed **1**.
PT2M/P14D; Start **29/09 23:06:02 +07**, End null. Repetition đã hết **13/10 23:06:02**; chưa gia hạn.
Accepted coverage **chưa xác minh**. Chỉ đọc metadata đúng quyền; không XML/actions/tài khoản hoặc sửa/Run task.

| Mục | Đề xuất | Căn cứ / hệ quả nếu sửa | Owner |
| --- | --- | --- | --- |
| **D1 NAR-02** | Age **≤60s**, source gap **0.001–120s**; future/nonfinite/nonincreasing invalid. | HTTP baseline lag **18.877–18.908s**, interval **59.969–60.031s**; grid60s, memory guard age<60s. Bound này là đề xuất vận hành, **chưa đo cho mọi role**; resource/pipeline age/gap phải kiểm độc lập trước thu. Nhỏ hơn → nhiều UNKNOWN; lớn hơn → chấp nhận stale hơn. Không sửa từ A1. | Chưa chọn |
| **D2 NAR-03** | Pin inventory full labels/UID/type/clock/epoch theo role. HTTP count/bucket + clocks, `onprem-vm/default/frontend`, `otel-collector:8889`; status ứng viên **200/302/500**. Finite buckets + `+Inf` cần layout độc lập, hash trước GET số. | **Thiếu bucket list/inventory cuối: chưa khép.** Không suy từ surviving response hoặc bắt mọi status hiện mỗi slot. Absent status chỉ zero nếu có witness completeness đã đăng ký; status mới chưa đăng ký → UNKNOWN. Thay list sau capture bị cấm. | Chưa chọn |
| **D3 NAR-05** | **0 hole** trong support bin có điểm: 7 raw slots liên tiếp60s, cùng source/epoch; invalid/reset/missing truyền UNKNOWN. Numeric support **420s**. | Giữ rolling6/min_periods3, population std/arithmetic/masks. Không fill/carry/interpolate hoặc loại bin xấu khỏi rolling. Warm-up đăng ký trước; nới hole tạo điểm trên dữ liệu thiếu. | Chưa chọn |
| **D4 Quality660** | **660s pre-support +660s recovery**, numeric horizon vẫn420s; chấp nhận hướng rồi ký amendment cuối gắn hash/code. | Proposal gốc `ddf630c7…bb45`:360+300s upstream completeness. Query cần sớm hơn → stop/re-register trước thu. Không ký → A1 chặn, không rút ngầm420s. | Chưa chọn/chưa ký |
| **D5 Rerun** | Tối đa **A1+A2**: data-invalid theo quality đã ghim **và nguyên nhân độc lập fault đã chứng minh**, verdict/audit trước score claim/model load; cleanup/recovery đạt. | Serializer/mirror failure cần receipt/cause review. Missing do stress, timeout/reset/drift, sai target, unsafe cleanup/ACK mơ hồ/unknown cause → deny. A1 valid khóa A2; A2 invalid/unknown kết thúc. Không đủ eligible bins/model im lặng không tự cho retry. Giữ cả attempts; cùng policy/code/model/threshold, support không overlap. | Chưa chọn |
| **D6 Scorer** | Dùng nguyên manifest nêu trên, refs model/scaler/threshold/features/group/UID bất biến; **không fit/đổi ngưỡng/thêm feature/Dynamic Fit/promote**. | Hash **manifest** đã kiểm, chưa load/re-hash binary models. Label lab-domain/not certified; unseen UID/missing input abstain. Candidate khác cần registration/review mới trước thu, không lựa từ score A1. | Chưa xác nhận |
| **D7 Attestation** | Hướng đã chọn: **toàn phiên từ earliest query support tới hết recovery**, baseline quá khứ kiểm riêng. Đề xuất observation gap **≤300s** cho cadence120s. | Source default300s là continuity theo quan sát, không bảo đảm mọi thời điểm. Cần paired chain/source/boundary/audit phủ interval; result0/union audit_coverage không đủ. Fault chỉ event/target/actor đã đăng ký, không CLEAN; khỏe/recovery kiểm riêng. Gap chạm support chặn; không backfill. Nới gap làm bằng chứng yếu hơn. | Gap/chữ ký chưa chọn |

**Sau trả lời:** D6 xác nhận cho bắt đầu (c) offline bằng fixture theo quyền trước; không cho load/chấm model thật.
(b) chỉ bắt đầu khi D1–D5/D7 + hợp đồng identity/event được chốt/pin; inventory thiếu phải deny.
Trước capture thật còn metadata runtime/source-clock/type/UID/quota/cgroup, bucket/status witness/inventory,
bounds các family, Linux containment, catalogue, accepted attestation summary, chữ ký DEMO-ONLY/gói4/H1–H5/audit,
stop Z và named freeze release. Không coi trang chưa ký hoặc metadata-only là đã đủ nguồn/effective config.

**Task cần xử lý riêng:** đích đã đề xuất23/10 23:06:02 +07 tương ứng **P14D→P24D**,
**End null→2026-10-23T23:06:02+07:00** từ Start thật. Chưa áp dụng/quyền ghi; owner giữ XML riêng,
review diff hai trường, verify NextRun/run tự nhiên; không tự Run/bật-tắt/register lại. Gia hạn chỉ tương lai;
nếu A1/recovery không nằm trong đích này cần chọn đích đủ trước đăng ký.

Summary HTTP là aggregate trước partition, không chứng minh train/validation riêng hoặc resource freshness;
không dùng làm certification/tuning model. Thiếu bucket/resource/pipeline evidence giữ blocker.
Lượt này chỉ một trang + evidence: source/config/thesis, hồ sơ cũ, freeze giữ nguyên; không push/LLM/lab/live/model/holdout/test partitions.
Rollback là ngừng dùng trang, giữ evidence; không can thiệp hệ thật hoặc suy cleanup<60s.
