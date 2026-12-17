from apps.core.app.services.markdown_text import flatten_tables, plain_latex, retrieval_text

TABLE = "\n".join(
    [
        "#### Điều 10: Chính sách phụ cấp",
        "",
        "| Đối tượng | Ăn trưa | Gửi xe | Ghi chú |",
        "| :--- | :--- | :--- | :--- |",
        "| **Full-time** | $1.000.000\\text{đ/tháng}$ | $100\\%$ vé gửi xe tháng "
        "| Thử việc hưởng $85\\%$ phụ cấp ăn trưa. |",
        "| **Part-time** | 500.000đ/tháng | 50.000đ/tháng | |",
        "",
        "Sau bảng.",
    ]
)


def test_table_rows_name_every_cell_with_its_column():
    text = retrieval_text(TABLE)
    assert "| :---" not in text
    full = next(line for line in text.splitlines() if "Full-time" in line)
    assert "Ăn trưa: 1.000.000đ/tháng" in full
    assert "Gửi xe: 100% vé gửi xe tháng" in full
    assert "Ghi chú: Thử việc hưởng 85% phụ cấp ăn trưa." in full
    part = next(line for line in text.splitlines() if "Part-time" in line)
    assert "Ghi chú" not in part  # empty cells are dropped, not invented
    assert text.startswith("#### Điều 10") and text.endswith("Sau bảng.")


def test_latex_symbols_become_plain_text():
    assert plain_latex(r"Phạt $50.000\text{ đồng/lần}$") == "Phạt 50.000 đồng/lần"
    assert plain_latex(r"$30.000\text{đ} \times 2$") == "30.000đ × 2"
    assert plain_latex(r"Đi muộn $\rightarrow$ nghỉ") == "Đi muộn → nghỉ"


def test_text_without_tables_is_unchanged():
    text = "Dòng có | dấu gạch nhưng không phải bảng\n- mục"
    assert flatten_tables(text) == text
