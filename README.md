# HR AI Agent

HR AI Agent theo lộ trình trong đặc tả. Repository có nền M0/M1, Telegram/Discord, queue/worker nền tảng, read-only HR tools, ingest/search tài liệu và nền Desktop Agent/browser. Các tính năng chưa hoàn tất được ghi trong `memory.md` và `docs/ASSUMPTIONS.md`; chưa xác minh end-to-end.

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

Sửa `config/llm.yaml` để chọn provider cho từng profile. Chat và embedding hiện tham chiếu Azure qua biến môi trường; extraction vẫn dùng `fake` cho phát triển. Cấu hình profile được đọc lại khi file thay đổi. API key chỉ tham chiếu qua tên biến môi trường; không đặt bí mật trong YAML.

Profile dùng `data_policy: local_only` cho endpoint cục bộ. Với `SENSITIVE_DATA_LOCAL_ONLY=true`, request nhạy cảm bị chặn khỏi Azure; gateway chưa tự tải hoặc cấu hình model local.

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

Watcher đọc query/label được cấu hình trong `GMAIL_QUERY` (mặc định `label:HR-AI is:unread`), cần `GOOGLE_OAUTH_CLIENT_FILE`, `GOOGLE_OAUTH_TOKEN_FILE` và `FIELD_ENCRYPTION_KEY`. Khởi chạy bằng `python -m apps.workers.gmail_watcher`. Mặc định thư nghỉ vào hàng HR xác minh. HR có thể mở email, nhập mã nhân viên và ngày đã đối chiếu, rồi chọn **Xác minh & tạo đơn nghỉ**; hệ thống kiểm tra nhân viên active, số dư, trùng ngày và tạo đơn approved trong cùng transaction. Chỉ bật tự duyệt bằng `GMAIL_LEAVE_AUTO_APPROVE_ENABLED=true` kèm `GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS` để watcher duyệt email có cấu trúc rõ (mã nhân viên và đúng hai ngày), nhân viên active, đủ phép và không trùng kỳ. Email mơ hồ vẫn cần HR; luồng này không dùng LLM để đoán dữ liệu. Số ngày tính theo thứ Hai–Thứ Sáu, chưa trừ ngày lễ.
