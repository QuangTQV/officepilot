# Giả định đang dùng

- Theo yêu cầu chủ dự án ngày 16/12/2026, ZIP được nhận như file đính kèm chat cá nhân để đọc theo yêu cầu; đây là ngoại lệ có giới hạn so với UC-11 vốn từ chối file nén. Chỉ trích TXT/MD/CSV/DOCX/XLSX/PDF trong bộ nhớ, không giải nén ra ổ đĩa, không chạy macro, không đọc ZIP lồng; tối đa 500 mục, 150 MB giải nén và 400.000 ký tự. Bản gốc và text tuân theo TTL/mã hóa của chat file, không tự đưa vào kho tri thức dùng chung. Nội dung ZIP được xử lý ở mức nhạy cảm cao để chỉ dùng profile `local_only`.
- Tệp XLSX/CSV có thể dùng header row động. Header được tự nhận diện bằng cấu trúc bảng; khi không đủ chắc, agent cần chọn sheet/dòng tiêu đề hoặc hỏi lại, không gắn cứng vào tên sheet/cột của một workbook cụ thể.
- Nguồn bảng dùng chung được lưu tách khỏi RAG văn bản: XLSX/CSV gốc mã hóa, metadata sheet/header do admin xác nhận, trạng thái pending đến khi người có quyền duyệt. Bảng chỉ được truy vấn xác định (lọc/nhóm/tổng hợp); sheet tham chiếu được giữ riêng và trả kèm giới hạn kích thước. Việc đọc được ký hiệu không đồng nghĩa có quy tắc công/đối soát đã được HR phê duyệt. Admin phải kiểm tra vai trò sheet và header trước khi kích hoạt; không suy luận công thức nghiệp vụ từ workbook.
- Data tool tùy chỉnh hiện là tool tra cứu read-only có schema truy vấn giới hạn, gắn tối đa một nguồn bảng đang hoạt động. LLM chỉ đề xuất alias từ mô tả và tên header, không nhận giá trị hàng; Superadmin phải xác nhận mapping trước khi bật tool. Dataset gắn tool bị loại khỏi catalog/truy vấn chung, Core chỉ tìm dữ liệu qua tool sở hữu. Đây không phải môi trường tạo mã hoặc tool tùy ý; side effect cần được triển khai bằng handler được duyệt riêng.
- Định dạng bảng có cấu trúc ở Dashboard hiện là XLSX/CSV. Tài liệu văn bản vẫn theo parser hiện có (TXT/MD/DOCX/PDF và ZIP trong luồng chat riêng); PDF scan cần OCR qua Desktop Agent, còn định dạng chưa hỗ trợ phải được chuyển đổi hoặc bổ sung parser có kiểm thử. “Mọi loại tài liệu” là mục tiêu mở rộng qua adapter, không cam kết parser phổ quát hay chính xác với định dạng chưa nhận diện.
- M0–M10 đều có một phần code, nhưng chưa milestone nào được xác nhận hoàn tất theo DoD. Đợt hiện tại bổ sung apply-both có scope, retry cảnh báo xung đột, chỉnh XLSX có xác nhận, upload/kiểm định mẫu DOCX và preview hợp đồng. Chưa có xác minh từ DB trống, môi trường Windows hoặc E2E; migration mới nhất là `0020_local_bge_m3_embeddings` và chưa được áp dụng ở môi trường đích.
- Môi trường mục tiêu theo đặc tả là Python 3.12 và PostgreSQL 16 + pgvector. Chat và extraction hiện dùng Qwen cục bộ qua `LOCAL_LLM_BASE_URL`; embedding chạy cục bộ bằng BGE-M3. OpenRouter đã được live-test nhưng không phải provider đang chọn trong profile hiện tại.
- `FIELD_ENCRYPTION_KEY` dùng định dạng Fernet chuẩn do `cryptography` hỗ trợ. Tạo key bằng `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` và lưu ngoài repo.
- API `/health` chỉ kiểm tra tiến trình; `/ready` kiểm tra kết nối PostgreSQL.
- Audit metadata được che theo tên trường nhạy cảm; không ghi nội dung prompt/response của LLM. Bảng audit có trigger PostgreSQL từ chối UPDATE/DELETE và lưu hash liên kết.
- Khi yêu cầu LLM có `sensitivity=high` và cấu hình local-only đang bật, gateway chỉ chọn profile `local_only`; không có profile phù hợp thì từ chối.
- `SENSITIVE_DATA_LOCAL_ONLY=true` vẫn bật; profile hiện hành cho chat, extraction và embedding đều là local-only.
- Embedding dùng BAAI BGE-M3 cục bộ qua Sentence Transformers, CPU, 1024 chiều; cài optional dependency `local-embeddings`. Migration 0020 xóa vector Azure cũ vì vector hai model không tương thích; sau migration chạy `python scripts/rebuild_embeddings.py` để tạo lại vector cho tài liệu/Wiki hiện có.

