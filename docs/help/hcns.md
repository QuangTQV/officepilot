# Hướng dẫn cho Phòng HCNS và quản lý

## Mở Dashboard
Dashboard chỉ mở được trên máy chạy hệ thống, tại địa chỉ http://127.0.0.1:5174 (bản dev dùng cổng 5173). Đăng nhập bằng tài khoản Dashboard được cấp; tài khoản vai trò Nhân viên không đăng nhập được Dashboard. Menu bên trái chia nhóm Công việc, Nhân sự, Tài liệu & hợp đồng và Hệ thống; mục hiện ra tùy quyền của tài khoản.

## Cấp liên kết chat cho nhân viên
Vào Nhân viên, tìm người cần liên kết, bấm Chi tiết, chọn thẻ Kênh chat:
- Telegram: bấm Tạo mã Telegram, gửi mã cho nhân viên để họ gõ `/link MÃ` khi nhắn riêng với bot (mã hết hạn sau 10 phút, dùng một lần).
- Discord: dán Discord User ID nhân viên gửi rồi bấm Lưu Discord ID (không cần mã), hoặc bấm Tạo mã Discord.
- Bấm Gỡ liên kết để gỡ. Chưa có hồ sơ thì bấm Thêm nhân viên trước. Các nút này cần quyền sửa hồ sơ (`hr.employee.write`); thiếu quyền thì nhờ Superadmin cấp trong Vai trò & quyền.

## Duyệt nghỉ phép
Tab Duyệt nghỉ phép gom đơn từ email (Gmail watcher) và từ chat. Mở từng mục để xem nội dung, ngày đọc được từ email được điền sẵn để đối chiếu. HR tạo đơn, từ chối kèm lý do, hủy đơn khớp hoặc thay thế đơn cũ; hệ thống kiểm tra số dư và ngày trùng trước khi lưu. Có thể chọn nhiều đơn gửi qua chat để duyệt một lần. Nhân viên nhận tin báo kết quả qua Telegram hoặc Discord. Trợ lý không bao giờ tự duyệt.

## Đi muộn, vắng mặt
Tab Đi muộn, vắng mặt liệt kê các bản báo nhân viên đã xác nhận qua chat, có tổng hợp theo tháng. HR đánh dấu đã xem; mức xử lý theo quy chế do HR chốt, hệ thống không tự phạt và không trừ phép.

## Yêu cầu chuyển HR
Tab Yêu cầu chuyển HR chứa câu hỏi trợ lý không tự giải quyết được, kèm tóm tắt và đoạn hội thoại. Nhận xử lý, trả lời và đóng; câu trả lời được gửi về đúng chat của người hỏi. Trong chat với trợ lý, HR cũng có thể nhắn "Trả lời yêu cầu … là …".

## Việc định kỳ HCNS
Tab Việc định kỳ có danh sách việc hằng ngày, tuần, tháng và theo âm lịch. Bản tin buổi sáng gửi HR các việc hôm nay, hợp đồng sắp hết hạn, đơn chờ quá hạn và sinh nhật sắp tới. Trong chat: "Hôm nay HCNS cần làm gì?", "Đánh dấu đã nộp BHXH", "Còn gì chờ xử lý?", "Tổng hợp tháng 12".

## Mẫu giấy tờ
Tab Mẫu giấy tờ để tải mẫu Word (.docx). Trong file, chỗ cần điền viết dạng `{{ ten_truong }}`; các trường hồ sơ như `full_name`, `employee_code`, `position`, `department`, `today` được tự điền và không thể bị ghi đè. Đặt nhãn câu hỏi cho các trường còn lại, chọn ai được yêu cầu (nhân viên cho chính mình hay chỉ HR), bật hoặc tắt mẫu. Muốn sửa mẫu thì tải bản mới; bản cũ tự tắt. Tab này cũng liệt kê giấy tờ đã soạn.

## Sự kiện, nghỉ lễ và thông báo
Tab Sự kiện & nghỉ lễ để thêm, xem lịch sử và hủy sự kiện. Ngày nghỉ của cả công ty tự được loại khỏi ngày công khi tính phép. Trong chat, HR nhắn "Thông báo nghỉ Tết từ 05/02 đến 11/02/2027" hoặc "Gửi thông báo cho phòng Kế toán: …", "Gửi link đăng ký cho các bạn thực tập"; trợ lý cho biết số người nhận và chỉ gửi sau khi HR xác nhận. Tin được gửi qua tin nhắn riêng, không đăng lên kênh chung.

## Hợp đồng
Tab Hợp đồng dùng mẫu hợp đồng đã đăng ký: chuẩn bị, xem tóm tắt rồi xác nhận để tạo DOCX và PDF nháp. Đánh dấu đã ký là thao tác riêng. In hợp đồng cũng cần xác nhận.

## Tài liệu, quy chế và Wiki
Tab Tài liệu & dữ liệu để tải quy chế, sổ tay, quy trình; tài liệu được dùng để trợ lý trả lời sau khi được duyệt. Khi hai tài liệu mâu thuẫn, người có quyền quyết định (mặc định CEO) chọn bản hiệu lực; AI chỉ phát hiện, không tự quyết. Tab Wiki HR hiển thị các trang tri thức.

## Sửa Excel, xử lý PDF và in qua chat
HR và CEO có thể nhắn trợ lý: "Sửa ô B5 sheet Tháng12 trong file chấm công thành 22", "Ghép 2 file PDF hợp đồng", "Xoay file scan 90 độ", "In hợp đồng của A 2 bản". Chỉ làm việc với file trong thư mục HR_AI trên máy HR (Desktop Agent phải đang chạy). Sửa Excel và xử lý PDF luôn tạo file mới, file gốc giữ nguyên. Lệnh in kiểm tra lại file trước khi in; hệ thống chỉ biết đã gửi lệnh in, không biết giấy đã ra.

## Chất lượng trợ lý
Trang Tổng quan có thẻ Chất lượng trợ lý (30 ngày): số câu hỏi, tỷ lệ tự giải quyết, mức hài lòng từ nút 👍/👎, thời gian trả lời. Xem các câu bị chấm 👎 để bổ sung tài liệu.
