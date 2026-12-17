from __future__ import annotations

from datetime import date

import pytest

from apps.workers.gmail_watcher import (
    _change_reason,
    _is_probable_leave,
    _parse_request,
)


@pytest.mark.parametrize(
    ("subject", "body", "headers", "expected"),
    [
        pytest.param("Xin nghỉ phép", "Em xin nghỉ từ 21/12 đến 22/12.", {}, True, id="vn-leave"),
        pytest.param(
            "Xin nghi phep", "Em xin nghi tu 21/12 den 22/12.", {}, True, id="vn-no-diacritics"
        ),
        pytest.param("Nghỉ ốm", "Em bị sốt, xin nghỉ ốm hôm nay.", {}, True, id="sick-leave"),
        pytest.param(
            "Nghi om", "Em bi sot, xin nghi om hom nay.", {}, True, id="sick-no-diacritics"
        ),
        pytest.param(
            "Nghỉ việc riêng", "Em xin nghỉ việc riêng ngày mai.", {}, True, id="personal-leave"
        ),
        pytest.param(
            "Nghi viec rieng",
            "Em xin nghi viec rieng ngay mai.",
            {},
            True,
            id="personal-no-diacritics",
        ),
        pytest.param(
            "Xin nghỉ", "Em xin nghỉ từ ngày 21 đến hết ngày 22.", {}, True, id="date-range"
        ),
        pytest.param(
            "Nghỉ ngày mai", "Ngày mai em xin nghỉ phép.", {}, True, id="relative-date-review"
        ),
        pytest.param("Phép năm", "Cho em đăng ký nghỉ phép năm.", {}, True, id="annual-leave"),
        pytest.param("Nửa buổi", "Em xin phép nghỉ chiều thứ Năm.", {}, True, id="afternoon-leave"),
        pytest.param("Nửa buổi", "Em xin nghỉ sáng thứ Sáu.", {}, True, id="morning-leave"),
        pytest.param(
            "Off Friday", "This is my request to take Friday off.", {}, True, id="english-off"
        ),
        pytest.param(
            "Day off", "Could I take a day off next Monday?", {}, True, id="english-day-off"
        ),
        pytest.param(
            "Annual leave", "I would like to request annual leave.", {}, True, id="english-leave"
        ),
        pytest.param(
            "Leave request", "Please record my leave for next week.", {}, True, id="english-request"
        ),
        pytest.param(
            "Đổi ngày nghỉ", "Em muốn đổi ngày nghỉ đã đăng ký.", {}, True, id="change-leave"
        ),
        pytest.param(
            "Doi ngay nghi",
            "Em muon doi ngay nghi da dang ky.",
            {},
            True,
            id="change-no-diacritics",
        ),
        pytest.param("Hủy đơn nghỉ", "Nhờ HR hủy đơn nghỉ giúp em.", {}, True, id="cancel-leave"),
        pytest.param(
            "Huy don nghi", "Nho HR huy don nghi giup em.", {}, True, id="cancel-no-diacritics"
        ),
        pytest.param(
            "Dời lịch nghỉ", "Em cần dời lịch nghỉ sang tuần sau.", {}, True, id="reschedule-leave"
        ),
        pytest.param(
            "Lịch họp", "Mời mọi người họp phòng ban vào thứ Hai.", {}, False, id="ordinary-meeting"
        ),
        pytest.param(
            "Cập nhật hồ sơ", "HR cập nhật chức danh của nhân viên.", {}, False, id="profile-update"
        ),
        pytest.param(
            "Câu hỏi bảo hiểm",
            "Cho em hỏi về quyền lợi bảo hiểm.",
            {},
            False,
            id="benefits-question",
        ),
        pytest.param(
            "Offline service",
            "The office service is temporarily offline.",
            {},
            False,
            id="off-is-not-offline",
        ),
        pytest.param(
            "Offer update",
            "Please review the new offer document.",
            {},
            False,
            id="off-is-not-offer",
        ),
        pytest.param(
            "Lịch ăn trưa", "Mọi người chọn món ăn trưa trước 11 giờ.", {}, False, id="lunch-poll"
        ),
        pytest.param(
            "Xin nghỉ phép",
            "Em xin nghỉ phép ngày mai.",
            {"auto-submitted": "auto-generated"},
            False,
            id="automated-mail",
        ),
        pytest.param(
            "Leave request",
            "Please record my leave.",
            {"list-unsubscribe": "<mailto:unsubscribe@example.test>"},
            False,
            id="mailing-list",
        ),
        pytest.param(
            "Nghỉ phép",
            "Em xin nghỉ phép ngày mai.",
            {"precedence": "bulk"},
            False,
            id="bulk-mail",
        ),
        pytest.param(
            "Notification: leave request received",
            "Your leave request was received.",
            {"auto-submitted": "auto-replied"},
            False,
            id="automated-leave-notification",
        ),
        pytest.param(
            "Day off announcement",
            "Company day off information for all staff.",
            {"precedence": "bulk"},
            False,
            id="bulk-announcement",
        ),
    ],
)
def test_realistic_gmail_messages_are_classified_safely(
    subject: str, body: str, headers: dict[str, str], expected: bool
) -> None:
    assert _is_probable_leave(subject, body, headers) is expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param(
            "Mã nhân viên: NV-104\nEm xin nghỉ phép từ 21/12/2026 đến 22/12/2026.",
            ("NV-104", date(2026, 12, 21), date(2026, 12, 22)),
            id="explicit-vietnamese-dates",
        ),
        pytest.param(
            "employee_code: NV-208\nPlease record leave from 2026-12-24 to 2026-12-25.",
            ("NV-208", date(2026, 12, 24), date(2026, 12, 25)),
            id="explicit-english-dates",
        ),
        pytest.param(
            "Mã nhân viên: NV-104\nEm xin nghỉ từ ngày mai đến thứ Sáu tuần sau.",
            None,
            id="relative-dates-need-review",
        ),
        pytest.param(
            "Mã nhân viên: NV-104\nEm xin nghỉ 21/12/2026 đến 22/12/2026, à đổi thành 23/12/2026.",
            None,
            id="conflicting-dates-need-review",
        ),
        pytest.param(
            "Mã nhân viên: NV-104\nEm xin nghỉ từ 22/12/2026 đến 21/12/2026.",
            None,
            id="reversed-range-needs-review",
        ),
        pytest.param(
            "Em xin nghỉ từ 21/12/2026 đến 22/12/2026.",
            None,
            id="missing-employee-needs-review",
        ),
    ],
)
def test_leave_request_details_only_parse_when_employee_and_dates_are_clear(
    body: str, expected: tuple[str, date, date] | None
) -> None:
    assert _parse_request(body) == expected


@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        pytest.param(
            "Hủy đơn nghỉ", "Hủy đơn phép năm.", "LEAVE_CANCELLATION_REQUIRES_HR", id="cancel"
        ),
        pytest.param(
            "Huy don nghi",
            "Huy don phep nam.",
            "LEAVE_CANCELLATION_REQUIRES_HR",
            id="cancel-no-diacritics",
        ),
        pytest.param(
            "Đổi ngày nghỉ", "Xin điều chỉnh kỳ nghỉ.", "LEAVE_CHANGE_REQUIRES_HR", id="change"
        ),
    ],
)
def test_realistic_change_and_cancel_requests_always_route_to_hr(
    subject: str, body: str, expected: str
) -> None:
    assert _change_reason(subject, body) == expected
