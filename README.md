# HR AI Agent

HR AI Agent theo lộ trình trong đặc tả. Repository hiện có các luồng lõi cho HR/RBAC, Telegram/Discord, queue, tài liệu/Wiki, nghỉ phép qua Gmail, Desktop Agent, hợp đồng/in, import CSV, vận hành/sao lưu và MCP. Đây chưa phải trạng thái hoàn tất: nhiều tiêu chí DoD còn thiếu hoặc chưa được kiểm chứng; xem `memory.md` và `docs/ASSUMPTIONS.md` trước khi triển khai.

## Yêu cầu

- Python 3.12
- Docker Desktop / Docker Compose

## Chạy local

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
if [ ! -f .env ]; then cp .env.example .env; fi
```

Sinh các khóa bí mật rồi đặt vào `.env`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Chạy PostgreSQL và API:

```bash
docker compose up -d postgres
alembic upgrade head
python scripts/seed_rbac.py
python scripts/create_superadmin.py
uvicorn apps.core.app.main:app --host 127.0.0.1 --port 8000
```

Chạy Dashboard trong terminal khác:

```bash
cd apps/dashboard
npm install
npm run dev
```

Mở `http://127.0.0.1:5173`. API chỉ nên bind `127.0.0.1`; không mở Dashboard ra mạng công cộng.

- `GET http://127.0.0.1:8000/health`: tiến trình API.
- `GET http://127.0.0.1:8000/ready`: API và PostgreSQL.
- OpenAPI: `http://127.0.0.1:8000/docs`.

## LLM Gateway

Profile `agent_main` và `extraction` hiện dùng Qwen cục bộ qua `LOCAL_LLM_BASE_URL` (mặc định trong YAML là `http://100.127.77.5:8080/v1`); cấu hình này đặt `data_policy: local_only`. Embedding mặc định dùng BGE-M3 chạy CPU cục bộ; cài thêm `pip install -e '.[local-embeddings]'`. Lần đầu chạy, Sentence Transformers tải model weights vào Hugging Face cache; nội dung HR chỉ được đưa vào inference cục bộ. Superadmin có thể đổi provider/model/endpoint, chính sách dữ liệu, limits, fallback và system prompt cho chat; cấu hình DB áp dụng cho yêu cầu mới. Embedding local/Azure cũng cấu hình trong Dashboard; Azure key được mã hóa, còn đổi model/dimensions có thể cần rebuild vector. API key nhập vào Dashboard được mã hóa trong DB hoặc tham chiếu biến môi trường; giao diện không trả key đã lưu. Nút **Kiểm tra kết nối** gửi một lời nhắc thử ngắn tới profile chat đã lưu.

Sau khi áp dụng migration đổi model embedding, chạy `python scripts/rebuild_embeddings.py` để tạo lại vector cho đoạn tài liệu và Wiki cũ. Lệnh xử lý theo batch và chỉ cập nhật các vector đang trống; cần chạy sau khi cài model local và có kết nối PostgreSQL.

Profile `embedding` có `data_policy: local_only`; request embedding không gửi văn bản tới Azure/OpenRouter. Với `SENSITIVE_DATA_LOCAL_ONLY=true`, request chat nhạy cảm cũng chỉ chạy qua profile local.

## Trung tâm quản trị Superadmin

Tab **Trung tâm quản trị** là điểm vào các khu vực cấu hình: tài khoản/quyền, AI/provider/embedding/prompt, Gmail/lịch phép/tự động hóa, tài liệu tham chiếu theo tool, MCP, vận hành/sao lưu, Desktop Agent/sandbox/công tắc dừng/whitelist trình duyệt, import và mẫu hợp đồng. Thẻ tổng quan cho biết số tool, tài liệu, MCP server và trạng thái thành phần dịch vụ trước khi mở trang chi tiết. API key AI nhập tại Dashboard được mã hóa; OAuth client/token, bot token, khóa mã hóa, database URL và internal token vẫn phải đặt ở máy chủ/secret store để tránh biến Dashboard thành nơi quản lý thông tin xác thực máy chủ.

## M1: dữ liệu HR và RBAC

