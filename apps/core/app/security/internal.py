import hmac

from apps.core.app.config import get_settings


def internal_token_matches(token: str | None) -> bool:
    expected_token = get_settings().internal_token.get_secret_value()
    return bool(expected_token and token and hmac.compare_digest(expected_token, token))
