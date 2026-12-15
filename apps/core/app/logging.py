import logging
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
    return value


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, dict | list | tuple | str):
            record.msg = redact(record.msg)
        if record.args:
            record.args = redact(record.args)
        return True


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(RedactingFilter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
