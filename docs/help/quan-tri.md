# Hướng dẫn cấu hình cho quản trị viên

## Trung tâm quản trị
Superadmin mở Trung tâm quản trị (mục cuối menu bên trái) để vào các khu vực: Tài khoản & quyền; AI & nhà cung cấp; Tự động hóa & tri thức tool; Tích hợp MCP; Vận hành, máy HR & sao lưu; Tài liệu & công cụ máy HR; Mẫu hợp đồng & in; Quy trình nghiệp vụ; Danh mục tool (chỉ xem). Mọi thay đổi cấu hình đều được ghi nhật ký audit.

## Tài khoản, vai trò và quyền
Tab Vai trò & quyền: tạo tài khoản, gán vai trò (Superadmin, CEO, Phó giám đốc, Kế toán, HR, Nhân viên), chỉnh ma trận quyền và phạm vi (bản thân, phòng ban, toàn công ty). Quyền được kiểm tra ở tầng code cho mọi yêu cầu, không dựa vào lời nhắc cho AI. Ví dụ quyền hay chỉnh: `hr.employee.write` (sửa hồ sơ, tạo mã liên kết chat), `documents.print` (in qua chat), `docs.conflict.decide` (quyết định tài liệu mâu thuẫn). Danh mục tool cho biết mỗi tool cần quyền nào và vai trò nào đang dùng được.

## AI và nhà cung cấp
Khu AI & nhà cung cấp chọn model cho từng tác vụ (chat, tool, embedding, đọc ảnh), nhập API key (được mã hóa) và chính sách dữ liệu: dữ liệu nhạy cảm chỉ gửi model chạy cục bộ nếu chính sách yêu cầu. Mọi lời gọi AI đi qua LLM Gateway, không gọi thẳng nhà cung cấp từ nghiệp vụ. Có thể sửa lời nhắc hệ thống của trợ lý tại đây.

## Xin nghỉ qua chat
Tự động hóa & tri thức tool, mục Xin nghỉ qua chat:
- Soạn sẵn email và hướng dẫn (mặc định): trợ lý kiểm tra ngày, số dư rồi đưa email để nhân viên tự gửi HCNS. Điền Email nhận đơn của HCNS và Lưu ý thêm (ví dụ CC quản lý trực tiếp).
- Gửi yêu cầu thẳng vào hàng chờ HR: nhân viên bấm xác nhận mã, đơn vào tab Duyệt nghỉ phép.
Biến môi trường tương ứng: `LEAVE_CHAT_MODE` (`email_guide` hoặc `submit`), `LEAVE_EMAIL_TO`, `LEAVE_EMAIL_NOTE`; cấu hình trên Dashboard được ưu tiên.

## Gmail watcher (đọc email xin nghỉ)
Watcher kiểm tra hộp thư HCNS định kỳ (mặc định 2 phút) theo query, mặc định thư chưa đọc có nhãn `HR-AI`, rồi đưa đơn vào tab Duyệt nghỉ phép. Hai cách kết nối, chọn tại Tự động hóa, mục Kết nối Gmail watcher:
- Gmail API: cần file OAuth client Google (`GOOGLE_OAUTH_CLIENT_FILE`) và token (`GOOGLE_OAUTH_TOKEN_FILE`); kiểm tra được người gửi thật (SPF/DKIM).
- Chrome đã đăng nhập trên máy HR: Desktop Agent đọc Gmail trong Chrome mở với `--remote-debugging-port=9222`; thư mở ra thành đã đọc và không bao giờ được tự duyệt.
Nên tạo bộ lọc Gmail gắn nhãn `HR-AI` cho thư có "xin nghỉ". Email được đọc tự động cần dòng "Mã nhân viên: …" và đúng hai ngày dạng dd/mm/yyyy. Tự duyệt mặc định tắt; chỉ Superadmin bật được, kèm số ngày tối đa.

## Lịch làm việc và ngày lễ
Tự động hóa & tri thức tool, mục Lịch làm việc & ngày lễ: chọn ngày làm việc trong tuần và nhập ngày lễ. Dùng để đếm ngày công khi xin nghỉ và duyệt nghỉ. Ngày nghỉ HR đăng trong tab Sự kiện & nghỉ lễ cũng được loại khỏi ngày công.

