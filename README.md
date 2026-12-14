# HR AI Agent

HR AI Agent theo lộ trình trong đặc tả. Hiện đã có nền M0 và phần lõi M1: dữ liệu hồ sơ nhân viên/phòng ban, RBAC, đăng nhập Dashboard nội bộ và giao diện quản lý cơ bản. Telegram và các use case HR còn lại sẽ được bổ sung theo milestone tiếp theo.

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

Sau khi migrate, seed vai trò và quyền bằng `python scripts/seed_rbac.py`, rồi tạo Superadmin tương tác bằng `python scripts/create_superadmin.py`. Mật khẩu được băm Argon2; đăng nhập dùng cookie HttpOnly/SameSite Strict, CSRF token và phiên hết hạn sau 30 phút không hoạt động. Hồ sơ được thêm/sửa/đọc qua API có RBAC; danh sách hỗ trợ tìm kiếm, lọc và phân trang, chi tiết có lịch sử và các tab đọc hợp đồng/phép/lương/trạng thái Telegram theo quyền. CCCD lưu mã hóa ở tầng ứng dụng. Tài khoản Superadmin cuối không thể bị gỡ hoặc vô hiệu hóa.

## Phát triển

```bash
pytest -q
ruff check .
python scripts/check_provider_boundaries.py
```

Không commit `.env`, token, khóa mã hóa hoặc dữ liệu nhân sự. Xem [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) để biết phạm vi hiện tại.

