import base64

from cryptography.fernet import Fernet, InvalidToken


class EncryptionError(ValueError):
    pass


def _fernet(key: str | bytes) -> Fernet:
    raw = key.encode() if isinstance(key, str) else key
    try:
        # Accept the canonical Fernet key only; never derive a key from a human password.
        decoded = base64.urlsafe_b64decode(raw)
        if len(decoded) != 32:
            raise ValueError
        return Fernet(raw)
    except (ValueError, TypeError) as exc:
        raise EncryptionError("FIELD_ENCRYPTION_KEY must be a valid Fernet key") from exc


def encrypt_field(value: str, key: str | bytes) -> str:
    return _fernet(key).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_field(value: str, key: str | bytes) -> str:
    try:
        return _fernet(key).decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise EncryptionError("Unable to decrypt field with the configured key") from exc