- Workflow registry trong Dashboard là cấu hình hướng dẫn định tuyến cho Agent, không phải bộ thực thi workflow tổng quát. Superadmin có thể mô tả bằng text; text không cấp thêm quyền hoặc connector. Chỉ cho chọn tool tra cứu nội bộ đã đăng ký; mỗi lần chạy tool vẫn qua authorization hiện hành. Các định nghĩa lưu version/audit trong `SystemSetting`; các bản cũ giữ tối đa 20 version/workflow. Quy tắc nghiệp vụ là nội dung được Superadmin nhập để hướng dẫn, không được dùng làm công thức tính tự do; nếu không có tool trả kết quả nghiệp vụ đã tính thì Agent phải hỏi HR. Chấm công vẫn ngoài phạm vi; chưa có connector chấm công để cấu hình trong registry.

- UC-03: mã liên kết Telegram/Discord có 8 ký tự, hiệu lực 10 phút, chỉ dùng một lần; DB chỉ lưu HMAC-SHA256 dùng `APP_SECRET_KEY`. Mỗi nhân viên có thể có mã còn hạn riêng theo từng nền tảng; tạo mã mới làm vô hiệu mã cũ cùng nền tảng. Chỉ Superadmin (`rbac.manage`) được tạo/gỡ liên kết. Internal endpoint yêu cầu `INTERNAL_TOKEN`; Gateway chỉ gọi endpoint cho private chat/DM.
- UC-01/02: Core kiểm tra bot permission qua `authorize`; Employee Bot yêu cầu tài khoản gắn hồ sơ employee. Rate-limit 20 tin/phút được giữ trong RAM của process Gateway theo nền tảng và numeric ID. UC-34–37 có queue/worker và Gateway trả kết quả; Agent Runtime hiện có read-only HR tools một phần. Worker cần local LLM khi `SENSITIVE_DATA_LOCAL_ONLY=true`; worker/migration chưa được kiểm thử hay chạy.
- Discord được tích hợp như cùng một cặp kênh Employee/Executive, với token riêng cho mỗi bot. Chỉ DM cá nhân được xử lý; mã `!link` riêng biệt với Telegram, identity lưu Discord snowflake riêng. Discord Gateway chỉ bật nhận DM, tắt message cache và không yêu cầu message-content privileged intent vì nội dung chỉ đọc từ DM. Rate-limit trong RAM dùng khóa nền tảng + numeric ID.

- M1 hiện có đăng nhập, khóa sau 5 lần sai trong 15 phút, phiên 30 phút không hoạt động, hồ sơ nhân viên/phòng ban, lịch sử hồ sơ, tab đọc hợp đồng/phép/lương/trạng thái Telegram/Discord, vai trò/quyền, override và scope phòng ban. Tài khoản Superadmin đầu tiên được tạo tương tác bằng script CLI; không có mật khẩu mặc định. Các thay đổi và giá trị khởi tạo hồ sơ được ghi vào `employee_history`; CCCD được che trong lịch sử. Tab đọc hợp đồng/phép/lương cần dữ liệu được nạp riêng. Chưa chạy kiểm tra/build.

- M3 đang có ingest plain-text/file nội bộ, reviewer chuyển status pending sang active và tìm kiếm lexical/vector cho tài liệu chính sách. File TXT/MD/DOCX/PDF có thể được nạp qua Telegram/Discord DM bằng internal upload API; ingest chặn một số pattern PII cơ bản, cần detector đầy đủ và kiểm duyệt trước production.

- Web search dùng SearXNG tự host khi `SEARCH_PROVIDER=searxng` hoặc Exa API khi `SEARCH_PROVIDER=exa` (`EXA_API_KEY`); mặc định tắt. Chrome CDP dùng whitelist domain rỗng mặc định; đọc tự động. Mọi thao tác thay đổi trang (fill/select/click/press/submit) là một kế hoạch tối đa 20 bước trên cùng một trang và cần xác nhận bằng `/confirm` hoặc `!confirm` trong 10 phút. Core lưu kế hoạch mã hóa trong bảng `browser_action_confirmations` (mã dùng một lần, HMAC gắn người tạo, hash payload), nên không mất khi Core hoặc Desktop Agent khởi động lại; sau xác nhận chỉ gửi đúng payload đã lưu. Audit ghi host, danh sách hành động, số bước và hash; không ghi giá trị đã nhập. Kế hoạch không có bước gửi (chỉ fill/select) được điền rồi để tab mở trong Chrome để người dùng tự kiểm tra và gửi. Desktop Agent không bao giờ điền ô mật khẩu: người dùng tự đăng nhập trong Chrome, agent dùng phiên đó mà không đọc cookie. Phạm vi quyền `whitelist` của `desktop.web.operate` được RBAC chấp nhận; giới hạn domain do Desktop Agent kiểm tra ở mọi trang và request.