## Desktop Agent, OCR và trình duyệt
Desktop Agent là dịch vụ trên máy HR, chỉ làm việc trong thư mục sandbox (HR_AI): đọc và sửa file Office/PDF, OCR bản scan, điền mẫu Word, in, đọc và điền web. Core gọi nó bằng `DESKTOP_AGENT_URL` và `DESKTOP_AGENT_TOKEN`. Tại Vận hành, máy HR & sao lưu: đổi thư mục sandbox, công tắc dừng mọi thao tác, cài đặt OCR (ngôn ngữ, DPI, số trang), whitelist tên miền và hành động trình duyệt (mặc định rỗng, chỉ đọc). Agent không đọc mật khẩu, cookie của Chrome. In cần máy in Windows (pywin32, SumatraPDF) hoặc CUPS trên macOS/Linux; DOCX cần LibreOffice (`LIBREOFFICE_PATH`).

## MCP
Tích hợp MCP mặc định tắt. Chỉ Superadmin thêm và duyệt server, duyệt từng tool; tool MCP đi qua cùng kiểm tra quyền, xác nhận và audit như tool nội bộ. Nội dung từ MCP được coi là không tin cậy.

## Sao lưu và khôi phục
Worker sao lưu chạy hằng ngày lúc 02:00 (`BACKUP_CRON`, hoặc chọn lịch trong Vận hành), giữ bản mã hóa trong `BACKUP_DIR` (mặc định 14 bản) và tùy chọn đẩy lên Google Drive. Mỗi `BACKUP_DRILL_DAYS` ngày (mặc định 7) hệ thống tự khôi phục bản mới nhất vào một DB tạm để kiểm tra rồi xóa; kết quả hiện ở tab Vận hành, thất bại thì báo Superadmin/CEO. Cần `BACKUP_ENCRYPTION_KEY`: cất một bản ngoài máy, mất khóa thì không khôi phục được. Định kỳ chép thư mục sao lưu ra ổ ngoài hoặc Drive. Khôi phục thủ công bằng `python scripts/restore.py <file.opb> --database-url <URL> --data-root <thư mục>`.

## Chạy dịch vụ và tự khởi động lại
- macOS: `deploy/macos/officepilot.sh install` cài Core, worker, bot, nhắc việc, sao lưu, Desktop Agent và Dashboard thành dịch vụ tự chạy khi đăng nhập, tự chạy lại khi dừng; `status` xem trạng thái, `logs <tên>` xem log, `restart` khởi động lại. Gmail watcher chỉ được cài khi đã cấu hình OAuth. Docker Desktop cần bật Start at login để PostgreSQL tự chạy.
- Windows: `deploy/windows/install_services.ps1` cài các dịch vụ qua NSSM.
- Tab Vận hành hiển thị heartbeat từng thành phần và sự cố; thành phần ngừng quá 2 phút sẽ tạo sự cố và nhắn Superadmin/CEO đã liên kết chat.

## Bot Telegram và Discord
Token bot đặt trong `.env`: `TELEGRAM_EMP_BOT_TOKEN`, `DISCORD_EMP_BOT_TOKEN` (bot nhân viên) và token bot điều hành nếu dùng. Bot chỉ xử lý tin nhắn riêng; trên Discord có lệnh `/ask` dùng trong kênh, câu trả lời gửi riêng. Đổi tên hiển thị trợ lý bằng `ASSISTANT_NAME`. Trả lời từng đoạn bật mặc định, tắt bằng `LIVE_REPLY_ENABLED=false`; thời gian nhớ hội thoại chỉnh bằng `AGENT_SESSION_TTL_MINUTES` (mặc định 480).

## Biến môi trường và bí mật
Bí mật (token bot, khóa mã hóa `FIELD_ENCRYPTION_KEY`, `APP_SECRET_KEY`, `BACKUP_ENCRYPTION_KEY`, `INTERNAL_TOKEN`, database URL, OAuth) chỉ đặt trong `.env` hoặc `.env.local` trên máy chủ, không nhập vào Dashboard, không gửi qua chat, không commit lên Git. Danh sách đầy đủ có trong `.env.example`.

## Cập nhật phiên bản
Sao lưu DB, lấy code mới (`git pull`), chạy `alembic upgrade head` và `python scripts/seed_rbac.py` (thêm quyền mới nếu có), rồi khởi động lại dịch vụ (`deploy/macos/officepilot.sh restart` trên macOS).
