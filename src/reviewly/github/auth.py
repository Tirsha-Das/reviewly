"""Log in to GitHub as the Reviewly app.

It's a two-step dance:
1. Sign a short-lived JWT with the app's private key. This proves "I am app #123".
2. Trade that JWT for an *installation token*, which lets the app act on one
   specific account/repo where it's installed. Tokens last one hour.
"""

import time

import httpx
import jwt


def create_app_jwt(app_id: str, private_key: str, now: int | None = None) -> str:
    """A 9-minute RS256 JWT proving "I am app app_id". `now` is for tests."""
    now = int(time.time()) if now is None else now
    payload = {
        "iat": now - 60,  # issued 60s ago, to allow for clock drift between us and GitHub
        "exp": now + 9 * 60,  # GitHub allows at most 10 minutes
        "iss": app_id,
    }
    return jwt.encode(payload, private_key, algorithm="RS256")


async def get_installation_token(
    http: httpx.AsyncClient, app_jwt: str, installation_id: int
) -> str:
    """Trade the app JWT for a 1-hour token scoped to one installation."""
    response = await http.post(
        f"/app/installations/{installation_id}/access_tokens",
        headers={"Authorization": f"Bearer {app_jwt}"},
    )
    response.raise_for_status()
    return response.json()["token"]


async def get_repo_installation_id(http: httpx.AsyncClient, app_jwt: str, repo: str) -> int:
    """Which installation of the app covers this repo. The CLI has no webhook payload to ask."""
    response = await http.get(
        f"/repos/{repo}/installation", headers={"Authorization": f"Bearer {app_jwt}"}
    )
    response.raise_for_status()
    return response.json()["id"]
