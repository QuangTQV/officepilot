# Giả định đang dùng

- Nền M0 đã có; phần lõi M1 cho hồ sơ nhân viên/phòng ban, RBAC, đăng nhập và Dashboard cơ bản đã được triển khai. Chưa chạy build/test theo yêu cầu quy trình hiện tại. M2–M10 chưa được bật.
- Môi trường mục tiêu theo đặc tả là Python 3.12 và PostgreSQL 16 + pgvector. Gateway giữ `fake` cho extraction/test; profile chat và embedding hiện cấu hình Azure trong `config/llm.yaml`.
- `FIELD_ENCRYPTION_KEY` dùng định dạng Fernet chuẩn do `cryptography` hỗ trợ. Tạo key bằng `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` và lưu ngoài repo.
- API `/health` chỉ kiểm tra tiến trình; `/ready` kiểm tra kết nối PostgreSQL.
- Audit metadata được che theo tên trường nhạy cảm; không ghi nội dung prompt/response của LLM. Bảng audit có trigger PostgreSQL từ chối UPDATE/DELETE và lưu hash liên kết.
- Khi yêu cầu LLM có `sensitivity=high` và cấu hình local-only đang bật, gateway chỉ chọn profile `local_only`; không có profile phù hợp thì từ chối.
- Profile `agent_main` dùng Azure OpenAI theo cấu hình của dự án Learnly; các biến endpoint, API key, deployment nằm trong `.env` (không commit). API version mặc định là `2025-04-01-preview`.
- `SENSITIVE_DATA_LOCAL_ONLY=true` vẫn bật. Dữ liệu nhạy cảm không được gửi tới Azure; cần cấu hình model local riêng trước khi bật các luồng xử lý nhạy cảm.
- Embedding dùng Azure OpenAI deployment `text-embedding-3-small`, 1536 chiều, cùng Azure resource/credential của profile chat. `LLMGateway.embed(..., sensitivity="high")` từ chối gửi nội dung nhạy cảm lên cloud khi local-only đang bật; embedding thông thường được gửi tới Azure.

- M1 hiện có đăng nhập, khóa sau 5 lần sai trong 15 phút, phiên 30 phút không hoạt động, hồ sơ nhân viên/phòng ban, lịch sử hồ sơ, tab đọc hợp đồng/phép/lương/trạng thái Telegram, vai trò/quyền, override và scope phòng ban. Tài khoản Superadmin đầu tiên được tạo tương tác bằng script CLI; không có mật khẩu mặc định. Các thay đổi và giá trị khởi tạo hồ sơ được ghi vào `employee_history`; CCCD được che trong lịch sử. Tab đọc hợp đồng/phép/lương cần dữ liệu được nạp riêng; API ghi các loại bản ghi đó và luồng Telegram link thuộc các phần sau. Chưa chạy kiểm tra/build.
