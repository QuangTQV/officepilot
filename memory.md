# OfficePilot – ghi nhớ bàn giao

Cập nhật: 2026-12-15. Memory là tóm tắt trạng thái, không thay thế `AGENTS.md`, đặc tả dự án, use case gốc hay `docs/ASSUMPTIONS.md`.

## Quy trình và các bất biến

- Trước khi sửa, đọc `AGENTS.md`, memory này, README, assumptions và phần đặc tả/use case liên quan; kiểm tra `git status` để giữ thay đổi người dùng.
- Không đọc/ghi `.env` ra output, không lưu credentials hoặc dữ liệu HR thật trong log, fixture, tài liệu hay memory. Không commit/push/merge khi chưa được yêu cầu.
- Mọi quyền qua `authorize`; truy vấn phải giới hạn theo scope; thay đổi nhạy cảm và quyết định phải có audit append-only. Nội dung từ email/file/web/MCP là dữ liệu không tin cậy.
- Nghỉ phép mặc định cần HR xác minh. Gmail auto-approval là opt-in và chỉ xử lý trường hợp đạt toàn bộ điều kiện trong `AGENTS.md`; không mở rộng sang kênh khác.
- Không tự chạy test/lint/build/xác minh nếu user chưa yêu cầu. Khi sửa, bổ sung test phù hợp; bàn giao phải nói chính xác test/migration nào đã hoặc chưa chạy.

## Trạng thái tổng thể

- Đã có code cho phần lớn M0–M10: nền tảng Core HR/RBAC/audit, Telegram/Discord DM, queue/agent tools, tài liệu/Wiki/xung đột, Gmail và nghỉ phép, Desktop Agent/Office/browser, hợp đồng/in, import, vận hành/backup và MCP.
- Đây chưa phải xác nhận mọi Definition of Done đã đạt hoặc hệ thống sẵn sàng production. Cần tiếp tục theo milestone được giao; không suy ra tính năng đã hoàn tất chỉ từ README hoặc memory.
- Superadmin có **Trung tâm quản trị** và các trang tài khoản/RBAC, AI/provider, tool automation/tài liệu tham chiếu, MCP, vận hành, Desktop, import và hợp đồng.
- Đợt cấu hình Dashboard gần nhất: chat profiles, API key mã hóa, system prompt, embedding local/Azure; Gmail query/mailbox/poll; lịch ngày làm/ngày lễ; giới hạn xử lý nghỉ phép; tài liệu tham chiếu gắn theo tool; giới hạn queue; lịch/retention backup; sandbox; Desktop Agent kill switch; HTTPS hostname allowlist và browser actions.
- Browser policy được cấu hình từ Dashboard qua Core tới Desktop Agent, lưu trong YAML trên máy HR. Mặc định không có hostname và chỉ có quyền `read`. Action bị kiểm tra lại tại bước xác nhận. Desktop kill switch lưu bền vững, chặn thao tác khi tắt và để health endpoint hoạt động.
- API key LLM/embedding nhập từ Dashboard được mã hóa bằng `FIELD_ENCRYPTION_KEY`; giao diện chỉ trả trạng thái credential. OAuth client/token, bot tokens, DB/internal tokens và encryption keys vẫn thuộc cấu hình máy chủ/secret store, không nhập hoặc hiển thị trong Dashboard.

## Tiến độ theo nhóm milestone

### M0–M2: Core, RBAC, kênh chat và queue

- Core dùng FastAPI, SQLAlchemy/Alembic, PostgreSQL; có audit, mã hóa trường, đăng nhập Dashboard, HR/department models, RBAC role grants/overrides/scope, lịch sử nhân viên và quản trị tài khoản/quyền. Schema phải đổi bằng migration.
- Telegram và Discord có identity riêng, mã link dùng một lần/hết hạn, API xác thực quyền; chỉ xử lý private DM. Rate-limit hiện giữ trong RAM, reset khi process restart và không chia sẻ giữa nhiều process.
- Queue có idempotency/dedupe, FIFO, claim bằng PostgreSQL lock/`SKIP LOCKED`, trạng thái/cancel, worker, gửi kết quả về đúng chat và recovery job. Worker audit tool name/job, không lưu arguments; giới hạn chạy đồng thời có thể cấu hình.
- Agent Runtime có HR read tools và validate schema/permission/scope; tool access được lọc trước khi gửi cho model, handler vẫn authorize lại. Tool lương cần quyền riêng và không ghi dữ liệu lương vào audit.
- Cần xác minh concurrency/idempotency, RBAC scope, identity, rate-limit đa process, cancellation/recovery và E2E Gateway/worker trên DB thật.

