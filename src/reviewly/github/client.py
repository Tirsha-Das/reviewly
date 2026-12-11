"""Small wrapper around the GitHub REST API calls Reviewly needs."""

import httpx

GITHUB_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "reviewly",
}
PAGE_SIZE = 100  # GitHub's maximum per_page


def make_http_client(base_url: str, transport: httpx.AsyncBaseTransport | None = None):
    return httpx.AsyncClient(
        base_url=base_url, headers=GITHUB_HEADERS, timeout=30.0, transport=transport
    )


class GitHubClient:
    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        self._http = http
        self._auth = {"Authorization": f"Bearer {token}"}

    async def list_pr_files(self, repo: str, pr_number: int) -> list[dict]:
        """Return every changed file in the PR (GitHub pages them 100 at a time)."""
        files: list[dict] = []
        page = 1
        while True:
            response = await self._http.get(
                f"/repos/{repo}/pulls/{pr_number}/files",
                params={"per_page": PAGE_SIZE, "page": page},
                headers=self._auth,
            )
            response.raise_for_status()
            batch = response.json()
            files.extend(batch)
            if len(batch) < PAGE_SIZE:
                return files
            page += 1

    async def post_comment(self, repo: str, pr_number: int, body: str) -> None:
        # A PR is an "issue" under the hood, so PR conversation comments use the issues API.
        response = await self._http.post(
            f"/repos/{repo}/issues/{pr_number}/comments",
            json={"body": body},
            headers=self._auth,
        )
        response.raise_for_status()