Sau khi migrate, seed vai trò và quyền bằng `python scripts/seed_rbac.py`, rồi tạo Superadmin tương tác bằng `python scripts/create_superadmin.py`. Mật khẩu được băm Argon2; đăng nhập dùng cookie HttpOnly/SameSite Strict, CSRF token và phiên hết hạn sau 30 phút không hoạt động. Hồ sơ được thêm/sửa/đọc qua API có RBAC; danh sách hỗ trợ tìm kiếm, lọc và phân trang, chi tiết có lịch sử và các tab đọc hợp đồng/phép/lương/trạng thái liên kết Telegram/Discord theo quyền. CCCD lưu mã hóa ở tầng ứng dụng. Tài khoản Superadmin cuối không thể bị gỡ hoặc vô hiệu hóa.

## M2: Gateway Telegram và Discord (phần đầu UC-01/02/03)

Cấu hình `INTERNAL_TOKEN` và token cho các bot muốn bật: `TELEGRAM_EMP_BOT_TOKEN`, `TELEGRAM_EXEC_BOT_TOKEN`, `DISCORD_EMP_BOT_TOKEN`, `DISCORD_EXEC_BOT_TOKEN`. Gateway gọi Core API qua `CORE_API_URL` (mặc định `http://127.0.0.1:8000/api/v1`). Cài dependencies từ root bằng `pip install -e .`, sau đó chạy `python -m apps.telegram_gateway.main`.

Superadmin tạo mã riêng cho từng nền tảng trong tab Kênh chat của hồ sơ nhân viên. Nhân viên gửi `/link MÃ` trong Telegram DM hoặc `!link MÃ` trong Discord DM. Mã hết hạn sau 10 phút và chỉ dùng được một lần. Bot chỉ xử lý DM; Discord client chỉ bật DM message intent và không lưu cache tin nhắn. Các tương tác được xác thực role/permission. Chạy worker bằng `python -m apps.workers.queue_worker`; worker hiện phụ thuộc local LLM khi `SENSITIVE_DATA_LOCAL_ONLY=true`.

## Phát triển

```bash
pytest -q
ruff check .
python scripts/check_provider_boundaries.py
```

Không commit `.env`, token, khóa mã hóa hoặc dữ liệu nhân sự. Xem [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) để biết phạm vi hiện tại.


## Gmail watcher (thư cần HR xác minh)

Watcher đọc query/label được cấu hình trong `GMAIL_QUERY` (mặc định `label:HR-AI is:unread`), cần `GOOGLE_OAUTH_CLIENT_FILE`, `GOOGLE_OAUTH_TOKEN_FILE` và `FIELD_ENCRYPTION_KEY`. Khởi chạy bằng `python -m apps.workers.gmail_watcher`. Mặc định thư nghỉ vào hàng HR xác minh. HR có thể mở email, nhập mã nhân viên, ngày và buổi nghỉ đã đối chiếu để tạo, hủy hoặc thay thế đơn nghỉ; hệ thống kiểm tra đơn cũ duy nhất, nhân viên active, số dư và trùng buổi trong transaction. Email trùng không tạo đơn lần hai. Khi Superadmin bật `GMAIL_SEND_ENABLED=true` và token OAuth có scope `gmail.send`, HR có quyền `email.send` trả lời người gửi ngay trong chi tiết email: Dashboard điền sẵn nội dung theo lý do cần xác minh, HR sửa, xem trước rồi bấm xác nhận gửi. Người nhận luôn là người gửi email gốc, trong cùng luồng thư; lịch sử nằm trong bảng `outgoing_emails`. Superadmin có thể bật/tắt tự động duyệt và đặt giới hạn số ngày trong tab **Cấu hình AI & tool**; Dashboard lưu cấu hình vào DB và ưu tiên hơn `GMAIL_LEAVE_AUTO_APPROVE_ENABLED`/`GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS`. Mặc định tắt. Watcher chỉ tự duyệt khi có mã nhân viên và đúng hai ngày tường minh, người gửi khớp email đã đăng ký, xác thực SPF/DKIM hoặc DMARC đạt, nhân viên active, đủ phép và không trùng kỳ. Email mơ hồ hoặc không đạt mọi điều kiện vẫn cần HR; luồng này không dùng LLM để đoán dữ liệu. Lịch làm việc cấu hình qua `WORKING_DAYS` và `HR_HOLIDAYS`.