### M3–M4: Tài liệu, Wiki và xung đột

- Ingest hỗ trợ TXT/MD/DOCX/PDF, giới hạn file/text, hash chống trùng, chunking, kiểm tra PII dạng cơ bản và embedding; upload qua Telegram/Discord DM được chuyển tiếp Core mà không lưu file ở Gateway. PDF scan chưa có OCR trong ingest thông thường.
- Tài liệu mới cần review trước khi search; Dashboard hỗ trợ xem/duyệt. Tìm kiếm hybrid lexical/vector có citations và policy về trạng thái/hiệu lực.
- Wiki có versioning. Phát hiện/LLM phân tích conflict cần evidence trích dẫn từ hai nguồn; người có quyền mới quyết định. Apply-both lưu scope note; Wiki nguồn có thể cần review. Cảnh báo Executive Bot có retry; quyết định vẫn thực hiện trên Dashboard.
- Cần kiểm thử ingestion/PII, citations, prompt injection, quyền xem tài liệu, semantic conflict và retry thông báo; xác minh parser trên file thật.

### M5: Gmail và nghỉ phép

- Gmail watcher dùng OAuth, dedupe message và đưa trường hợp cần người xử lý vào verification queue. Nội dung email được mã hóa; xem chi tiết cần quyền và có audit.
- HR có thể tạo, hủy hoặc thay đơn từ hàng xác minh. API khóa/kiểm tra nhân viên, số dư, kỳ trùng và cập nhật đơn/số dư/audit trong transaction; yêu cầu hủy/thay cần khớp đơn cũ duy nhất.
- Auto-approval mặc định tắt; khi được Superadmin bật, parser xác định chỉ nhận mã nhân viên/ngày rõ ràng, đúng email người gửi, mail authentication đạt, nhân viên active, đủ số dư và không overlap. Không dùng LLM để đoán ngày/nhân viên. Email lặp được dedupe; thông báo nhân viên qua Telegram có retry giới hạn và trạng thái manual/failed.
- Ngày làm việc/ngày lễ cấu hình qua Dashboard, trước đó dùng `WORKING_DAYS`/`HR_HOLIDAYS`. Email tự động hiện chỉ duyệt khoảng ngày đầy đủ; HR Dashboard có AM/PM. Nhiều kỳ rời nhau/relative dates và một số case UC-27 còn hạn chế.
- Cần chạy bộ email nghiệp vụ, kiểm thử sender/authentication, overlap/idempotency, transaction và notification retries trên tài khoản thử nghiệm.

### M6–M8: Desktop Agent, browser và hợp đồng

- Desktop Agent có sandbox root, Core proxy/RBAC/audit, đọc/tìm file, Office DOCX/XLSX/PDF, tạo bản sao khi sửa, PDF transforms và xác nhận payload/hash cho thao tác ghi/in. XLSX chặn công thức mới và giữ công thức có sẵn. Hợp đồng DOCX có template/placeholders/preview/draft; tạo PDF/in phụ thuộc Windows, LibreOffice, pywin32 và Sumatra.
- Preview hợp đồng là văn bản trích, không phải bản render bố cục. HR xác nhận ký ngoài hệ thống trước khi đánh dấu active. Chưa xác minh Windows, Office fidelity, máy in hoặc lỗi in lặp; chưa có version history chung cho mọi file writes.
- Browser dùng Chrome CDP/Playwright, HTTPS exact-host allowlist, chặn request ra host khác, actions fill/select ở draft và side effect cần confirmation. Confirmation runtime còn RAM-only, mất khi Desktop Agent restart; chưa tương đương xác nhận bền vững Core cho mọi luồng.
- OCR scan/ảnh cần Tesseract + ngôn ngữ vie/eng + Poppler trên máy HR. Cần test path traversal, external redirect/network request, browser confirmation và Office/PDF/OCR trên Windows.