- Desktop Agent có đọc DOCX/XLSX/PDF giới hạn kích thước/trang/ô qua Core proxy `office_read`, tìm nội dung text có scan cap, ingest và chỉnh XLSX, điền mẫu DOCX và chuyển PDF qua LibreOffice, in qua Windows/Sumatra. Registry hợp đồng hỗ trợ tải DOCX từ Dashboard, kiểm tra placeholder và SHA-256, preview nội dung đã điền, lưu draft mã hóa và xác nhận trước khi sinh/in. Đã có OCR PDF scan/ảnh (cần Tesseract Vietnamese+English và Poppler) cùng PDF merge/rotate/extract vào workspace với payload xác nhận mã hóa, hash và dùng một lần. Còn thiếu lịch sử phiên bản chung cho mọi thao tác ghi file và xác minh trên máy Windows.

- Xung đột tài liệu dùng số hiệu/tiêu đề chính xác cộng ứng viên embedding để so sánh ngữ nghĩa qua LLM Gateway. Chỉ mâu thuẫn/đổi phiên bản/khác phạm vi có trích dẫn nguyên văn được kiểm chứng mới tạo conflict; người có quyền vẫn là người quyết định hiệu lực. Chưa có apply-both theo scope hoặc thông báo Executive Bot.

- Gmail auto-approval được thêm dưới dạng opt-in, mặc định tắt và chỉ xử lý yêu cầu có mã nhân viên/ngày rõ, max-days cấu hình, nhân viên active, người gửi khớp email đã đăng ký, xác thực DMARC hoặc SPF+DKIM đạt, đủ số dư và không overlap. Email không khớp rule chuyển HR xác minh. Email lặp cùng nhân viên/ngày trong 7 ngày hoặc cùng thread bị đánh dấu duplicate. HR có thể hủy đơn khớp duy nhất hoặc thay thế kỳ nghỉ cũ bằng kỳ mới sau khi xác minh; API tính nửa ngày AM/PM, điều chỉnh số dư và audit trong transaction. Đơn approved/cancelled có thông báo Telegram Employee Bot với tối đa 3 lần thử; thiếu liên kết/token chuyển trạng thái sang cần báo thủ công. Lịch làm việc và ngày lễ cấu hình qua `WORKING_DAYS`/`HR_HOLIDAYS`; chưa hỗ trợ nhiều kỳ rời nhau trong một email.
- Superadmin có thể lưu cấu hình tự động ghi nhận nghỉ phép trong Dashboard; cấu hình DB ưu tiên biến môi trường và mặc định tắt. `max_days` giới hạn tối đa 366 ngày. Đây là ghi nhận tự động theo kiểm tra xác định, không phải quyết định của LLM. Tài liệu tham chiếu theo tool chỉ giữ phần văn bản trích xuất được, mã hóa bằng khóa trường hiện có; PDF scan không OCR và nội dung được đưa vào agent dưới dạng dữ liệu không tin cậy. Cần migration `0021_tool_reference_documents`.
- Profile chat LLM, system prompt và embedding có thể được override từ Dashboard bằng `SystemSetting`; tác vụ mới đọc cấu hình đã lưu. API key nhập qua Dashboard được mã hóa bằng `FIELD_ENCRYPTION_KEY`; key environment hiện hữu là fallback. Profile cloud yêu cầu xác nhận UI khi lưu; cần kiểm tra kết nối thủ công trước khi dùng. OAuth client/token, bot token, database URL, internal token và khóa mã hóa vẫn là cấu hình cấp máy chủ, không trả/nhập qua Dashboard.
- Gmail mailbox/query/poll, lịch ngày làm/ngày lễ, tự động ghi nhận phép, giới hạn queue, lịch/retention backup và thư mục sandbox có cấu hình Dashboard. Browser exact-host whitelist và action allowlist được Dashboard proxy qua Core, lưu trên máy Desktop Agent; mặc định không có host và chỉ cho phép đọc. Superadmin có công tắc Desktop Agent bền vững trong file cấu hình; health check vẫn hoạt động khi agent bị tắt.
- Theo yêu cầu mới cho UC-31, Superadmin cấu hình hướng dẫn riêng theo hostname chính xác và có thể đính kèm một ảnh PNG tham khảo. Nội dung/ảnh mã hóa trong DB; ảnh chỉ đi vào yêu cầu LLM có ép buộc local-only và cần model vision local. Hướng dẫn không thay quyền, whitelist hoặc xác nhận thao tác; host vẫn cần được whitelist riêng trên Desktop Agent.

