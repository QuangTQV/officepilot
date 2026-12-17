import logging
import os
import re
from typing import Any

SENSITIVE_KEYS = re.compile(
    r"(salary|national.?id|cccd|password|token|secret|cookie|email_body|"
    r"full_name|intern_name|license_plate|phone|personal_email|bank_account|"
    r"address|emergency_contact)",
    re.I,
)


def redact(value: Any, key: str = "") -> Any:
    """Recursively redact sensitive values before they reach application logs."""
    if SENSITIVE_KEYS.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    if isinstance(value, str):
        value = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]", value)
        value = re.sub(r"(?i)(api[_-]?key\s*[=:]\s*)\S+", r"\1[REDACTED]", value)
        # Telegram puts the bot token in the URL path (https://api.telegram.org/bot<id>:<secret>/...).
        value = re.sub(r"(?i)\bbot\d+:[A-Za-z0-9_-]+", "bot[REDACTED]", value)
    return value


class RedactingFormatter(logging.Formatter):
    """Redact the final line, so URLs passed as objects and tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, dict | list | tuple | str):
            record.msg = redact(record.msg)
        if record.args:
            record.args = redact(record.args)
        return True


def configure_logging(level: str | int | None = None) -> None:
    handler = logging.StreamHandler()
    handler.addFilter(RedactingFilter())
    handler.setFormatter(RedactingFormatter(logging.BASIC_FORMAT))
    logging.basicConfig(
        level=level or os.getenv("LOG_LEVEL", "INFO"), handlers=[handler], force=True
    )
