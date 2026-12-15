import logging

import pytest
from cryptography.fernet import Fernet

from apps.core.app.logging import RedactingFilter, redact
from apps.core.app.security.crypto import EncryptionError, decrypt_field, encrypt_field


def test_field_encryption_round_trip() -> None:
    key = Fernet.generate_key()
    encrypted = encrypt_field("012345678901", key)
    assert encrypted != "012345678901"
    assert decrypt_field(encrypted, key) == "012345678901"


def test_invalid_encryption_key_is_rejected() -> None:
    with pytest.raises(EncryptionError):
        encrypt_field("private", "not-a-key")


def test_redaction_masks_sensitive_values_and_bearer_tokens() -> None:
    assert redact({"base_salary": "50000000", "name": "Lan"}) == {
        "base_salary": "[REDACTED]",
        "name": "Lan",
    }
    record = logging.LogRecord(
        "test", logging.INFO, "", 1, "Authorization: Bearer abc.def", (), None
    )
    assert RedactingFilter().filter(record)
    assert "abc.def" not in record.msg


def test_desktop_agent_root_defaults_to_hr_agent_box() -> None:
    from apps.desktop_agent import service

    assert service.DEFAULT_DESKTOP_AGENT_ROOT == "D:/HR_Agent_Box"
    assert service.DEFAULT_DESKTOP_AGENT_ROOT != "D:/"
