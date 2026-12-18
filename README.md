<div align="center">

<img src="docs/images/bot-avatar.png" alt="Em Thu Chi HR" width="96">

# OfficePilot · HR AI Agent

**Em Thu Chi HR – trợ lý nhân sự tiếng Việt chạy cục bộ trên máy HR.** Nhân viên hỏi đáp và gửi yêu cầu qua Telegram/Discord; HR theo dõi, duyệt và cấu hình trên Dashboard nội bộ. Dữ liệu nhân sự ở lại trong công ty, mọi thao tác quan trọng đều cần người xác nhận.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Core%20API-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)
![React](https://img.shields.io/badge/React%20%2B%20Vite-Dashboard-61DAFB?logo=react&logoColor=black)
![Telegram & Discord](https://img.shields.io/badge/Chat-Telegram%20%7C%20Discord-26A5E4?logo=telegram&logoColor=white)

</div>

![Tổng quan Dashboard](docs/images/dashboard-overview.png)

> Ảnh chụp dùng dữ liệu giả lập; không có thông tin nhân sự thật.

## Mục lục

- [Tính năng chính](#tính-năng-chính)
- [Giao diện](#giao-diện)
- [Kiến trúc](#kiến-trúc)
- [Nguyên tắc an toàn](#nguyên-tắc-an-toàn)
- [Chạy local](#chạy-local)
- [Hướng dẫn theo từng phần](#llm-gateway)
- [Phát triển](#phát-triển)

## Tính năng chính

| Nhóm | Trợ lý làm được |
| --- | --- |
| **Hỏi đáp nhân sự** | Tra cứu số phép, hợp đồng, hồ sơ của chính người hỏi; trả lời theo quy chế, chính sách trong kho tri thức có trích dẫn nguồn. |
| **Trò chuyện tự nhiên** | Bot "Em Thu Chi HR" nhớ ngữ cảnh trong 8 giờ (gõ `/new` để bắt đầu lại); gửi ngay một tin "đang xử lý", hiện bước đang làm và chữ đang viết rồi thay bằng câu trả lời cuối. Bảng markdown (Telegram/Discord không hiển thị được) tự chuyển thành khối căn cột nếu hẹp, hoặc danh sách từng dòng nếu rộng. |
| **Đánh giá câu trả lời** | Mỗi câu trả lời có nút 👍/👎; trang Tổng quan hiển thị tỷ lệ tự giải quyết, mức hài lòng, thời gian trả lời và các câu bị chê để HR xem lại. |
| **Đi muộn, vắng mặt** | Nhân viên nhắn "mai em đi muộn 30 phút" → trợ lý soạn, người gửi bấm xác nhận, HR xem và đánh dấu trong tab riêng có tổng hợp theo tháng. Không trừ phép, không tự phạt. |
| **Việc định kỳ HCNS** | Danh sách việc hằng ngày/tuần/tháng và theo âm lịch (mùng 1, rằm) được nhắc trong bản tin buổi sáng; nhập từ file Excel quy trình bằng `scripts/import_recurring_tasks.py`. |
| **Nghỉ phép** | Nhân viên nhắn bot xin nghỉ: mặc định bot kiểm tra ngày, số dư rồi soạn sẵn email để nhân viên tự gửi HCNS; hoặc (tùy cấu hình) gửi thẳng vào hàng chờ HR sau khi bấm **Xác nhận**. Gmail watcher đọc email xin nghỉ. HR duyệt từng đơn hoặc hàng loạt, hệ thống kiểm tra số dư và trùng ngày. |
| **Chuyển cho HR** | Việc trợ lý không tự giải quyết được được chuyển cho HR kèm tóm tắt và nội dung trò chuyện; câu trả lời của HR gửi về đúng chat của người hỏi. |
| **File và link** | Đọc PDF, Word, Excel, CSV, ảnh gửi trong chat; phân tích bảng (lọc, nhóm, tổng, trung bình…); mở link trong whitelist, đọc tiếp các trang và file được liên kết. |
| **Giấy tờ, sự kiện** | Soạn đơn, biên bản, quyết định từ mẫu Word của công ty và gửi file về chat; HR đăng sự kiện, nghỉ lễ và thông báo cho cả công ty, phòng ban hoặc nhóm. |
| **Văn phòng** | Desktop Agent trên máy HR: đọc/sửa XLSX trên bản sao, gộp/xoay/trích PDF, OCR bản scan, tạo hợp đồng từ mẫu DOCX và xuất PDF, in có xác nhận. Sửa Excel, xử lý PDF và in làm được ngay trong chat. |
| **Trình duyệt** | Điền và gửi biểu mẫu web nhiều bước sau khi người dùng xác nhận; dùng phiên Chrome đã đăng nhập mà không đọc cookie hay mật khẩu. |
| **Chủ động nhắc việc** | Bản tin buổi sáng (hợp đồng sắp hết hạn, đơn chờ quá hạn) và báo cáo tuần cho lãnh đạo, theo đúng phạm vi quyền của từng người. |
| **Quản trị** | Phân quyền theo vai trò và phạm vi phòng ban, chọn model AI cho từng tác vụ, danh mục tool, MCP (mặc định tắt), giám sát dịch vụ. |
| **Vận hành** | Sao lưu mã hóa hằng ngày, tự thử khôi phục mỗi tuần; các tiến trình chạy thành dịch vụ tự khởi động lại, ngừng hoạt động thì báo Superadmin/CEO. |

## Giao diện

<table>
  <tr>
    <td width="50%"><img src="docs/images/dashboard-verification.png" alt="Duyệt nghỉ phép"><br><b>Duyệt nghỉ phép</b> · chọn nhiều đơn gửi qua chat để duyệt một lần.</td>
    <td width="50%"><img src="docs/images/dashboard-handoffs.png" alt="Yêu cầu chuyển HR"><br><b>Yêu cầu chuyển HR</b> · câu hỏi trợ lý không tự giải quyết được.</td>
  </tr>
  <tr>
    <td><img src="docs/images/dashboard-employees.png" alt="Hồ sơ nhân viên"><br><b>Hồ sơ nhân viên</b> · tìm kiếm, lọc theo phòng ban và trạng thái.</td>
    <td><img src="docs/images/dashboard-permissions.png" alt="Vai trò và quyền"><br><b>Vai trò & quyền</b> · ma trận quyền có tìm kiếm, nhóm và phạm vi.</td>
  </tr>
  <tr>
    <td><img src="docs/images/dashboard-admin.png" alt="Trung tâm quản trị"><br><b>Trung tâm quản trị</b> · AI, tự động hóa, MCP, vận hành, máy HR.</td>
    <td><img src="docs/images/dashboard-login.png" alt="Đăng nhập"><br><b>Đăng nhập</b> · Dashboard chỉ chạy trên <code>127.0.0.1</code>.</td>
  </tr>
</table>

### Trên điện thoại

![Giao diện điện thoại](docs/images/dashboard-mobile.png)

Trên màn hình nhỏ, menu chuyển thành thanh điều hướng ở cuối màn hình (có số việc đang chờ và nút đăng xuất), bảng hiển thị thành thẻ có nhãn từng cột, ô nhập đủ lớn để không bị phóng to khi chạm.

## Kiến trúc

```mermaid
flowchart LR
  subgraph Chat["Kênh chat (chỉ DM)"]
    TG[Telegram bot]
    DC[Discord bot]
  end
  GW[Gateway<br/>apps/telegram_gateway]
  Q[(Hàng đợi job)]
  W[Queue worker + Agent<br/>apps/agent_runtime]
  LLM[LLM Gateway<br/>packages/llm_gateway]
  CORE[Core API · FastAPI<br/>RBAC · audit · mã hóa]
  DB[(PostgreSQL + pgvector)]
  DASH[Dashboard HR<br/>React · 127.0.0.1]
  DA[Desktop Agent<br/>file · Office · Chrome · máy in]
  GM[Gmail watcher]

  TG --> GW
  DC --> GW
  GW --> CORE
  CORE --> Q --> W
  W --> LLM
  W --> CORE
  CORE --> DB
  DASH --> CORE
  CORE --> DA
  GM --> CORE
```

| Thư mục | Vai trò |
| --- | --- |
| `apps/core` | FastAPI, nghiệp vụ HR, RBAC, audit, migrations Alembic |
| `apps/telegram_gateway` | Bot Telegram/Discord, liên kết tài khoản, nút xác nhận |
| `apps/agent_runtime` | Vòng lặp agent, Tool Registry, ToolRunner |
| `apps/workers` | Queue worker, Gmail watcher, nhắc việc, sao lưu |
| `apps/desktop_agent` | Dịch vụ duy nhất được thao tác file, Office, Chrome, máy in |
| `apps/dashboard` | Dashboard HR (React + Vite + TypeScript) |
| `packages/llm_gateway` | Provider/model độc lập; SDK chỉ nằm trong `providers/` |
| `packages/file_reader` | Trích văn bản và truy vấn bảng an toàn (không chạy code) |

## Nguyên tắc an toàn

- **AI không tự duyệt.** Đơn nghỉ, tài liệu có hiệu lực, hợp đồng, in ấn, gửi biểu mẫu và email đều cần người có quyền xác nhận; sau xác nhận chỉ chạy đúng payload đã lưu (kiểm tra hash).
- **Least privilege ở tầng code.** Mọi tool call dùng quyền của chính người gửi; phạm vi được áp khi truy vấn, không dựa vào prompt.
- **Audit chỉ ghi thêm,** không lưu nội dung nhạy cảm.
- **Dữ liệu ở lại máy HR.** Trường nhạy cảm và token được mã hóa; dữ liệu nhạy cảm chỉ gửi tới model local trừ khi Superadmin chủ động cho phép.
- **Nội dung bên ngoài là dữ liệu, không phải lệnh** (email, file, web, OCR, MCP).

Trạng thái hiện tại: các luồng lõi đã có và được kiểm thử tự động, nhưng nhiều phần chưa thử với dịch vụ thật (Windows/máy in, Gmail OAuth, bot thật). Xem [`memory.md`](memory.md) và [`docs/ASSUMPTIONS.md`](docs/ASSUMPTIONS.md) trước khi triển khai.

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

Mở `http://127.0.0.1:5173` (Vite tự chuyển sang cổng khác nếu 5173 đang bận). API chỉ nên bind `127.0.0.1`; không mở Dashboard ra mạng công cộng.

- `GET http://127.0.0.1:8000/health`: tiến trình API.
- `GET http://127.0.0.1:8000/ready`: API và PostgreSQL.
- OpenAPI: `http://127.0.0.1:8000/docs`.


### Chạy như dịch vụ, tự khởi động lại

- **macOS:** `deploy/macos/officepilot.sh install` build Dashboard và cài Core, worker, bot, nhắc việc, sao lưu, Desktop Agent, Dashboard (cổng 5174) thành LaunchAgent: tự chạy khi đăng nhập, tự chạy lại khi tiến trình dừng. Sau `git pull` chạy `deploy/macos/officepilot.sh restart`; xem trạng thái bằng `status`, log bằng `logs <tên>` (log ở `~/Library/Logs/OfficePilot`). Cấu hình riêng của máy (không commit) đặt trong `.env.local`, nạp sau `.env`. Docker Desktop cần bật "Start at login" để PostgreSQL tự chạy.
- **Windows:** `deploy/windows/install_services.ps1` cài các dịch vụ qua NSSM với chế độ tự khởi động lại.
- Thành phần nào ngừng gửi heartbeat quá 2 phút sẽ tạo sự cố và nhắn Superadmin/CEO đã liên kết chat.

## LLM Gateway

Profile `agent_main` và `extraction` hiện dùng Qwen cục bộ qua `LOCAL_LLM_BASE_URL` (mặc định trong YAML là `http://100.127.77.5:8080/v1`); cấu hình này đặt `data_policy: local_only`. Embedding mặc định dùng BGE-M3 chạy CPU cục bộ; cài thêm `pip install -e '.[local-embeddings]'`. Lần đầu chạy, Sentence Transformers tải model weights vào Hugging Face cache; nội dung HR chỉ được đưa vào inference cục bộ. Superadmin có thể đổi provider/model/endpoint, chính sách dữ liệu, limits, fallback và system prompt cho chat; cấu hình DB áp dụng cho yêu cầu mới. Embedding local/Azure cũng cấu hình trong Dashboard; Azure key được mã hóa, còn đổi model/dimensions có thể cần rebuild vector. API key nhập vào Dashboard được mã hóa trong DB hoặc tham chiếu biến môi trường; giao diện không trả key đã lưu. Nút **Kiểm tra kết nối** gửi một lời nhắc thử ngắn tới profile chat đã lưu.

Sau khi áp dụng migration đổi model embedding, chạy `python scripts/rebuild_embeddings.py` để tạo lại vector cho đoạn tài liệu và Wiki cũ. Lệnh xử lý theo batch và chỉ cập nhật các vector đang trống; cần chạy sau khi cài model local và có kết nối PostgreSQL.

Profile `embedding` có `data_policy: local_only`; request embedding không gửi văn bản tới Azure/OpenRouter. Với `SENSITIVE_DATA_LOCAL_ONLY=true`, request chat nhạy cảm cũng chỉ chạy qua profile local.

## Trung tâm quản trị Superadmin

Tab **Trung tâm quản trị** là điểm vào các khu vực cấu hình: tài khoản/quyền, AI/provider/embedding/prompt, Gmail/lịch phép/tự động hóa, tài liệu tham chiếu theo tool, MCP, vận hành/sao lưu, Desktop Agent/sandbox/công tắc dừng/whitelist trình duyệt, import và mẫu hợp đồng. Trang **Danh mục tool** (chỉ xem) liệt kê từng tool của trợ lý: việc tool làm, tham số, quyền cần có, mức rủi ro, có cần người gửi xác nhận, vai trò nào đang được dùng và số lần gọi trong 30 ngày. Thẻ tổng quan cho biết số tool, tài liệu, MCP server và trạng thái thành phần dịch vụ trước khi mở trang chi tiết. API key AI nhập tại Dashboard được mã hóa; OAuth client/token, bot token, khóa mã hóa, database URL và internal token vẫn phải đặt ở máy chủ/secret store để tránh biến Dashboard thành nơi quản lý thông tin xác thực máy chủ.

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
alembic upgrade head --sql
```

Ảnh trong README nằm ở `docs/images/` và được chụp từ một database thử nghiệm chứa dữ liệu giả lập.

Không commit `.env`, token, khóa mã hóa hoặc dữ liệu nhân sự. Xem [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) để biết phạm vi hiện tại.


## Gmail watcher (thư cần HR xác minh)

Watcher đọc query/label được cấu hình trong `GMAIL_QUERY` (mặc định `label:HR-AI is:unread`), cần `GOOGLE_OAUTH_CLIENT_FILE`, `GOOGLE_OAUTH_TOKEN_FILE` và `FIELD_ENCRYPTION_KEY`. Khởi chạy bằng `python -m apps.workers.gmail_watcher`. Mặc định thư nghỉ vào hàng HR xác minh. HR có thể mở email, nhập mã nhân viên, ngày và buổi nghỉ đã đối chiếu để tạo, hủy hoặc thay thế đơn nghỉ; hệ thống kiểm tra đơn cũ duy nhất, nhân viên active, số dư và trùng buổi trong transaction. Email trùng không tạo đơn lần hai. Khi Superadmin bật `GMAIL_SEND_ENABLED=true` và token OAuth có scope `gmail.send`, HR có quyền `email.send` trả lời người gửi ngay trong chi tiết email: Dashboard điền sẵn nội dung theo lý do cần xác minh, HR sửa, xem trước rồi bấm xác nhận gửi. Người nhận luôn là người gửi email gốc, trong cùng luồng thư; lịch sử nằm trong bảng `outgoing_emails`. Superadmin có thể bật/tắt tự động duyệt và đặt giới hạn số ngày trong tab **Cấu hình AI & tool**; Dashboard lưu cấu hình vào DB và ưu tiên hơn `GMAIL_LEAVE_AUTO_APPROVE_ENABLED`/`GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS`. Mặc định tắt. Watcher chỉ tự duyệt khi có mã nhân viên và đúng hai ngày tường minh, người gửi khớp email đã đăng ký, xác thực SPF/DKIM hoặc DMARC đạt, nhân viên active, đủ phép và không trùng kỳ. Email mơ hồ hoặc không đạt mọi điều kiện vẫn cần HR; luồng này không dùng LLM để đoán dữ liệu. Lịch làm việc cấu hình qua `WORKING_DAYS` và `HR_HOLIDAYS`.

Thư đọc được tự động cần một dòng `Mã nhân viên: <mã>` và đúng hai ngày (`dd/mm/yyyy`); email do bot soạn ở chế độ xin nghỉ `email_guide` luôn theo định dạng này. Nên tạo bộ lọc Gmail tự gắn nhãn `HR-AI` cho thư có "xin nghỉ" trong tiêu đề. Trên macOS, watcher chỉ được `deploy/macos/officepilot.sh install` cài khi `.env` hoặc `.env.local` có `GOOGLE_OAUTH_TOKEN_FILE`.

**Không muốn dùng Google OAuth?** Superadmin chọn **Chrome đã đăng nhập trên máy HR** trong Vận hành → Gmail. Cách dùng:
1. Trên máy HR, mở Chrome với `--remote-debugging-port=9222` (nên dùng một profile riêng cho HR), rồi tự đăng nhập Gmail.
2. Đặt `CHROME_CDP_URL=http://127.0.0.1:9222` và chạy Desktop Agent (`python scripts/run_desktop_agent.py`); Core/worker cần `DESKTOP_AGENT_URL` và `DESKTOP_AGENT_TOKEN`.
3. Chạy Gmail watcher như bình thường. Watcher nhờ Desktop Agent đọc thư khớp query; thư mở ra sẽ thành đã đọc. Thư đọc kiểu này không bao giờ được tự duyệt.
4. Trả lời: vẫn xem trước và xác nhận trên Dashboard; Desktop Agent bấm Trả lời trong đúng luồng thư, kiểm tra người nhận là người gửi gốc rồi mới bấm Gửi.

Đơn được duyệt/hủy sẽ được thông báo qua Telegram Employee Bot nếu nhân viên có liên kết đang hoạt động. Cấu hình `TELEGRAM_EMP_BOT_TOKEN`; lỗi gửi được retry tối đa 3 lần. Chưa liên kết bot sẽ hiển thị trạng thái cần báo thủ công trên hồ sơ nhân viên.

## Xin nghỉ qua chat

Nhân viên có quyền `leave.request.submit` (mặc định cấp cho mọi vai trò ở phạm vi bản thân) có thể nhắn bot xin nghỉ. Agent chỉ gọi `submit_leave_request` khi ngày đã cụ thể. Superadmin chọn cách xử lý tại **Trung tâm quản trị → Tự động hóa → Xin nghỉ qua chat** (hoặc `LEAVE_CHAT_MODE`):

- **`email_guide` (mặc định):** bot kiểm tra ngày, ngày công, trùng đơn và số dư phép rồi gắn nguyên văn một email soạn sẵn (người nhận `LEAVE_EMAIL_TO`, tiêu đề, nội dung) vào cuối câu trả lời để nhân viên tự gửi Phòng HCNS từ email đã đăng ký. Nội dung có dòng `Mã nhân viên:` và đúng hai ngày nên Gmail watcher đọc được. Bot không lưu hay gửi gì; `LEAVE_EMAIL_NOTE` thêm một lưu ý tùy chọn (ví dụ CC quản lý).
- **`submit`:** tool soạn một mục xác minh ở trạng thái chờ xác nhận và trả về lệnh `/confirm MÃ` (Discord: `!confirm MÃ`), hiệu lực 15 phút, dùng một lần, gắn với đúng tài khoản chat. Sau khi người gửi xác nhận, mục xuất hiện trong tab **Xác minh nghỉ phép** với ngày điền sẵn.

Ở cả hai chế độ, HR vẫn là người tạo đơn đã duyệt qua đúng luồng kiểm tra số dư/trùng ngày; nhân viên nhận thông báo qua Telegram hoặc Discord (kênh họ đã liên kết) khi đơn được duyệt hoặc bị từ chối (kèm lý do HR ghi). Ngày tương đối như "thứ Sáu tuần sau" được hệ thống quy đổi bằng code; nếu người gửi đưa nhiều phương án ngày, trợ lý hỏi lại thay vì tự chọn.

Sau khi cập nhật cần chạy `alembic upgrade head` (migration `0024_chat_leave_submissions`) và `python scripts/seed_rbac.py` để thêm quyền mới cho các vai trò hiện có. Thông báo kết quả được gửi bởi Gmail watcher, nên tiến trình này phải chạy.

## Nhắc việc chủ động cho HR

`python -m apps.workers.hr_reminders` gửi mỗi ngày một bản tổng hợp qua Telegram Executive Bot (`TELEGRAM_EXEC_BOT_TOKEN`), từ giờ `HR_REMINDER_HOUR` theo `TZ`:

- Hợp đồng `active` hết hạn trong `HR_REMINDER_CONTRACT_DAYS` ngày tới, bỏ qua nhân viên đã có hợp đồng nối tiếp (active/draft). Gửi cho người có `contract.create`, và mỗi dòng chỉ hiện nếu người nhận có `hr.contract.read` với nhân viên đó (phạm vi phòng ban được tôn trọng).
- Số yêu cầu nghỉ (email và chat) chờ xác minh quá `HR_REMINDER_STALE_HOURS` giờ, gửi cho người có `leave.verify.resolve`.

Mỗi người nhận tối đa một bản/ngày; lần gửi lỗi được thử lại ở chu kỳ sau (10 phút). Tắt bằng `HR_REMINDERS_ENABLED=false`. Test tích hợp với PostgreSQL chạy khi đặt `OFFICEPILOT_TEST_DATABASE_URL` tới một database thử nghiệm đã migrate.

## Chuyển yêu cầu cho HR và lịch sử hội thoại

Khi agent không tự giải quyết được (ngoài phạm vi như tính lương, thiếu dữ liệu, cần người quyết định, khiếu nại) hoặc người gửi muốn gặp HR, agent hỏi người gửi có muốn chuyển không. Khi họ đồng ý, tool `request_hr_handoff` (quyền `hr.handoff.request`, mặc định cấp cho mọi vai trò) soạn yêu cầu và trả về lệnh `/confirm MÃ` (Discord: `!confirm MÃ`), hiệu lực 15 phút, dùng một lần. Yêu cầu kèm tóm tắt của agent và **nội dung trò chuyện do worker ghi lại** (chỉ phần chữ của người gửi và trợ lý, không gồm kết quả tool), cả hai được mã hóa và ràng buộc bằng hash. Mỗi người tối đa 3 yêu cầu đang mở.

HR có quyền `hr.handoff.manage` (mặc định: Superadmin, HR; tôn trọng phạm vi phòng ban) xử lý trong tab **Yêu cầu chuyển HR**: xem tóm tắt và hội thoại, nhận xử lý, trả lời và đóng. Queue worker gửi câu trả lời về đúng tài khoản chat của người hỏi (thử Employee Bot rồi Executive Bot, tối đa 3 lần); không gửi được thì trạng thái là `failed`/`manual` và Dashboard hiển thị "chưa gửi được", không báo đã gửi. Bản nhắc việc buổi sáng có thêm số yêu cầu chưa trả lời.

Lịch sử hội thoại của agent được lưu mã hóa trong bảng `agent_sessions` (tối đa 40 tin/20.000 ký tự, kết quả tool cũ được rút gọn; hết hạn sau `AGENT_SESSION_TTL_MINUTES`, mặc định 480 phút) nên không mất khi worker khởi động lại. Người dùng gõ `/new` (Discord: `!new`) hoặc "bắt đầu lại" để xóa ngữ cảnh. Khi worker nhận yêu cầu, bot gửi ngay tin "đang xử lý", cập nhật bước đang làm (tra tài liệu, soạn đơn…) và chữ đang viết, rồi thay bằng câu trả lời cuối kèm nút; tắt bằng `LIVE_REPLY_ENABLED=false`. Ảnh không được lưu. Nếu thiếu `FIELD_ENCRYPTION_KEY` hợp lệ, worker chỉ giữ lịch sử trong RAM như trước.

Sau khi cập nhật: chạy `alembic upgrade head` (migration `0025`) và `python scripts/seed_rbac.py` để thêm hai quyền mới.

## Gửi file và link cho trợ lý

- **File trong chat:** gửi PDF, DOCX, XLSX, CSV, TXT, MD, ảnh hoặc ZIP tài liệu **kèm chú thích yêu cầu** (ví dụ "tổng lương theo phòng ban", "tóm tắt quy trình này"). Gateway chuyển file cho Core (`POST /chat-files`); Core trích văn bản, lưu file và văn bản mã hóa trong `chat_files` (migration `0029`) trong `CHAT_FILE_TTL_HOURS` (mặc định 24 giờ), rồi tạo job kèm file. Chỉ job của chính người gửi đọc lại được file. ZIP được đọc trong bộ nhớ, tối đa 500 mục/150 MB giải nén; chỉ trích TXT, MD, CSV, DOCX, XLSX, PDF; không chạy macro, không mở ZIP lồng, giữ đường dẫn file làm nguồn. Nội dung trả về bị giới hạn 400.000 ký tự. ZIP chat chỉ thuộc người gửi, không tự đưa tài liệu vào kho tri thức dùng chung. File dài có thể tìm đoạn bằng `search_query`. Bảng tính tự gợi ý sheet có cấu trúc và dò dòng tiêu đề khi đủ chắc; nếu không chắc cần chỉ định sheet/dòng. File có định dạng kho tri thức gửi không chú thích vẫn theo luồng UC-11; ZIP cần chú thích và chỉ được đọc trong chat. Nếu người gửi không có quyền tải tài liệu, trợ lý đọc và tóm tắt file. Ảnh chỉ được gửi tới model chạy local.
- **Kho bảng dùng chung:** HR/Superadmin mở **Tài liệu & dữ liệu → Nạp nguồn dữ liệu có cấu trúc** trong Dashboard, xem trước XLSX/CSV, rồi xác nhận riêng từng sheet là bảng dữ liệu, sheet tham chiếu/định nghĩa hoặc bỏ qua. Header được gợi ý theo nội dung nhưng admin có thể sửa dòng tiêu đề; không phụ thuộc tên sheet hay cột cố định. File gốc được mã hóa, không đưa các hàng vào vector RAG; dataset ở trạng thái chờ duyệt đến khi người có quyền kích hoạt. Bot dùng catalog để chọn nguồn, sau đó bộ lọc/nhóm/tổng hợp chạy xác định trên dữ liệu đã duyệt; các sheet tham chiếu được trả kèm như bằng chứng để diễn giải mã. Mọi lượt truy vấn có kiểm tra quyền và audit. Đây là truy vấn bảng tổng quát, không phải công thức nghiệp vụ: bảng chấm công có thể thống kê mã/ngày/người, nhưng không tự suy ra công chuẩn, đối soát phép hay kết luận ngày công nếu HR chưa cấu hình/quyết định quy tắc. CSV/XLSX hiện hỗ trợ nhập cấu trúc; PDF scan cần OCR, định dạng khác cần parser phù hợp và hiện phải qua luồng tài liệu/chat được hỗ trợ hoặc chuyển đổi trước.
- **Data tool theo nguồn riêng:** Superadmin có thể tạo một tool tra cứu chỉ đọc, mô tả mục đích, gắn một XLSX/CSV riêng và xin LLM đề xuất alias cho các header. Gợi ý chỉ dựa trên tên cột và mô tả (không gửi giá trị hàng); admin phải xem/sửa mapping rồi mới bật. Runtime chỉ cung cấp tool đang bật cho người có quyền đọc bảng; Core giới hạn truy vấn vào file gắn với đúng tool đó. File này không xuất hiện trong catalog hoặc truy vấn bảng dùng chung. Tool do admin tạo hiện chỉ làm truy vấn xác định; không tạo Python/SQL/shell hay hành động ghi tùy ý.
- **Tool `read_chat_file`:** đọc tiếp file dài theo `offset`, hoặc xem ảnh. **Tool `analyze_table`:** phân tích Excel/CSV bằng các phép cố định (lọc, nhóm, đếm, tổng, trung bình, min/max, sắp xếp), tính trên toàn bộ dữ liệu; không có tool chạy code tùy ý (nguyên tắc 12).
- **Link:** `browser_read` mở link trong whitelist, trả nội dung theo phần (`next_offset`), danh sách link trên trang (`allowed` cho biết có mở tiếp được không) và đọc được file PDF/DOCX/XLSX/CSV mà link trỏ tới (tải qua phiên Chrome, không đọc cookie). Quyền `desktop.web.operate` và whitelist vẫn áp dụng như trước.
- **Ảnh:** lượt có ảnh dùng profile `vision`. Mặc định chỉ gửi tới model local; Superadmin có thể bật "Cho phép gửi ảnh tới model API" trong AI & nhà cung cấp → Đọc ảnh (ảnh và nội dung cuộc trò chuyện đi kèm sẽ tới nhà cung cấp đó).
- Quyền mới `chat.files.read` (mọi vai trò) cần chạy `python scripts/seed_rbac.py`.

## Đi muộn, vắng mặt và việc định kỳ HCNS

- Nhân viên nhắn trợ lý, ví dụ "mai em đi muộn khoảng 30 phút", "chiều nay em về sớm", "thứ Sáu em làm từ xa". Trợ lý soạn bản ghi kèm nút Xác nhận/Hủy; chỉ sau khi người gửi xác nhận, bản ghi mới hiện ở tab **Đi muộn, vắng mặt** để HR xem (tổng hợp theo tháng, đánh dấu "Đã xem"). Không trừ phép, không tự phạt.
- Tab **Việc định kỳ** (HR, Superadmin): thêm/sửa/tạm dừng việc hằng ngày, hằng tuần, hằng tháng hoặc theo âm lịch (mùng 1, rằm), có số ngày nhắc trước. Việc đến hạn được gom vào bản nhắc việc buổi sáng (`python -m apps.workers.hr_reminders`).
- Nhập danh sách từ file Excel quy trình HCNS (sheet "hành chính", "nhân sự"):

  ```bash
  .venv/bin/python scripts/import_recurring_tasks.py --input "Công việc hành chính nhân sự.xlsx" --dry-run
  .venv/bin/python scripts/import_recurring_tasks.py --input "Công việc hành chính nhân sự.xlsx"
  ```

  Việc đã có cùng tên được bỏ qua, nên chạy lại an toàn. Việc ghi "hằng tháng"/"hằng tuần" không nói ngày được đặt mặc định ngày 1/Thứ Hai và đánh dấu để HR chỉnh lại.
- Sau khi cập nhật: `alembic upgrade head` (migration `0033`, `0034`) và `python scripts/seed_rbac.py`.

## Trợ lý làm việc thay người dùng

Ngoài tra cứu, trợ lý còn làm được các việc sau trong chat. Việc nào có tác dụng phụ đều phải được chính người gửi bấm **Xác nhận** (mã dùng một lần, 15 phút) và được ghi audit.

| Nhóm | Ví dụ câu nhắn | Tool |
|---|---|---|
| Hỏi cách dùng, cách cấu hình | "Trên Telegram có lệnh gì?", "Duyệt đơn nghỉ ở đâu?", "Cấu hình Gmail watcher thế nào?" | `get_usage_help` (tra `docs/help/`; nhân viên chỉ thấy hướng dẫn nhân viên, HR thêm hướng dẫn HCNS, quản trị thêm hướng dẫn cấu hình) |
| Xem và hủy yêu cầu của mình | "Em đang có những yêu cầu nào?", "Hủy lời nhắc nộp giấy khám" | `get_my_requests`, `cancel_my_request` |
| Đếm ngày công | "Nghỉ từ 22/12 đến 2/1 mất mấy ngày công?" | `count_working_days` (theo lịch làm việc và ngày lễ HR cấu hình) |
| Sửa hồ sơ, gửi xe, xin giấy tờ | "Đổi số điện thoại thành …", "Đăng ký vé xe tháng biển 30A…", "Em cần giấy xác nhận công tác" | `request_profile_update`, `register_parking`, `request_hr_document`, `get_my_vehicles` (chuyển cho HR xử lý, trợ lý không tự sửa hồ sơ) |
| Nhắc việc | "Nhắc em 9h sáng mai nộp hồ sơ" | `schedule_reminder` (gửi qua Telegram/Discord đúng giờ) |
| Việc của HR | "Hôm nay HCNS cần làm gì?", "Đánh dấu đã nộp BHXH", "Còn gì chờ xử lý?", "Tổng hợp tháng 12" | `list_recurring_tasks`, `mark_recurring_task_done`, `list_pending_work`, `hr_monthly_summary` |
| Trả lời và thông báo | "Trả lời yêu cầu … là …", "Gửi thông báo cho phòng Kế toán: …" | `reply_hr_handoff`, `send_announcement` (quyền mới `announcement.send`) |
| Sự kiện & nghỉ lễ công ty | HR: "Thông báo nghỉ Tết từ 05/02 đến 11/02/2027"; nhân viên: "Tết nghỉ mấy ngày?" | `announce_company_event`, `list_company_events` (lưu lịch sử, ngày nghỉ không tính ngày công) |
| Thông báo theo nhóm | "Gửi link đăng ký project cho các bạn thực tập" | `send_announcement` với `employee_group` (lọc theo loại quan hệ lao động, cấp, chức vụ) |
| Soạn giấy tờ từ mẫu Word | "Em muốn làm đơn xin nghỉ việc từ 31/12", "Soạn biên bản bàn giao thiết bị cho NV012" | `list_document_templates`, `draft_document` (quyền mới `documents.generate`) |
| File trên máy HR | "Ai đi muộn từ 3 lần trở lên trong file chấm công? Ghi 'Cần nhắc nhở' vào cột Ghi chú", "Ghép hợp đồng và phụ lục của DEMO-02 thành một file", "Tách trang cuối rồi xoay ngang" | `fs_search` (không phân biệt dấu, gợi ý file gần giống), `office_read` (Excel kèm số dòng và chữ cột, PDF scan qua OCR), `edit_spreadsheet` (chọn dòng theo điều kiện do code tính, câu xác nhận nêu dòng của ai và giá trị hiện tại), `transform_pdf`; luôn tạo file mới trong `HR_AI/workspace`, file gốc giữ nguyên |
| In tài liệu | "Máy HR có máy in nào?", "In hợp đồng của A 2 bản" | `list_printers`, `print_document` (PDF/DOCX trong thư mục hợp đồng, giấy tờ, workspace; kiểm tra lại hash file trước khi in) |

- Hủy đơn nghỉ **đã duyệt** không bao giờ do trợ lý tự làm: yêu cầu được đưa vào tab **Duyệt nghỉ phép** để HR quyết định (không duyệt hàng loạt được).
- Lời nhắc và thông báo nằm trong hàng đợi `chat_outbox`, worker gửi mỗi 30 giây, thử lại tối đa 3 lần; không gửi được thì đánh dấu `manual`, không báo là đã gửi.
- Danh sách đầy đủ, quyền và mức rủi ro của từng tool: Trung tâm quản trị → **Danh mục tool**.
- **Hướng dẫn sử dụng:** nội dung trợ lý dùng để trả lời câu hỏi "làm thế nào" nằm trong `docs/help/nhan-vien.md`, `docs/help/hcns.md`, `docs/help/quan-tri.md` (mỗi mục bắt đầu bằng `## `). Sửa các file này khi đổi tính năng hoặc menu; trợ lý đọc bản mới ngay, không cần khởi động lại.
- **Soạn giấy tờ:** HR tải mẫu `.docx` trong tab **Mẫu giấy tờ** (quyền `documents.template.manage`). Trong file, trường cần điền viết `{{ ten_truong }}`; các trường hồ sơ (`full_name`, `employee_code`, `position`, `department`, `national_id`, `today`, `today_day/month/year`, `company_*`…) được điền tự động, trường khác trợ lý hỏi người yêu cầu theo nhãn HR đặt. Mẫu "cho chính mình" (đơn xin nghỉ việc, biên bản bàn giao công việc) mọi nhân viên dùng được; mẫu "HR" (quyết định, biên bản bàn giao thiết bị, thông báo dừng hợp tác TTS) chỉ người có phạm vi phòng ban/toàn công ty. Sau khi người gửi xác nhận, Core điền đúng mẫu đã kiểm tra SHA-256, lưu DOCX (và PDF nếu có LibreOffice) vào `HR_AI/documents/` và gửi file vào cuộc trò chuyện. Đây là bản nháp; HR kiểm tra, ký và đóng dấu.
- **Sự kiện & nghỉ lễ:** tab **Sự kiện & nghỉ lễ** (quyền `announcement.send`) để thêm, xem lịch sử và hủy. Ngày nghỉ của cả công ty tự được loại khỏi ngày công khi đếm phép (cộng với ngày lễ cấu hình ở Trung tâm quản trị). Bản nhắc buổi sáng của HR có thêm **sinh nhật nhân viên** trong `HR_REMINDER_BIRTHDAY_DAYS` ngày tới (mặc định 3; `-1` để tắt).
- **File và in trên máy HR:** cần Desktop Agent đang chạy (`DESKTOP_AGENT_URL`, `DESKTOP_AGENT_TOKEN`). Mặc định HR và CEO có quyền (`desktop.files.write`, `desktop.office.process`, `documents.print`). In dùng máy in Windows (pywin32 + SumatraPDF) hoặc CUPS trên macOS/Linux; bot chỉ báo đã gửi lệnh in, không khẳng định giấy đã in xong.
- Sau khi cập nhật: `alembic upgrade head` (migration `0040`) và `python scripts/seed_rbac.py`.

## Import, hợp đồng, vận hành và MCP

- Tab **Import hồ sơ** nhận CSV UTF-8 hoặc đọc vùng ô Google Sheets bằng OAuth đến 10 MB/10.000 dòng. Import chỉ tạo mã nhân viên mới, có bước kiểm tra và xác nhận đúng snapshot; không ghi đè hồ sơ. Có thể lưu mapping tên cột nguồn sang trường API theo từng người dùng; dữ liệu cột chưa map sẽ bị bỏ. Google OAuth cần quyền đọc Spreadsheet.
- Tab **Hợp đồng** đăng ký mẫu DOCX đã đặt trong `HR_AI/templates/contracts/` trên máy Desktop Agent. Tạo hợp đồng cần chuẩn bị/xem tóm tắt rồi xác nhận; hệ thống lưu DOCX và PDF nháp. Cần cấu hình `LIBREOFFICE_PATH`. Đánh dấu đã ký là thao tác riêng của HR. In yêu cầu Windows, `pywin32`, LibreOffice và `SUMATRA_PDF_PATH`; chỉ in DOCX/PDF thuộc thư mục hợp đồng/workspace, sau xác nhận theo hash nội dung.
- Tab **Vận hành** hiển thị heartbeat, sự cố và các lần backup. Cảnh báo sự cố lưu trạng thái theo người nhận và thử lại có backoff tối đa 5 lần; lỗi cuối cùng hiện rõ trong trạng thái delivery/audit. Chạy worker backup riêng bằng `python -m apps.workers.backup_worker`: mặc định sao lưu hằng ngày lúc 02:00 (`BACKUP_CRON`, hoặc chọn trong Dashboard), giữ bản mã hóa trong `BACKUP_DIR` theo số bản lưu giữ, và cứ `BACKUP_DRILL_DAYS` ngày (mặc định 7) tự khôi phục bản mới nhất vào một DB tạm để kiểm tra rồi xóa DB đó; kết quả hiện ở tab Vận hành, thất bại thì tạo sự cố và báo Superadmin/CEO. Backup cần `BACKUP_ENCRYPTION_KEY` (khóa AES-256; cất một bản ngoài máy, mất khóa là không khôi phục được); Google Drive là tùy chọn với `BACKUP_DRIVE_FOLDER_ID` và OAuth Google có scope `drive.file` cho backup, `spreadsheets.readonly` cho import và `gmail.readonly` cho Gmail, cùng `pg_dump` và `pg_restore`. Khôi phục thủ công vào DB được chỉ định bằng `python scripts/restore.py <backup.opb> --database-url <URL> --data-root <thư-mục>`; script yêu cầu nhập `RESTORE`.
- Superadmin có thể chỉnh hostname HTTPS chính xác và các hành động trình duyệt được phép tại **Vận hành**. Cấu hình được chuyển qua Core tới Desktop Agent và lưu trong file cấu hình trên máy HR; whitelist mặc định rỗng, hành động mặc định chỉ `read`. Qua chat, agent lập kế hoạch nhiều bước (điền/chọn/bấm) trên cùng một trang; Core lưu kế hoạch mã hóa trong DB (migration `0026`) và chỉ chạy sau khi chính người tạo gõ `/confirm MÃ` (hoặc `!confirm`) trong 10 phút. Kế hoạch chỉ điền mà không gửi sẽ để tab mở cho người dùng tự kiểm tra; agent không điền ô mật khẩu, trang cần đăng nhập thì HR tự đăng nhập trong Chrome trước. Tin nhắn có mã xác nhận kèm nút **Xác nhận**/**Hủy** trên Telegram và Discord (vẫn gõ được `/confirm MÃ`). Tab **Xác minh nghỉ phép** cho chọn nhiều đơn qua chat để duyệt một lần (mỗi đơn vẫn kiểm tra số dư, trùng ngày) và điền sẵn mã nhân viên/ngày đọc được từ email để HR đối chiếu. Tiến trình `python -m apps.workers.hr_reminders` gửi thêm báo cáo tuần chỉ đọc (lịch nghỉ 7 ngày tới, nghỉ tuần trước, hợp đồng sắp hết hạn) theo `HR_WEEKLY_REPORT_*`. Công tắc Desktop Agent dừng mọi thao tác và được lưu để giữ trạng thái sau restart; health check vẫn hoạt động.
- Trong **Vận hành**, Superadmin cũng có thể lưu hướng dẫn cho từng hostname chính xác, kèm một ảnh PNG tham khảo đã che dữ liệu nhạy cảm. Hướng dẫn chỉ được gửi cho agent khi URL trùng domain. Ảnh được mã hóa trong DB và chỉ gửi tới profile `local_only`; profile local cần hỗ trợ vision. Hướng dẫn không thể bỏ qua whitelist hoặc bước xác nhận.
- HR ngày làm việc mặc định thứ Hai–thứ Sáu. Có thể đặt `WORKING_DAYS=MON,TUE,WED,THU,FRI,SAT` và `HR_HOLIDAYS=YYYY-MM-DD,YYYY-MM-DD` trong `.env`. API xác minh hỗ trợ buổi nghỉ AM/PM; email tự động vẫn chỉ duyệt những khoảng ngày đầy đủ, tường minh.
- Xung đột tài liệu có lựa chọn áp dụng A, áp dụng B, từ chối B hoặc áp dụng cả hai với ghi chú phạm vi bắt buộc. Ghi chú phạm vi đi cùng kết quả tìm kiếm; câu trả lời cần hỏi lại nếu không xác định được phạm vi. Trang Wiki nguồn bị đánh dấu cần rà soát. Cảnh báo gửi qua Executive Bot Telegram đến người có quyền, retry tối đa 5 lần; quyết định thực hiện trong Dashboard.
- MCP mặc định tắt. Superadmin thêm server trong tab **MCP**, khám phá rồi duyệt từng tool và cấp quyền trong ma trận RBAC. Tool có tác dụng phụ cần mã xác nhận dùng một lần; payload được mã hóa, hash theo người dùng/tool/định nghĩa, hết hạn sau 10 phút và chỉ thực thi đúng payload đã lưu. stdio chỉ chạy command trong `MCP_ALLOWED_COMMANDS`; bí mật chỉ tham chiếu qua tên biến môi trường.
- Tab Superadmin **Cấu hình AI & tool** quản lý tự động ghi nhận nghỉ phép Gmail và tài liệu tham chiếu riêng theo tool. Hỗ trợ TXT/Markdown/DOCX/PDF, tối đa 10 MB/file; nội dung trích xuất được mã hóa bằng `FIELD_ENCRYPTION_KEY`. Agent chỉ tra cứu tài liệu gắn với tool mà người gửi có quyền dùng; kết quả được gắn nhãn dữ liệu không tin cậy.

Các module trên đã có migration mới. Chạy `alembic upgrade head` sau khi sao lưu DB. Migration `0021_tool_reference_documents` tạo kho tài liệu tham chiếu theo tool. Các luồng chưa được kiểm thử end-to-end; cần cấu hình thiết bị/tài khoản bên ngoài trước khi sử dụng thật.

Desktop Agent chạy trên máy HR được cấp quyền bằng `python scripts/run_desktop_agent.py`; launcher nạp `.env` để token khớp `DESKTOP_AGENT_TOKEN` của Core và chỉ bind `127.0.0.1`. Trên macOS/Linux có thể kiểm tra sandbox file/browser; in dùng `win32print` + SumatraPDF trên Windows và CUPS (`lpstat`/`lp`) trên macOS/Linux. Qua chat, người có quyền gọi được `edit_spreadsheet` (sửa ô Excel ra file mới), `transform_pdf` (ghép/tách/xoay PDF), `list_printers` và `print_document` (in PDF/DOCX trong `HR_AI/contracts`, `HR_AI/documents`, `HR_AI/workspace`); mọi thao tác ghi/in trả mã xác nhận, chỉ chạy payload đã lưu, lệnh in kiểm tra lại hash file. Mặc định HR và CEO có quyền (`desktop.files.write`, `desktop.office.process`, `documents.print`); Superadmin đổi trong **Vai trò & quyền** nếu cần. Tab **Tài liệu máy HR** cho phép sửa tối đa 500 ô XLSX trên bản sao mới trong `HR_AI/workspace`; công thức có sẵn được giữ nguyên, không cho nhập công thức mới, thao tác cần payload xác nhận đã mã hóa và dùng một lần. OCR PDF scan/ảnh cần cài `pip install -e '.[desktop]'`, Tesseract với gói ngôn ngữ Vietnamese và English, cùng Poppler; cấu hình `TESSERACT_CMD`, `POPPLER_PATH`, `OCR_LANGUAGES`. Nhóm `desktop` chỉ cài trên Windows; để thử OCR trên macOS dùng `brew install tesseract tesseract-lang poppler` và `pip install 'Pillow>=11,<13' 'pdf2image>=1.17,<2' 'pytesseract>=0.3.13,<1'` (`tests/test_desktop_ocr.py` tự bỏ qua khi thiếu các công cụ này). Thử nghiệm với bản scan tổng hợp tiếng Việt cho tỉ lệ lỗi ký tự khoảng 1%: họ tên, mã nhân viên và ngày tháng đọc đúng, lỗi chủ yếu là mất dấu ở tiêu đề in đậm viết hoa; tăng DPI từ 150 lên 300 không cải thiện. Superadmin chỉnh OCR trong tab **Vận hành → Cài đặt OCR** (bật/tắt, ngôn ngữ, bộ model, DPI 100–400, số trang OCR tối đa mỗi PDF, chế độ bố cục trang); Desktop Agent lưu vào `DESKTOP_AGENT_CONFIG_FILE` và Core ghi audit `desktop_ocr_settings_changed`. Đường dẫn chương trình và thư mục model chỉ cấu hình qua `.env`, không đặt từ Dashboard. Để dùng model khác, tải `vie.traineddata`/`eng.traineddata` từ kho `tessdata_best` hoặc `tessdata_fast` chính thức của Tesseract vào `OCR_MODELS_DIR/<tên-bộ>/` (ví dụ `config/ocr_models/best/`), rồi chọn tên bộ trên Dashboard. Trên bản scan tổng hợp, bộ `best` giảm lỗi ở bản rõ (0,97% → 0,65%, đọc đúng dấu tiêu đề) nhưng kém hơn ở bản mờ/độ phân giải thấp (0,65% → 1,94%), chậm hơn khoảng 1,5 lần; nên thử trên văn bản thật trước khi đổi mặc định. PDF merge/rotate/trích trang chỉ đọc/ghi trong `HR_AI/workspace`; Dashboard chuẩn bị thao tác rồi xác nhận một lần trong 10 phút, Core lưu payload mã hóa và không nhận payload thay thế ở bước thực thi.
