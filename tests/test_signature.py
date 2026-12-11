import hashlib
import hmac

from reviewly.api.signature import is_valid_signature

SECRET = "test-secret"
BODY = b'{"action": "opened"}'


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_accepts_correct_signature() -> None:
    assert is_valid_signature(SECRET, BODY, sign(BODY))


def test_rejects_missing_signature() -> None:
    assert not is_valid_signature(SECRET, BODY, None)


def test_rejects_wrong_secret() -> None:
    assert not is_valid_signature(SECRET, BODY, sign(BODY, "other-secret"))


def test_rejects_tampered_body() -> None:
    assert not is_valid_signature(SECRET, b'{"action": "closed"}', sign(BODY))


def test_rejects_old_sha1_format() -> None:
    assert not is_valid_signature(SECRET, BODY, "sha1=abc")
