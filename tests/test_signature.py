from reviewly.api.signature import is_valid_signature, sign

SECRET = "test-secret"
BODY = b'{"action": "opened"}'


def test_accepts_correct_signature() -> None:
    assert is_valid_signature(SECRET, BODY, sign(SECRET, BODY))


def test_rejects_missing_signature() -> None:
    assert not is_valid_signature(SECRET, BODY, None)


def test_rejects_wrong_secret() -> None:
    assert not is_valid_signature(SECRET, BODY, sign("other-secret", BODY))


def test_rejects_tampered_body() -> None:
    assert not is_valid_signature(SECRET, b'{"action": "closed"}', sign(SECRET, BODY))


def test_rejects_old_sha1_format() -> None:
    assert not is_valid_signature(SECRET, BODY, "sha1=abc")