**Không muốn dùng Google OAuth?** Superadmin chọn **Chrome đã đăng nhập trên máy HR** trong Vận hành → Gmail. Cách dùng:
1. Trên máy HR, mở Chrome với `--remote-debugging-port=9222` (nên dùng một profile riêng cho HR), rồi tự đăng nhập Gmail.
2. Đặt `CHROME_CDP_URL=http://127.0.0.1:9222` và chạy Desktop Agent (`python scripts/run_desktop_agent.py`); Core/worker cần `DESKTOP_AGENT_URL` và `DESKTOP_AGENT_TOKEN`.
3. Chạy Gmail watcher như bình thường. Watcher nhờ Desktop Agent đọc thư khớp query; thư mở ra sẽ thành đã đọc. Thư đọc kiểu này không bao giờ được tự duyệt.
4. Trả lời: vẫn xem trước và xác nhận trên Dashboard; Desktop Agent bấm Trả lời trong đúng luồng thư, kiểm tra người nhận là người gửi gốc rồi mới bấm Gửi.

Đơn được duyệt/hủy sẽ được thông báo qua Telegram Employee Bot nếu nhân viên có liên kết đang hoạt động. Cấu hình `TELEGRAM_EMP_BOT_TOKEN`; lỗi gửi được retry tối đa 3 lần. Chưa liên kết bot sẽ hiển thị trạng thái cần báo thủ công trên hồ sơ nhân viên.

## Gửi đơn nghỉ qua chat

Nhân viên có quyền `leave.request.submit` (mặc định cấp cho mọi vai trò ở phạm vi bản thân) có thể nhờ agent gửi đơn nghỉ. Agent chỉ gọi `submit_leave_request` khi ngày đã cụ thể. Tool soạn một mục xác minh ở trạng thái chờ xác nhận và trả về lệnh `/confirm MÃ` (Discord: `!confirm MÃ`), hiệu lực 15 phút, dùng một lần, gắn với đúng tài khoản chat. Sau khi người gửi xác nhận, mục xuất hiện trong tab **Xác minh nghỉ phép** với ngày điền sẵn. HR vẫn là người tạo đơn đã duyệt qua đúng luồng kiểm tra số dư/trùng ngày; nhân viên nhận thông báo Telegram khi đơn được duyệt hoặc bị từ chối (kèm lý do HR ghi).

Sau khi cập nhật cần chạy `alembic upgrade head` (migration `0024_chat_leave_submissions`) và `python scripts/seed_rbac.py` để thêm quyền mới cho các vai trò hiện có. Thông báo kết quả được gửi bởi Gmail watcher, nên tiến trình này phải chạy.

## Nhắc việc chủ động cho HR

`python -m apps.workers.hr_reminders` gửi mỗi ngày một bản tổng hợp qua Telegram Executive Bot (`TELEGRAM_EXEC_BOT_TOKEN`), từ giờ `HR_REMINDER_HOUR` theo `TZ`:

- Hợp đồng `active` hết hạn trong `HR_REMINDER_CONTRACT_DAYS` ngày tới, bỏ qua nhân viên đã có hợp đồng nối tiếp (active/draft). Gửi cho người có `contract.create`, và mỗi dòng chỉ hiện nếu người nhận có `hr.contract.read` với nhân viên đó (phạm vi phòng ban được tôn trọng).
- Số yêu cầu nghỉ (email và chat) chờ xác minh quá `HR_REMINDER_STALE_HOURS` giờ, gửi cho người có `leave.verify.resolve`.

Mỗi người nhận tối đa một bản/ngày; lần gửi lỗi được thử lại ở chu kỳ sau (10 phút). Tắt bằng `HR_REMINDERS_ENABLED=false`. Test tích hợp với PostgreSQL chạy khi đặt `OFFICEPILOT_TEST_DATABASE_URL` tới một database thử nghiệm đã migrate.

## Chuyển yêu cầu cho HR và lịch sử hội thoại

Khi agent không tự giải quyết được (ngoài phạm vi như tính lương, thiếu dữ liệu, cần người quyết định, khiếu nại) hoặc người gửi muốn gặp HR, agent hỏi người gửi có muốn chuyển không. Khi họ đồng ý, tool `request_hr_handoff` (quyền `hr.handoff.request`, mặc định cấp cho mọi vai trò) soạn yêu cầu và trả về lệnh `/confirm MÃ` (Discord: `!confirm MÃ`), hiệu lực 15 phút, dùng một lần. Yêu cầu kèm tóm tắt của agent và **nội dung trò chuyện do worker ghi lại** (chỉ phần chữ của người gửi và trợ lý, không gồm kết quả tool), cả hai được mã hóa và ràng buộc bằng hash. Mỗi người tối đa 3 yêu cầu đang mở.

