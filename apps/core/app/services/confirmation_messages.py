"""Messages for confirmation codes that can no longer be used."""


def processed_message(status: str) -> str:
    """Say what happened to a code that can no longer be confirmed."""
    if status == "cancelled":
        return "Yêu cầu này đã bị hủy nên không được gửi HR. Hãy gửi lại yêu cầu nếu bạn vẫn cần."
    if status == "expired":
        return "Mã xác nhận đã hết hạn. Hãy gửi lại yêu cầu để nhận mã mới."
    return "Yêu cầu này đã được xác nhận và gửi HR trước đó; không cần xác nhận lại."
