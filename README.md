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

Profile `agent_main` hiện dùng Qwen qua OpenRouter: `OPENROUTER_MODEL=qwen/qwen3.5-9b`, endpoint `https://openrouter.ai/api/v1/chat/completions`, và `OPENROUTER_API_KEY` trong `.env`. Embedding dùng BGE-M3 chạy CPU cục bộ; cài thêm `pip install -e '.[local-embeddings]'`. Lần đầu chạy, Sentence Transformers tải model weights vào Hugging Face cache; nội dung HR chỉ được đưa vào inference cục bộ. Extraction tiếp tục dùng `fake` khi phát triển. Request nhạy cảm vẫn bị chặn khỏi provider cloud khi `SENSITIVE_DATA_LOCAL_ONLY=true`. Cấu hình profile được đọc lại khi YAML thay đổi. API key chỉ tham chiếu qua tên biến môi trường; không đặt bí mật trong YAML.

Sau khi áp dụng migration đổi model embedding, chạy `python scripts/rebuild_embeddings.py` để tạo lại vector cho đoạn tài liệu và Wiki cũ. Lệnh xử lý theo batch và chỉ cập nhật các vector đang trống; cần chạy sau khi cài model local và có kết nối PostgreSQL.

Profile `embedding` có `data_policy: local_only`; request embedding không gửi văn bản tới Azure/OpenRouter. Với `SENSITIVE_DATA_LOCAL_ONLY=true`, request chat nhạy cảm vẫn bị chặn khỏi provider cloud nếu chưa có chat model local.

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

Watcher đọc query/label được cấu hình trong `GMAIL_QUERY` (mặc định `label:HR-AI is:unread`), cần `GOOGLE_OAUTH_CLIENT_FILE`, `GOOGLE_OAUTH_TOKEN_FILE` và `FIELD_ENCRYPTION_KEY`. Khởi chạy bằng `python -m apps.workers.gmail_watcher`. Mặc định thư nghỉ vào hàng HR xác minh. HR có thể mở email, nhập mã nhân viên, ngày và buổi nghỉ đã đối chiếu để tạo, hủy hoặc thay thế đơn nghỉ; hệ thống kiểm tra đơn cũ duy nhất, nhân viên active, số dư và trùng buổi trong transaction. Email trùng không tạo đơn lần hai. Chỉ bật tự duyệt bằng `GMAIL_LEAVE_AUTO_APPROVE_ENABLED=true` kèm `GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS`; watcher yêu cầu mã/ngày tường minh, email người gửi đã đăng ký và xác thực SPF/DKIM hoặc DMARC, nhân viên active, đủ phép và không trùng kỳ. Email mơ hồ vẫn cần HR; luồng này không dùng LLM để đoán dữ liệu. Lịch làm việc cấu hình qua `WORKING_DAYS` và `HR_HOLIDAYS`.

Đơn được duyệt/hủy sẽ được thông báo qua Telegram Employee Bot nếu nhân viên có liên kết đang hoạt động. Cấu hình `TELEGRAM_EMP_BOT_TOKEN`; lỗi gửi được retry tối đa 3 lần. Chưa liên kết bot sẽ hiển thị trạng thái cần báo thủ công trên hồ sơ nhân viên.

## Import, hợp đồng, vận hành và MCP