- M8: HR tải DOCX từ Dashboard; Desktop Agent kiểm tra placeholder và SHA-256. Bản preview là văn bản trích từ nội dung DOCX, không tái hiện bố cục/định dạng trang; việc tạo file dùng đúng payload đã lưu và xác minh hash mẫu. Không tự động ký số. HR đánh dấu hợp đồng active sau khi ký ngoài hệ thống. Sinh PDF phụ thuộc LibreOffice trên máy Agent; in phụ thuộc Windows, pywin32 và Sumatra PDF.
- M9: import đọc CSV/Google Sheets qua OAuth; mapping cột nguồn được lưu theo người dùng, và snapshot CSV phải khớp hash đã xem trước khi commit. Incident mới/mở lại lưu delivery theo người nhận và retry có backoff tối đa 5 lần tới Superadmin/CEO có quyền. Backup AES-GCM, upload/đối chiếu checksum Drive và restore có preflight đã có code nhưng chưa chạy thực tế. Cấu hình OAuth với quyền Sheets, khóa, pg_dump/pg_restore và lần khôi phục thử là điều kiện vận hành còn thiếu.
- M10: MCP discovery, review theo hash, runtime, xác nhận bền vững theo người gửi/payload/định nghĩa tool, FakeMcpServer và security tests đã có code. Chưa kiểm chứng server thật qua Telegram/Discord.
- M3/M4: Wiki có quản lý phiên bản thủ công, tìm kiếm lai lexical/vector có trích dẫn và cảnh báo xung đột; LLM conflict analysis có trích dẫn được kiểm chứng. Quyết định apply-both yêu cầu ghi chú phạm vi và ghi phạm vi đó trên cả hai tài liệu; nếu phạm vi câu hỏi chưa rõ, agent phải hỏi lại. Trang Wiki nguồn chuyển sang needs_review. Cảnh báo xung đột được xếp hàng gửi Telegram Executive Bot cho người đang có quyền quyết định và thử lại tối đa 5 lần; quyết định được thực hiện trong Dashboard.
- M6: XLSX editing hiện tạo bản sao mới trong workspace, cho phép tối đa 500 ô, giữ công thức hiện có và chặn công thức nhập mới. Payload được mã hóa, xác nhận gắn với user/hash và chỉ dùng một lần; chưa xác minh hành vi trên Excel thực tế ở Windows.
- Gửi đơn nghỉ qua chat: agent chỉ soạn yêu cầu cho chính người gửi; yêu cầu vào hàng xác minh HR sau khi người gửi xác nhận mã một lần (15 phút, gắn tài khoản chat, payload ký HMAC). AI không duyệt đơn; HR tạo đơn đã duyệt qua luồng xác minh hiện có và chỉ cho đúng nhân viên đã gửi. Giới hạn mặc định: bổ sung đơn tối đa 30 ngày trong quá khứ, không quá 366 ngày tới, không qua năm (tách hai đơn). Số dư không đủ vẫn cho gửi nhưng có cảnh báo, để HR quyết định. Lý do nghỉ lưu mã hóa trên mục xác minh, không chép vào đơn nghỉ. Khi người dùng tự sửa ngày và nêu rõ khoảng cuối cùng, agent có thể soạn yêu cầu cho khoảng đó vì bước xác nhận hiển thị lại khoảng ngày. Thông báo kết quả chỉ qua Telegram Employee Bot; chưa có Discord.
- Nhắc việc chủ động: mặc định bật, 08:00 giờ địa phương, hợp đồng hết hạn trong 30 ngày, yêu cầu nghỉ chờ quá 24 giờ. Người nhận hợp đồng là người có `contract.create` (người chịu trách nhiệm gia hạn), lọc từng dòng theo `hr.contract.read`; người nhận hàng chờ là người có `leave.verify.resolve`. Hợp đồng có bản nối tiếp active/draft được coi là đang gia hạn và không nhắc. Bản tin chỉ chứa tên, mã, số hợp đồng và ngày; không chứa lương hay nội dung đơn. Chỉ gửi qua Telegram Executive Bot; chưa có Discord.

## Chuyển yêu cầu cho HR (handoff)

- Tạo yêu cầu cho HR là thay đổi có tác dụng phụ nên áp dụng cùng mô hình xác nhận như đơn nghỉ qua chat: agent chỉ soạn, người gửi phải tự xác nhận bằng mã dùng một lần; payload được ràng buộc bằng HMAC.
- Hội thoại đính kèm chỉ gồm phần chữ của người gửi và trợ lý do worker ghi lại; không gồm kết quả tool để HR tự tra dữ liệu theo quyền của mình và để model không thể viết lại nội dung HR đọc.
- Quyền gửi `hr.handoff.request` dùng phạm vi `none` để cả tài khoản chưa gắn hồ sơ nhân viên cũng nhờ được HR. Quyền xử lý `hr.handoff.manage` mặc định cấp cho Superadmin và HR (phạm vi `all`); có thể cấp phạm vi phòng ban.
- Giới hạn 3 yêu cầu đang mở mỗi người để tránh spam; không có SLA trả lời tự động vì đặc tả chưa quy định (agent không được hứa thời hạn).
- Lịch sử hội thoại lưu mã hóa 8 giờ, tức một ngày làm việc (cấu hình được; trước đây 30 phút); kết quả tool cũ được rút gọn khi lưu, không lưu ảnh. Đây là giả định về thời gian lưu dữ liệu cá nhân; cần người có thẩm quyền xác nhận theo chính sách bảo vệ dữ liệu.