HR có quyền `hr.handoff.manage` (mặc định: Superadmin, HR; tôn trọng phạm vi phòng ban) xử lý trong tab **Yêu cầu chuyển HR**: xem tóm tắt và hội thoại, nhận xử lý, trả lời và đóng. Queue worker gửi câu trả lời về đúng tài khoản chat của người hỏi (thử Employee Bot rồi Executive Bot, tối đa 3 lần); không gửi được thì trạng thái là `failed`/`manual` và Dashboard hiển thị "chưa gửi được", không báo đã gửi. Bản nhắc việc buổi sáng có thêm số yêu cầu chưa trả lời.

Lịch sử hội thoại của agent được lưu mã hóa trong bảng `agent_sessions` (tối đa 20 tin/16.000 ký tự, hết hạn sau `AGENT_SESSION_TTL_MINUTES`, mặc định 30 phút) nên không mất khi worker khởi động lại. Ảnh không được lưu. Nếu thiếu `FIELD_ENCRYPTION_KEY` hợp lệ, worker chỉ giữ lịch sử trong RAM như trước.

Sau khi cập nhật: chạy `alembic upgrade head` (migration `0025`) và `python scripts/seed_rbac.py` để thêm hai quyền mới.

## Gửi file và link cho trợ lý

- **File trong chat:** gửi PDF, DOCX, XLSX, CSV, TXT, MD hoặc ảnh **kèm chú thích yêu cầu** (ví dụ "tổng lương theo phòng ban", "tóm tắt hợp đồng này"). Gateway chuyển file cho Core (`POST /chat-files`); Core trích văn bản, lưu file và văn bản mã hóa trong `chat_files` (migration `0029`) trong `CHAT_FILE_TTL_HOURS` (mặc định 24 giờ), rồi tạo job kèm file. Chỉ job của chính người gửi đọc lại được file. Gửi file **không** kèm chú thích vẫn đưa vào kho tri thức như trước (UC-11); nếu người gửi không có quyền tải tài liệu, trợ lý đọc và tóm tắt file. Ảnh chỉ được gửi tới model chạy local.
- **Tool `read_chat_file`:** đọc tiếp file dài theo `offset`, hoặc xem ảnh. **Tool `analyze_table`:** phân tích Excel/CSV bằng các phép cố định (lọc, nhóm, đếm, tổng, trung bình, min/max, sắp xếp), tính trên toàn bộ dữ liệu; không có tool chạy code tùy ý (nguyên tắc 12).
- **Link:** `browser_read` mở link trong whitelist, trả nội dung theo phần (`next_offset`), danh sách link trên trang (`allowed` cho biết có mở tiếp được không) và đọc được file PDF/DOCX/XLSX/CSV mà link trỏ tới (tải qua phiên Chrome, không đọc cookie). Quyền `desktop.web.operate` và whitelist vẫn áp dụng như trước.
- **Ảnh:** lượt có ảnh dùng profile `vision`. Mặc định chỉ gửi tới model local; Superadmin có thể bật "Cho phép gửi ảnh tới model API" trong AI & nhà cung cấp → Đọc ảnh (ảnh và nội dung cuộc trò chuyện đi kèm sẽ tới nhà cung cấp đó).
- Quyền mới `chat.files.read` (mọi vai trò) cần chạy `python scripts/seed_rbac.py`.

## Import, hợp đồng, vận hành và MCP

