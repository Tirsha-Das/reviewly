"""Check that a webhook really came from GitHub.

GitHub signs every webhook body with the shared secret you set on the app:
    X-Hub-Signature-256: sha256=<hex of HMAC-SHA256(secret, body)>
We compute the same value and compare. Anyone without the secret can't forge it.
"""

import hashlib
import hmac


def is_valid_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    # compare_digest takes the same time whether the first or last character differs,
    # so an attacker can't guess the signature one character at a time.
    return hmac.compare_digest(expected, signature_header)