## Cài đặt OCR trên Dashboard

- Chỉ Superadmin chỉnh OCR (bật/tắt, ngôn ngữ, bộ model, DPI, số trang OCR tối đa, chế độ bố cục trang); mọi thay đổi ghi audit.
- Đường dẫn Tesseract/Poppler và thư mục model (`OCR_MODELS_DIR`) chỉ đặt qua `.env` trên máy HR; Dashboard chỉ chọn tên bộ model có sẵn, để không thể trỏ Desktop Agent tới chương trình hoặc thư mục tùy ý.
- Mặc định giữ model hệ thống, 150 DPI, tối đa 20 trang OCR mỗi PDF: trên bản scan tổng hợp, bộ `best` không tốt hơn đồng đều. Kết quả OCR vẫn là dữ liệu không tin cậy.

## Giảm thao tác cho người dùng (không bỏ bước xác nhận)

- Khi agent tạo mã xác nhận (đơn nghỉ qua chat, chuyển HR, thao tác web, MCP) và câu trả lời hiển thị mã đó, tin nhắn có nút "Xác nhận"/"Hủy" trên Telegram và Discord. Nút "Xác nhận" đi đúng chuỗi kiểm tra như `/confirm MÃ`; nút được gỡ ngay khi bấm để tránh chạy hai lần. Nút "Hủy" đặt bản nháp sang `cancelled` (chỉ chủ mã, chỉ khi còn chờ xác nhận); `hr_handoffs` thêm trạng thái `cancelled` (migration `0027`).
- Duyệt hàng loạt chỉ áp dụng cho đơn nghỉ gửi qua chat, vì ngày nghỉ đã được chính nhân viên xác nhận bằng mã. Mỗi đơn chạy lại toàn bộ kiểm tra của duyệt lẻ trong transaction riêng; đơn lỗi không chặn đơn khác. Đơn qua email không được duyệt hàng loạt.
- Với email, nếu bộ đọc khắt khe tìm được mã nhân viên và đúng hai ngày rõ ràng, các ô trên Dashboard được điền sẵn kèm nhắc HR đối chiếu email. Đề xuất không bao giờ được áp dụng tự động.
- Báo cáo tuần chỉ đọc gửi qua Executive Bot vào thứ Hai 8 giờ (cấu hình `HR_WEEKLY_REPORT_*`), mỗi dòng lọc theo phạm vi `hr.leave.read`/`hr.contract.read` của người nhận; mỗi người tối đa một bản mỗi tuần.

## Gửi email trả lời từ hòm thư HR (quyết định của chủ dự án, 16/12/2026)

- Đặc tả mục 12.1 và 12.5 ghi "hệ thống không gửi email". Ngày 16/12/2026 chủ dự án quyết định cho phép gửi. Phần này thay cho quy định đó; file đặc tả gốc chưa được sửa.
- Mặc định tắt (`GMAIL_SEND_ENABLED=false`). Token OAuth phải có thêm scope `gmail.send`.
- Chỉ người có cả `email.send` (mặc định cấp cho HR và Superadmin) và `leave.verify.resolve` mới gửi được, từ chi tiết email trong tab Xác minh nghỉ phép.
- Người nhận cố định là địa chỉ đã gửi email gốc, gửi trong cùng luồng thư (threadId, In-Reply-To); không nhập được người nhận khác, CC hay BCC.
- Bản nháp lấy từ mẫu có sẵn theo `reason_code`, không dùng LLM. Người gửi xem trước, rồi xác nhận một lần trong 10 phút; Core chỉ gửi đúng nội dung đã lưu (mã hóa, có hash). Bảng `outgoing_emails` (migration `0028`) lưu lịch sử. Audit ghi tên miền người nhận và độ dài nội dung, không ghi nội dung.
- Agent trong chat không có tool gửi email.
- Bật/tắt gửi nay chỉnh được trên Dashboard (Vận hành → Gmail); `GMAIL_SEND_ENABLED` chỉ dùng khi chưa lưu cấu hình nào.
- Gmail lỗi thì trạng thái là `failed`, không bao giờ báo đã gửi; khi hết thời gian chờ thì nhắc kiểm tra thư mục Đã gửi trước khi gửi lại.

## Gmail qua Chrome đã đăng nhập (quyết định của chủ dự án, 16/12/2026)