- Tab **Import hồ sơ** nhận CSV UTF-8 hoặc đọc vùng ô Google Sheets bằng OAuth đến 10 MB/10.000 dòng. Import chỉ tạo mã nhân viên mới, có bước kiểm tra và xác nhận đúng snapshot; không ghi đè hồ sơ. Có thể lưu mapping tên cột nguồn sang trường API theo từng người dùng; dữ liệu cột chưa map sẽ bị bỏ. Google OAuth cần quyền đọc Spreadsheet.
- Tab **Hợp đồng** đăng ký mẫu DOCX đã đặt trong `HR_AI/templates/contracts/` trên máy Desktop Agent. Tạo hợp đồng cần chuẩn bị/xem tóm tắt rồi xác nhận; hệ thống lưu DOCX và PDF nháp. Cần cấu hình `LIBREOFFICE_PATH`. Đánh dấu đã ký là thao tác riêng của HR. In yêu cầu Windows, `pywin32`, LibreOffice và `SUMATRA_PDF_PATH`; chỉ in DOCX/PDF thuộc thư mục hợp đồng/workspace, sau xác nhận theo hash nội dung.
- Tab **Vận hành** hiển thị heartbeat, sự cố và các lần backup. Cảnh báo sự cố lưu trạng thái theo người nhận và thử lại có backoff tối đa 5 lần; lỗi cuối cùng hiện rõ trong trạng thái delivery/audit. Chạy worker backup riêng bằng `python -m apps.workers.backup_worker`. Backup cần `BACKUP_ENCRYPTION_KEY` (khóa AES-256, lưu ngoài máy), `BACKUP_DRIVE_FOLDER_ID`, OAuth Google có scope `drive.file` cho backup, `spreadsheets.readonly` cho import và `gmail.readonly` cho Gmail, cùng `pg_dump` và `pg_restore`. Khôi phục thủ công vào DB được chỉ định bằng `python scripts/restore.py <backup.opb> --database-url <URL> --data-root <thư-mục>`; script yêu cầu nhập `RESTORE`.
- Superadmin có thể chỉnh hostname HTTPS chính xác và các hành động trình duyệt được phép tại **Vận hành**. Cấu hình được chuyển qua Core tới Desktop Agent và lưu trong file cấu hình trên máy HR; whitelist mặc định rỗng, hành động mặc định chỉ `read`. Qua chat, agent lập kế hoạch nhiều bước (điền/chọn/bấm) trên cùng một trang; Core lưu kế hoạch mã hóa trong DB (migration `0026`) và chỉ chạy sau khi chính người tạo gõ `/confirm MÃ` (hoặc `!confirm`) trong 10 phút. Kế hoạch chỉ điền mà không gửi sẽ để tab mở cho người dùng tự kiểm tra; agent không điền ô mật khẩu, trang cần đăng nhập thì HR tự đăng nhập trong Chrome trước. Tin nhắn có mã xác nhận kèm nút **Xác nhận**/**Hủy** trên Telegram và Discord (vẫn gõ được `/confirm MÃ`). Tab **Xác minh nghỉ phép** cho chọn nhiều đơn qua chat để duyệt một lần (mỗi đơn vẫn kiểm tra số dư, trùng ngày) và điền sẵn mã nhân viên/ngày đọc được từ email để HR đối chiếu. Tiến trình `python -m apps.workers.hr_reminders` gửi thêm báo cáo tuần chỉ đọc (lịch nghỉ 7 ngày tới, nghỉ tuần trước, hợp đồng sắp hết hạn) theo `HR_WEEKLY_REPORT_*`. Công tắc Desktop Agent dừng mọi thao tác và được lưu để giữ trạng thái sau restart; health check vẫn hoạt động.
- Trong **Vận hành**, Superadmin cũng có thể lưu hướng dẫn cho từng hostname chính xác, kèm một ảnh PNG tham khảo đã che dữ liệu nhạy cảm. Hướng dẫn chỉ được gửi cho agent khi URL trùng domain. Ảnh được mã hóa trong DB và chỉ gửi tới profile `local_only`; profile local cần hỗ trợ vision. Hướng dẫn không thể bỏ qua whitelist hoặc bước xác nhận.
- HR ngày làm việc mặc định thứ Hai–thứ Sáu. Có thể đặt `WORKING_DAYS=MON,TUE,WED,THU,FRI,SAT` và `HR_HOLIDAYS=YYYY-MM-DD,YYYY-MM-DD` trong `.env`. API xác minh hỗ trợ buổi nghỉ AM/PM; email tự động vẫn chỉ duyệt những khoảng ngày đầy đủ, tường minh.
- Xung đột tài liệu có lựa chọn áp dụng A, áp dụng B, từ chối B hoặc áp dụng cả hai với ghi chú phạm vi bắt buộc. Ghi chú phạm vi đi cùng kết quả tìm kiếm; câu trả lời cần hỏi lại nếu không xác định được phạm vi. Trang Wiki nguồn bị đánh dấu cần rà soát. Cảnh báo gửi qua Executive Bot Telegram đến người có quyền, retry tối đa 5 lần; quyết định thực hiện trong Dashboard.
- MCP mặc định tắt. Superadmin thêm server trong tab **MCP**, khám phá rồi duyệt từng tool và cấp quyền trong ma trận RBAC. Tool có tác dụng phụ cần mã xác nhận dùng một lần; payload được mã hóa, hash theo người dùng/tool/định nghĩa, hết hạn sau 10 phút và chỉ thực thi đúng payload đã lưu. stdio chỉ chạy command trong `MCP_ALLOWED_COMMANDS`; bí mật chỉ tham chiếu qua tên biến môi trường.
- Tab Superadmin **Cấu hình AI & tool** quản lý tự động ghi nhận nghỉ phép Gmail và tài liệu tham chiếu riêng theo tool. Hỗ trợ TXT/Markdown/DOCX/PDF, tối đa 10 MB/file; nội dung trích xuất được mã hóa bằng `FIELD_ENCRYPTION_KEY`. Agent chỉ tra cứu tài liệu gắn với tool mà người gửi có quyền dùng; kết quả được gắn nhãn dữ liệu không tin cậy.

Các module trên đã có migration mới. Chạy `alembic upgrade head` sau khi sao lưu DB. Migration `0021_tool_reference_documents` tạo kho tài liệu tham chiếu theo tool. Các luồng chưa được kiểm thử end-to-end; cần cấu hình thiết bị/tài khoản bên ngoài trước khi sử dụng thật.

Desktop Agent chạy trên máy HR được cấp quyền bằng `python scripts/run_desktop_agent.py`; launcher nạp `.env` để token khớp `DESKTOP_AGENT_TOKEN` của Core và chỉ bind `127.0.0.1`. Trên macOS/Linux có thể kiểm tra sandbox file/browser; tích hợp máy in hiện chỉ hỗ trợ Windows. Tab **Tài liệu máy HR** cho phép sửa tối đa 500 ô XLSX trên bản sao mới trong `HR_AI/workspace`; công thức có sẵn được giữ nguyên, không cho nhập công thức mới, thao tác cần payload xác nhận đã mã hóa và dùng một lần. OCR PDF scan/ảnh cần cài `pip install -e '.[desktop]'`, Tesseract với gói ngôn ngữ Vietnamese và English, cùng Poppler; cấu hình `TESSERACT_CMD`, `POPPLER_PATH`, `OCR_LANGUAGES`. Nhóm `desktop` chỉ cài trên Windows; để thử OCR trên macOS dùng `brew install tesseract tesseract-lang poppler` và `pip install 'Pillow>=11,<13' 'pdf2image>=1.17,<2' 'pytesseract>=0.3.13,<1'` (`tests/test_desktop_ocr.py` tự bỏ qua khi thiếu các công cụ này). Thử nghiệm với bản scan tổng hợp tiếng Việt cho tỉ lệ lỗi ký tự khoảng 1%: họ tên, mã nhân viên và ngày tháng đọc đúng, lỗi chủ yếu là mất dấu ở tiêu đề in đậm viết hoa; tăng DPI từ 150 lên 300 không cải thiện. Superadmin chỉnh OCR trong tab **Vận hành → Cài đặt OCR** (bật/tắt, ngôn ngữ, bộ model, DPI 100–400, số trang OCR tối đa mỗi PDF, chế độ bố cục trang); Desktop Agent lưu vào `DESKTOP_AGENT_CONFIG_FILE` và Core ghi audit `desktop_ocr_settings_changed`. Đường dẫn chương trình và thư mục model chỉ cấu hình qua `.env`, không đặt từ Dashboard. Để dùng model khác, tải `vie.traineddata`/`eng.traineddata` từ kho `tessdata_best` hoặc `tessdata_fast` chính thức của Tesseract vào `OCR_MODELS_DIR/<tên-bộ>/` (ví dụ `config/ocr_models/best/`), rồi chọn tên bộ trên Dashboard. Trên bản scan tổng hợp, bộ `best` giảm lỗi ở bản rõ (0,97% → 0,65%, đọc đúng dấu tiêu đề) nhưng kém hơn ở bản mờ/độ phân giải thấp (0,65% → 1,94%), chậm hơn khoảng 1,5 lần; nên thử trên văn bản thật trước khi đổi mặc định. PDF merge/rotate/trích trang chỉ đọc/ghi trong `HR_AI/workspace`; Dashboard chuẩn bị thao tác rồi xác nhận một lần trong 10 phút, Core lưu payload mã hóa và không nhận payload thay thế ở bước thực thi.