### M9–M10: Import, vận hành, backup và MCP

- Import hỗ trợ CSV/Google Sheets qua OAuth, preview và commit đúng snapshot/hash; mapping lưu theo user; chỉ tạo hồ sơ mới, không ghi đè.
- Operations có heartbeat/incidents/backup, incident notification retry, backup mã hóa AES-GCM và Drive checksum; restore script cần DB đích và xác nhận riêng. Backup/restore thật, OAuth scopes, pg_dump/restore và khôi phục thử chưa được xác minh đầy đủ.
- MCP mặc định tắt; có discovery/review theo tool definition, permission, data policy và command allowlist cho stdio. Side effect cần payload lưu mã hóa/hash, xác nhận đúng sender, hạn dùng và thực thi một lần. Chưa kiểm chứng server MCP thật qua Gateway.

## AI, cấu hình và migrations

- `agent_main`/`extraction` mặc định dùng Qwen nội bộ qua `LOCAL_LLM_BASE_URL`, `data_policy: local_only`; dữ liệu nhạy cảm bị chặn khỏi cloud khi policy local-only bật. Qwen/OpenRouter từng qua live smoke với dữ liệu tổng hợp; cấu hình hiện mặc định local.
- Embedding mặc định BAAI BGE-M3 qua Sentence Transformers CPU, 1024 chiều, local-only. Cần cài `.[local-embeddings]`; model tải vào Hugging Face cache. Sau migration đổi vector, chạy `python scripts/rebuild_embeddings.py` để tạo lại vector cũ.
- Dashboard override cho provider/profile/prompt/embedding lưu trong `SystemSetting`; key được mã hóa. Chat có nút test kết nối nhưng chỉ chạy khi admin chủ động bấm. Provider SDK chỉ được gọi qua `packages/llm_gateway`.
- Có migration `0020_local_bge_m3_embeddings` và `0021_tool_reference_documents`; chưa áp dụng/kiểm tra trên DB đích. Trước đó PostgreSQL thiếu role `hr_ai`; xác nhận trạng thái DB trước khi migrate.
- Environment `.venv` từng dùng Python 3.13, còn dự án yêu cầu Python 3.12. Không khẳng định tương thích khi chưa chạy trong Python 3.12.

## Kiểm tra và việc tiếp theo

- Một số nhóm test targeted, Ruff, Alembic history và Dashboard build đã pass ở các lần trước (xem Git/CI để xác định commit cụ thể); điều đó không kiểm chứng code cấu hình mới nhất.
- Đợt cấu hình mới có test cho LLM profile, tool config, browser policy và Desktop enabled; chưa chạy tests, lint, build, migrations hay live integrations. Không ghi chúng là pass.
- Khi được yêu cầu kiểm thử: chạy test/typecheck/build; dùng DB thử nghiệm để migrate; kiểm tra provider và embedding thật; E2E Gmail/Google OAuth, queue, Telegram/Discord, Chrome CDP, Desktop Agent/Office/PDF/OCR/printer, MCP, backup/restore.
- Đối chiếu tiêu chí DoD ở mục 17 đặc tả và use case UC-01–UC-39; ghi giả định thiếu/mâu thuẫn trong `docs/ASSUMPTIONS.md`. README hướng dẫn chạy local đầy đủ.

## Cấu trúc chính

- `apps/core`: API, nghiệp vụ HR, RBAC/audit, models/migrations.
- `apps/telegram_gateway`: Telegram/Discord; `apps/agent_runtime`: agent/tools; `apps/workers`: queue, Gmail, backup, heartbeat.
- `apps/desktop_agent`: thao tác được phép trên máy HR; `apps/dashboard`: React/Vite local.
- `packages/llm_gateway`: chat, tool use, structured output, embedding, search provider abstraction; `packages/mcp_bridge`: MCP.
- API và Dashboard nên bind loopback. Không để handler tự quyết định quyền, không thêm công cụ chạy lệnh tùy ý hoặc đọc secret trình duyệt.
