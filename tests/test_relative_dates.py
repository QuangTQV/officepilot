from datetime import date, timedelta

from apps.agent_runtime.context import SenderContext, format_sender_context
from apps.agent_runtime.relative_dates import resolve_relative_dates, withhold_leave_drafting
from apps.core.app.services.leave_submissions import describe_period

TODAY = date(2026, 12, 16)  # Wednesday


def _dates(text: str) -> list[tuple[str, date, bool]]:
    return [(r.phrase, r.value, r.assumed) for r in resolve_relative_dates(text, TODAY)]


def test_weekday_with_week_is_resolved_from_monday_of_this_week():
    assert _dates("Cho em nghỉ thứ Sáu tuần sau nhé") == [
        ("thứ Sáu tuần sau", date(2026, 12, 25), False)
    ]
    assert _dates("thứ 2 tuần này") == [("thứ 2 tuần này", date(2026, 12, 14), False)]
    assert _dates("chủ nhật tuần sau nữa") == [("chủ nhật tuần sau nữa", date(2027, 1, 3), False)]
    assert _dates("thu sau tuan toi") == [("thu sau tuan toi", date(2026, 12, 25), False)]


def test_day_words_and_typing_without_accents():
    assert _dates("em xin nghỉ ngày mai") == [("ngày mai", date(2026, 12, 17), False)]
    assert _dates("nghi hom nay va ngay kia") == [
        ("hom nay", date(2026, 12, 16), False),
        ("ngay kia", date(2026, 12, 18), False),
    ]


def test_bare_weekday_is_the_next_one_and_marked_as_assumed():
    assert _dates("thứ Tư") == [("thứ Tư", date(2026, 12, 23), True)]
    assert _dates("thứ Năm") == [("thứ Năm", date(2026, 12, 17), True)]


def test_week_named_elsewhere_in_the_sentence_applies_to_bare_weekdays():
    assert _dates("Tuần tới em muốn nghỉ sáng thứ Ba và cả ngày thứ Năm") == [
        ("thứ Ba", date(2026, 12, 22), False),
        ("thứ Năm", date(2026, 12, 24), False),
    ]
    # Two different weeks named: a bare weekday is left for the model to ask about.
    assert _dates("thứ Hai tuần này hoặc thứ Ba tuần sau, hoặc thứ Tư") == [
        ("thứ Hai tuần này", date(2026, 12, 14), False),
        ("thứ Ba tuần sau", date(2026, 12, 22), False),
    ]


def test_words_that_only_look_like_dates_are_ignored():
    assert _dates("em đã thử ba lần mà không được") == []
    assert _dates("chị Mai ơi, thu nhập tháng này") == []


def test_context_lists_resolved_dates_only_when_the_message_has_them():
    context = SenderContext(today=TODAY, timezone="Asia/Ho_Chi_Minh")
    text = format_sender_context(context, message="nghỉ thứ Sáu tuần sau")
    assert "'thứ Sáu tuần sau' = Thứ Sáu 25/12/2026" in text
    assert "quy đổi" not in format_sender_context(context, message="còn bao nhiêu phép?")


def test_period_shows_the_weekday_so_the_sender_can_check_it():
    assert describe_period(date(2026, 12, 25), date(2026, 12, 25), "full", "full") == (
        "cả ngày Thứ Sáu 25/12/2026"
    )


def test_options_in_the_message_tell_the_model_to_ask_instead_of_choosing():
    context = SenderContext(today=TODAY, timezone="Asia/Ho_Chi_Minh")
    text = format_sender_context(
        context,
        message="nghỉ thứ Sáu tuần sau; nếu bận thì chuyển qua thứ Hai, cứ chọn giúp em",
    )
    assert "nhiều phương án" in text and "không soạn đơn" in text
    assert "Thứ Sáu 25/12/2026" in text
    assert "'thứ Hai' =" not in text  # the fallback weekday is not pinned to a week
    plain = format_sender_context(context, message="Tuần tới em nghỉ thứ Ba và thứ Năm")
    assert "nhiều phương án" not in plain


def test_drafting_is_withheld_only_when_the_sender_offers_options():
    tools = {"submit_leave_request", "get_leave_balance"}

    def withheld(text: str, names: set[str] = tools) -> set[str]:
        return withhold_leave_drafting(names, text, TODAY)

    assert withheld("thứ Sáu tuần sau hoặc thứ Hai") == {"submit_leave_request"}
    assert withheld("nghỉ 24/12/2026, nếu kín lịch thì 28/12/2026") == {"submit_leave_request"}
    assert withheld("nghỉ thứ Sáu tuần sau") == set()
    # "nếu chưa thì đăng ký luôn" is a condition, not a second date.
    assert withheld("kiểm tra đơn ngày 24/12; nếu chưa có thì đăng ký luôn") == set()
    assert withheld("hoặc", {"get_leave_balance"}) == set()


def test_bare_mai_is_tomorrow_but_not_a_name_or_mai_mot():
    def phrases(text: str) -> list[tuple[str, date]]:
        return [(r.phrase, r.value) for r in resolve_relative_dates(text, TODAY)]

    tomorrow = TODAY + timedelta(days=1)
    assert phrases("Mai em đi muộn 30p") == [("Mai", tomorrow)]
    assert phrases("Sáng mai em đến muộn") == [("Sáng mai", tomorrow)]  # counted once
    assert phrases("Hỏi chị Mai giúp em") == []
    assert phrases("mai mốt em nghỉ") == []
