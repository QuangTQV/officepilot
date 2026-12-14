# Giả định đang dùng

- Nền M0 và phần lõi M1 đã được triển khai. M2 có liên kết Telegram/Discord, kiểm tra identity, tiếp nhận và quản lý job queue. Worker, Agent Runtime/ToolRunner, notifier và HR tools chưa triển khai; job chưa được thực thi. Chưa chạy build/test/migration trong các phiên triển khai gần đây. M3–M10 chưa triển khai.
- Môi trường mục tiêu theo đặc tả là Python 3.12 và PostgreSQL 16 + pgvector. Gateway giữ `fake` cho extraction/test; profile chat và embedding hiện cấu hình Azure trong `config/llm.yaml`.
- `FIELD_ENCRYPTION_KEY` dùng định dạng Fernet chuẩn do `cryptography` hỗ trợ. Tạo key bằng `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` và lưu ngoài repo.
- API `/health` chỉ kiểm tra tiến trình; `/ready` kiểm tra kết nối PostgreSQL.
- Audit metadata được che theo tên trường nhạy cảm; không ghi nội dung prompt/response của LLM. Bảng audit có trigger PostgreSQL từ chối UPDATE/DELETE và lưu hash liên kết.
- Khi yêu cầu LLM có `sensitivity=high` và cấu hình local-only đang bật, gateway chỉ chọn profile `local_only`; không có profile phù hợp thì từ chối.
- Profile `agent_main` dùng Azure OpenAI theo cấu hình của dự án Learnly; các biến endpoint, API key, deployment nằm trong `.env` (không commit). API version mặc định là `2025-04-01-preview`.
- `SENSITIVE_DATA_LOCAL_ONLY=true` vẫn bật. Dữ liệu nhạy cảm không được gửi tới Azure; cần cấu hình model local riêng trước khi bật các luồng xử lý nhạy cảm.
- Embedding dùng Azure OpenAI deployment `text-embedding-3-small`, 1536 chiều, cùng Azure resource/credential của profile chat. `LLMGateway.embed(..., sensitivity="high")` từ chối gửi nội dung nhạy cảm lên cloud khi local-only đang bật; embedding thông thường được gửi tới Azure.

- UC-03: mã liên kết Telegram/Discord có 8 ký tự, hiệu lực 10 phút, chỉ dùng một lần; DB chỉ lưu HMAC-SHA256 dùng `APP_SECRET_KEY`. Mỗi nhân viên có thể có mã còn hạn riêng theo từng nền tảng; tạo mã mới làm vô hiệu mã cũ cùng nền tảng. Chỉ Superadmin (`rbac.manage`) được tạo/gỡ liên kết. Internal endpoint yêu cầu `INTERNAL_TOKEN`; Gateway chỉ gọi endpoint cho private chat/DM.
- UC-01/02: Core kiểm tra bot permission qua `authorize`; Employee Bot yêu cầu tài khoản gắn hồ sơ employee. Rate-limit 20 tin/phút được giữ trong RAM của process Gateway theo nền tảng và numeric ID. UC-34–37 có queue/worker và Gateway trả kết quả; Agent Runtime hiện có read-only HR tools một phần. Worker cần local LLM khi `SENSITIVE_DATA_LOCAL_ONLY=true`; worker/migration chưa được kiểm thử hay chạy.
- Discord được tích hợp như cùng một cặp kênh Employee/Executive, với token riêng cho mỗi bot. Chỉ DM cá nhân được xử lý; mã `!link` riêng biệt với Telegram, identity lưu Discord snowflake riêng. Discord Gateway chỉ bật nhận DM, tắt message cache và không yêu cầu message-content privileged intent vì nội dung chỉ đọc từ DM. Rate-limit trong RAM dùng khóa nền tảng + numeric ID.

- M1 hiện có đăng nhập, khóa sau 5 lần sai trong 15 phút, phiên 30 phút không hoạt động, hồ sơ nhân viên/phòng ban, lịch sử hồ sơ, tab đọc hợp đồng/phép/lương/trạng thái Telegram/Discord, vai trò/quyền, override và scope phòng ban. Tài khoản Superadmin đầu tiên được tạo tương tác bằng script CLI; không có mật khẩu mặc định. Các thay đổi và giá trị khởi tạo hồ sơ được ghi vào `employee_history`; CCCD được che trong lịch sử. Tab đọc hợp đồng/phép/lương cần dữ liệu được nạp riêng. Chưa chạy kiểm tra/build.

- M3 đang có ingest plain-text nội bộ và tìm kiếm lexical/vector cho tài liệu chính sách. File TXT/MD/DOCX/PDF có thể được nạp qua Telegram/Discord DM bằng internal upload API; ingest chặn một số pattern PII cơ bản, cần detector đầy đủ và kiểm duyệt trước production.

- Web search dùng SearXNG tự host khi `SEARCH_PROVIDER=searxng`; mặc định tắt. Chrome CDP dùng whitelist domain rỗng mặc định; đọc tự động, fill/select ở chế độ draft; click/press/submit cần xác nhận bằng `/confirm` hoặc `!confirm`. Pending confirmation lưu RAM Desktop Agent và mất khi restart.
