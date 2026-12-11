import jwt

from reviewly.github.auth import create_app_jwt


def test_app_jwt_is_signed_and_short_lived(rsa_keys) -> None:
    private_pem, public_pem = rsa_keys
    token = create_app_jwt("12345", private_pem, now=1_000_000)

    claims = jwt.decode(
        token, public_pem, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False}
    )
    assert claims["iss"] == "12345"
    assert claims["exp"] - claims["iat"] <= 600  # GitHub's 10-minute limit