- Chủ dự án muốn agent dùng Gmail như người thật, không cần Google OAuth, và chấp nhận các rủi ro đã được nêu: nội dung email có thể chứa câu lệnh lừa agent; trang Gmail không cho kết quả SPF/DKIM; giao diện Gmail đổi có thể làm chức năng ngừng chạy; Google có thể nghi thao tác tự động.
- Mặc định vẫn là Gmail API. Superadmin chọn "Chrome đã đăng nhập trên máy HR" trong Vận hành → Gmail (`backend=browser`, có thể đặt tài khoản `browser_account`); env tương ứng `GMAIL_BACKEND`, `GMAIL_BROWSER_ACCOUNT`.
- Không có LLM điều khiển Gmail. Desktop Agent chỉ có hai thủ tục cố định: `/gmail/fetch` (đọc thư khớp query) và `/gmail/reply` (trả lời trong một luồng). Mọi request ngoài các tên miền Google bị chặn; không đọc cookie, mật khẩu hay storage (nguyên tắc 11 vẫn giữ: HR tự đăng nhập, agent chỉ dùng phiên đang mở). Đây là ngoại lệ có chủ đích với whitelist trình duyệt chung.
- Gửi vẫn cần xem trước + xác nhận như chế độ API. Trước khi bấm Gửi, Desktop Agent đọc người nhận trong ô trả lời; khác đúng một địa chỉ là người gửi email gốc thì hủy nháp, không gửi và báo lỗi.
- Thư đọc từ Chrome không có header xác thực nên **không bao giờ được tự duyệt nghỉ phép**; luôn vào hàng HR xác minh. Mở thư trong Gmail sẽ đánh dấu đã đọc. Thời điểm nhận ghi là lúc watcher đọc thấy thư.
- Chưa thử với hộp thư Gmail thật; selector giao diện Gmail có thể cần chỉnh.


## File và link gửi cho trợ lý (16/12/2026)

- File gửi trong chat được giữ mã hóa 24 giờ (`CHAT_FILE_TTL_HOURS`, 1–168) để trợ lý đọc lại trong cuộc trò chuyện; quá hạn thì bị xóa ở lần tải file kế tiếp. Thời hạn này là giả định, cần người có thẩm quyền xác nhận.
- File gửi kèm chú thích được trợ lý đọc; file gửi không chú thích vẫn vào kho tri thức như UC-11 (giữ tương thích), trừ khi người gửi không có quyền tải tài liệu.
- Theo yêu cầu chủ dự án ngày 16/12/2026, ZIP gửi trong chat được đọc như tệp đính kèm riêng của người gửi: trích xuất trong bộ nhớ, chỉ nhận định dạng văn bản/bảng hỗ trợ, giữ đường dẫn nguồn để tra cứu, giới hạn số file/kích thước và không đưa vào kho tri thức dùng chung. Lượt có ZIP luôn `local_only`, kể cả khi chính sách ảnh cho phép cloud; ZIP lồng nhau bị bỏ qua. Đây là ngoại lệ hẹp cho yêu cầu UC-11 từ chối archive, không thay đổi quy tắc ingest tài liệu thông thường.
- Dòng tiêu đề bảng được suy luận từ hình dạng dữ liệu, không theo tên sheet/cột cụ thể. Nếu có nhiều ứng viên tương đương hoặc không đủ bằng chứng, agent phải hỏi lại thay vì đoán.
- "Xử lý tùy biến" dùng tool phân tích bảng có các phép cố định thay vì chạy code tùy ý, vì AGENTS.md nguyên tắc 12 cấm tool chạy Python/SQL tùy ý.
- Link chỉ được mở trong whitelist trình duyệt; link khác trên trang được liệt kê với `allowed=false` để người dùng biết, agent không mở.
- Sửa lỗi: cột `verification_items.status` chỉ có 20 ký tự nên trạng thái `awaiting_confirmation` (21 ký tự) của đơn nghỉ gửi qua chat không lưu được trên PostgreSQL; migration `0030` nới lên 30.

## Gửi ảnh tới model API (quyết định của chủ dự án, 16/12/2026)

- Lượt có ảnh dùng profile LLM `vision` (thêm vào `config/llm.yaml`, mặc định cùng endpoint local; chỉnh provider/model trên Dashboard).
- Mặc định ảnh chỉ đi tới model `local_only`. Chủ dự án yêu cầu cho phép dùng API: Superadmin bật "Cho phép gửi ảnh tới model API" (AI & nhà cung cấp → Đọc ảnh, env `LLM_IMAGES_ALLOW_CLOUD`). Khi bật, lượt có ảnh được gửi với độ nhạy `normal`, nên **ảnh và toàn bộ nội dung cuộc trò chuyện đi kèm** có thể tới nhà cung cấp đám mây dù `SENSITIVE_DATA_LOCAL_ONLY=true`. Đây là ngoại lệ có chủ đích với nguyên tắc 7; mọi lần đổi được ghi audit `llm_vision_policy_changed`.
- Lượt không có ảnh vẫn theo chính sách dữ liệu cũ.

## Đi muộn, về sớm, vắng mặt báo qua chat (17/12/2026)