- Tab **Import hồ sơ** nhận CSV UTF-8 hoặc đọc vùng ô Google Sheets bằng OAuth đến 10 MB/10.000 dòng. Import chỉ tạo mã nhân viên mới, có bước kiểm tra và xác nhận đúng snapshot; không ghi đè hồ sơ. Có thể lưu mapping tên cột nguồn sang trường API theo từng người dùng; dữ liệu cột chưa map sẽ bị bỏ. Google OAuth cần quyền đọc Spreadsheet.
- Tab **Hợp đồng** đăng ký mẫu DOCX đã đặt trong `HR_AI/templates/contracts/` trên máy Desktop Agent. Tạo hợp đồng cần chuẩn bị/xem tóm tắt rồi xác nhận; hệ thống lưu DOCX và PDF nháp. Cần cấu hình `LIBREOFFICE_PATH`. Đánh dấu đã ký là thao tác riêng của HR. In yêu cầu Windows, `pywin32`, LibreOffice và `SUMATRA_PDF_PATH`; chỉ in DOCX/PDF thuộc thư mục hợp đồng/workspace, sau xác nhận theo hash nội dung.
- Tab **Vận hành** hiển thị heartbeat, sự cố và các lần backup. Cảnh báo sự cố lưu trạng thái theo người nhận và thử lại có backoff tối đa 5 lần; lỗi cuối cùng hiện rõ trong trạng thái delivery/audit. Chạy worker backup riêng bằng `python -m apps.workers.backup_worker`. Backup cần `BACKUP_ENCRYPTION_KEY` (khóa AES-256, lưu ngoài máy), `BACKUP_DRIVE_FOLDER_ID`, OAuth Google có scope `drive.file` cho backup, `spreadsheets.readonly` cho import và `gmail.readonly` cho Gmail, cùng `pg_dump` và `pg_restore`. Khôi phục thủ công vào DB được chỉ định bằng `python scripts/restore.py <backup.opb> --database-url <URL> --data-root <thư-mục>`; script yêu cầu nhập `RESTORE`.
- HR ngày làm việc mặc định thứ Hai–thứ Sáu. Có thể đặt `WORKING_DAYS=MON,TUE,WED,THU,FRI,SAT` và `HR_HOLIDAYS=YYYY-MM-DD,YYYY-MM-DD` trong `.env`. API xác minh hỗ trợ buổi nghỉ AM/PM; email tự động vẫn chỉ duyệt những khoảng ngày đầy đủ, tường minh.
- Xung đột tài liệu có lựa chọn áp dụng A, áp dụng B, từ chối B hoặc áp dụng cả hai với ghi chú phạm vi bắt buộc. Ghi chú phạm vi đi cùng kết quả tìm kiếm; câu trả lời cần hỏi lại nếu không xác định được phạm vi. Trang Wiki nguồn bị đánh dấu cần rà soát. Cảnh báo gửi qua Executive Bot Telegram đến người có quyền, retry tối đa 5 lần; quyết định thực hiện trong Dashboard.
- MCP mặc định tắt. Superadmin thêm server trong tab **MCP**, khám phá rồi duyệt từng tool và cấp quyền trong ma trận RBAC. Tool có tác dụng phụ cần mã xác nhận dùng một lần; payload được mã hóa, hash theo người dùng/tool/định nghĩa, hết hạn sau 10 phút và chỉ thực thi đúng payload đã lưu. stdio chỉ chạy command trong `MCP_ALLOWED_COMMANDS`; bí mật chỉ tham chiếu qua tên biến môi trường.

Các module trên đã có migration mới. Chạy `alembic upgrade head` sau khi sao lưu DB. Các luồng chưa được kiểm thử end-to-end; cần cấu hình thiết bị/tài khoản bên ngoài trước khi sử dụng thật.

Desktop Agent chạy trên máy Windows được cấp quyền. Tab **Tài liệu máy HR** cho phép sửa tối đa 500 ô XLSX trên bản sao mới trong `HR_AI/workspace`; công thức có sẵn được giữ nguyên, không cho nhập công thức mới, thao tác cần payload xác nhận đã mã hóa và dùng một lần. OCR PDF scan/ảnh cần cài `pip install -e '[desktop]'`, Tesseract với gói ngôn ngữ Vietnamese và English, cùng Poppler; cấu hình `TESSERACT_CMD`, `POPPLER_PATH`, `OCR_LANGUAGES`. PDF merge/rotate/trích trang chỉ đọc/ghi trong `HR_AI/workspace`; Dashboard chuẩn bị thao tác rồi xác nhận một lần trong 10 phút, Core lưu payload mã hóa và không nhận payload thay thế ở bước thực thi.
