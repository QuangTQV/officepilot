from apps.workers.live_reply import preview_text
from apps.workers.queue_worker import format_tables, telegram_html


def test_narrow_table_becomes_aligned_code_block():
    text = "Mức phạt:\n\n| Lần | Mức |\n|---|---:|\n| 1 | 30k |\n| **2** | 50k |\n\nHết."
    out = format_tables(text)
    assert "|---" not in out
    assert "```\nLần │ Mức\n────┼────\n1   │ 30k\n2   │ 50k\n```" in out
    assert out.startswith("Mức phạt:") and out.endswith("Hết.")


def test_wide_table_becomes_list():
    text = (
        "| Loại hình | Giờ làm | Ghi chú |\n"
        "| --- | --- | --- |\n"
        "| Full-time | 8h30-17h30 thứ Hai đến thứ Sáu | Nghỉ trưa 12h-13h |\n"
        "| Thực tập sinh | Tối thiểu 3 buổi mỗi tuần | |\n"
    )
    out = format_tables(text)
    assert "|" not in out
    assert (
        "• **Full-time**\n"
        "   ◦ Giờ làm: 8h30-17h30 thứ Hai đến thứ Sáu\n"
        "   ◦ Ghi chú: Nghỉ trưa 12h-13h\n"
        "• **Thực tập sinh**\n"
        "   ◦ Giờ làm: Tối thiểu 3 buổi mỗi tuần"
    ) in out
    assert "Ghi chú: -" not in format_tables(text.replace("| |", "| - |"))


def test_two_column_wide_table_uses_label_value():
    value = "1.000.000đ/tháng, thử việc hưởng 85%"
    text = f"| Mục | Giá trị |\n|--|--|\n| Phụ cấp ăn trưa | {value} |\n"
    assert format_tables(text).strip() == f"• **Phụ cấp ăn trưa**: {value}"


def test_code_blocks_and_plain_pipes_untouched():
    text = "```\n| a | b |\n|---|---|\n| 1 | 2 |\n```\nA | B không phải bảng"
    assert format_tables(text) == text


def test_telegram_renders_converted_table_as_pre():
    html = telegram_html(format_tables("| A | B |\n|---|---|\n| 1 | 2 |"))
    assert html.startswith("<pre>") and "A │ B" in html


def test_live_preview_formats_tables():
    out = preview_text("telegram", None, "| A | B |\n|---|---|\n| 1 | 2 |")
    assert "|---" not in out and "A │ B" in out


def test_leaked_tool_names_become_plain_labels():
    from apps.workers.queue_worker import without_tool_names

    text = "Anh/chị dùng lệnh **get_my_requests** nhé.\n```\nget_my_requests\n```"
    out = without_tool_names(text)
    assert "“xem yêu cầu của tôi”" in out.splitlines()[0]
    assert "```\nget_my_requests\n```" in out  # the drafted email/code block is never touched


def test_bot_addresses_people_as_anh_chi():
    from apps.workers.queue_worker import address_as_anh_chi

    out = address_as_anh_chi("Bạn còn 8 ngày phép. Nếu bạn cần, hỏi các bạn hoặc bạn bè.")
    assert out == "Anh/chị còn 8 ngày phép. Nếu anh/chị cần, hỏi các bạn hoặc bạn bè."