- Theo mong muốn của HR trong file quy trình HCNS: nhân viên nhắn trợ lý để ghi nhận đi muộn, về sớm, vắng mặt hoặc làm từ xa. Đây **không phải đơn nghỉ phép** và không trừ số dư phép.
- Luồng giống đơn nghỉ qua chat: trợ lý soạn, chính người gửi bấm xác nhận (mã dùng một lần, 15 phút), rồi bản ghi ở trạng thái `logged` để HR xem trong tab "Đi muộn, vắng mặt" và đánh dấu "Đã xem".
- Giới hạn mặc định (giả định, cần người có thẩm quyền xác nhận): báo lùi tối đa 31 ngày, báo trước tối đa 90 ngày, tối đa 3 bản đang chờ xác nhận mỗi người, đi muộn/về sớm tối đa 480 phút.
- Quyền xem: nhân viên chỉ thấy của mình; Phó giám đốc và Kế toán theo phòng ban được giao; HR, CEO, Superadmin xem toàn công ty. Chỉ HR và Superadmin đánh dấu "Đã xem".
- AI không quyết định phạt, trừ công hay chấm công chuẩn; đối soát chấm công vẫn nằm ngoài phạm vi theo đặc tả.

## Việc định kỳ HCNS (17/12/2026)

- Danh sách việc định kỳ lấy từ file quy trình HCNS (sheet "hành chính", "nhân sự"), nhắc trong bản nhắc việc buổi sáng cho người có quyền `tasks.recurring.manage` (mặc định HR, Superadmin).
- Tần suất hỗ trợ: hằng ngày, hằng tuần, hằng tháng (ngày N hoặc ngày cuối tháng), theo âm lịch (mùng 1, rằm…, tính theo giờ Việt Nam), và "khi cần" (không nhắc).
- Khi file chỉ ghi "hằng tháng"/"hằng tuần" mà không nói ngày, script import chọn mặc định ngày 1 hoặc Thứ Hai và ghi chú "Ngày nhắc do hệ thống chọn mặc định, hãy chỉnh lại nếu cần". HR chỉnh lại trên Dashboard.
- Không xóa việc định kỳ; tạm dừng bằng cách bỏ "Đang áp dụng". Mọi thay đổi ghi audit.

## Trợ lý làm việc thay người dùng (17/12/2026)

- Nhân viên tự hủy được: đơn nghỉ qua chat chưa được HR xử lý, bản báo đi muộn/vắng mặt HR chưa xem, lời nhắc của mình. Đơn nghỉ đã duyệt chỉ được *yêu cầu* hủy; HR quyết định trong hàng xác minh (`LEAVE_CANCELLATION_REQUIRES_HR`), không duyệt hàng loạt.
- Sửa thông tin cá nhân, đăng ký/đổi/ngừng gửi xe và xin giấy tờ (xác nhận công tác, thu nhập, bản sao hợp đồng) đi qua luồng chuyển HR có sẵn; trợ lý không ghi thẳng vào hồ sơ. Soạn giấy tờ từ mẫu Word: xem mục bên dưới.
- Giới hạn mặc định (giả định, cần người có thẩm quyền xác nhận): tối đa 5 thao tác đang chờ xác nhận mỗi người, 10 lời nhắc đang chờ mỗi người, lời nhắc trong vòng 90 ngày, thông báo tối đa 500 người nhận mỗi lần, đánh dấu việc định kỳ trong ±31 ngày.
- Quyền mới `announcement.send` (rủi ro trung bình): Superadmin, CEO, HR toàn công ty; Phó giám đốc theo phòng ban được giao. Thông báo chỉ tới người đang làm việc và đã liên kết chat, luôn cần người gửi xác nhận.
- Đếm ngày công dùng lịch làm việc và danh sách ngày lễ HR cấu hình trên Dashboard; ngày lễ chưa nhập thì được tính là ngày công.

## Soạn giấy tờ từ mẫu Word (17/12/2026)

- Chủ dự án cho phép dùng 6 mẫu Word thật của công ty. Các mẫu chứa tên người thật (giám đốc, người bàn giao) nên **không đưa vào repo**; bản đã gắn trường `{{ ... }}` chỉ nằm trong sandbox Desktop Agent trên máy HR (`HR_AI/templates/documents/`) và được đăng ký kèm SHA-256.
- Đã dùng 5 mẫu: đơn xin nghỉ việc, biên bản bàn giao công việc – tài liệu – tài sản (cho chính người gửi); quyết định chấm dứt HĐLĐ, biên bản bàn giao thiết bị, thông báo dừng hợp tác với TTS (chỉ HR/quản lý có phạm vi phòng ban trở lên). **Không dùng mẫu đơn xin nghỉ phép** vì nghỉ phép đã có luồng soạn – xác nhận – HR duyệt riêng.
- **Chưa có mẫu giấy xác nhận công tác** trong 6 mẫu; yêu cầu này vẫn được chuyển cho HR làm thủ công qua `request_hr_document`.
- Trong quyết định chấm dứt HĐLĐ, ngày ký hợp đồng trước đây ghi cứng (01/05/2022) nay là trường người soạn phải nhập. Các bảng liệt kê trong biên bản bàn giao công việc để trống cho người dùng điền trong file Word.
- Giấy tờ do trợ lý tạo luôn là **bản nháp**: trợ lý không ký, không cấp số quyết định, không gửi cho bên thứ ba. File được gửi về đúng cuộc trò chuyện của người yêu cầu; nếu không gửi được thì báo rõ là file đã lưu trên máy HR, không báo đã gửi.
- Trường hồ sơ (họ tên, mã NV, chức vụ, phòng ban, CCCD…) luôn lấy từ hồ sơ và không thể bị người yêu cầu hoặc model ghi đè. Quyền mới: `documents.generate` (nhân viên: bản thân; Phó giám đốc: phòng ban; HR, CEO, Superadmin: toàn công ty) và `documents.template.manage` (HR, Superadmin).

## Sự kiện, nghỉ lễ và thông báo theo nhóm (17/12/2026)

- Theo mong muốn trong file quy trình HCNS: HCNS gửi thông tin sự kiện/nghỉ lễ cho trợ lý, trợ lý thông báo cho nhân sự, lưu lịch sử và trả lời khi được hỏi. Tin được gửi **qua tin nhắn riêng** cho nhân viên đã liên kết, không đăng vào kênh chung của server (nguyên tắc 8); đăng lên kênh Discord chung vẫn do HCNS làm.
- Nghỉ lễ (hoặc sự kiện đánh dấu "nghỉ") của cả công ty được loại khỏi ngày công khi đếm phép. Trợ lý **không tự suy ra** lịch nghỉ lễ theo luật; chỉ dùng những gì HR đã đăng hoặc cấu hình.
- Hủy một sự kiện không thu hồi tin đã gửi; ngày nghỉ của sự kiện đó lại được tính là ngày công.
- Lọc "nhóm" khi gửi thông báo so khớp chữ trong loại quan hệ lao động, cấp nhân sự hoặc chức vụ trên hồ sơ (ví dụ "thực tập", "part-time"); HR thấy số người nhận trước khi xác nhận. Hồ sơ thiếu các trường này sẽ không được chọn.
- Nhắc sinh nhật chỉ hiện cho người có quyền việc định kỳ và quyền xem hồ sơ nhân viên đó; mặc định nhắc trước 3 ngày.

## Sao lưu và tự khởi động lại
- Sao lưu mặc định hằng ngày 02:00, giữ 14 bản mã hóa trên máy; Google Drive là tùy chọn. Bản trên máy không đủ khi máy hỏng: cần chép định kỳ ra nơi khác (Drive hoặc ổ ngoài) và cất khóa `BACKUP_ENCRYPTION_KEY` ở nơi an toàn ngoài máy.
- Mỗi 7 ngày, worker tự khôi phục bản mới nhất vào một DB tạm cùng máy chủ PostgreSQL (cần quyền CREATEDB), so khớp phiên bản schema và danh sách bảng rồi xóa DB tạm. Thất bại thì tạo sự cố và báo Superadmin/CEO.
- Trên macOS các tiến trình chạy bằng LaunchAgent của người dùng (chỉ chạy khi người dùng đó đăng nhập); máy chủ thật nên dùng dịch vụ hệ thống (Windows NSSM hoặc systemd).

## Sửa Excel, xử lý PDF và in qua chat (18/12/2026)
- Quyền mới `documents.print` (in tài liệu trên máy HR) được cấp mặc định giống `contract.print`: HR và CEO. Superadmin (quản trị kỹ thuật) không có quyền ghi file/in qua chat; đổi trong **Vai trò & quyền** nếu cần.
- Sửa Excel và xử lý PDF luôn tạo **file mới**, không ghi đè file gốc; qua chat giới hạn 50 ô mỗi lần, không nhận công thức. In tối đa 5 bản mỗi lệnh.
- Hệ thống chỉ biết lệnh in đã được gửi tới hàng đợi máy in, không xác nhận được giấy đã in xong; bot nói rõ điều này.

## Xin nghỉ qua chat: soạn email hay gửi thẳng HR (18/12/2026)
- Mặc định `email_guide`: theo quy trình hiện tại nhân viên gửi email xin nghỉ cho HCNS, nên bot chỉ soạn sẵn email và hướng dẫn, không tạo mục nào cho HR. Superadmin chuyển sang `submit` để bot đưa yêu cầu vào hàng chờ xác minh sau khi người gửi xác nhận mã.
- Email soạn sẵn chỉ dùng dữ liệu hồ sơ (họ tên, mã nhân viên) và điều người gửi nói (ngày, buổi, lý do); không tự thêm bàn giao công việc hay người thay thế. Ngày tháng trong lý do bị bỏ để email luôn có đúng hai ngày cho Gmail watcher đọc.
- Chưa cấu hình email HCNS thì email ghi người nhận là "Phòng HCNS" để nhân viên tự điền.
