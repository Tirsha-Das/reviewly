"""Small wrapper around the GitHub REST API calls Reviewly needs."""

from urllib.parse import quote

import httpx

GITHUB_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "reviewly",
}
PAGE_SIZE = 100  # GitHub's maximum per_page


def make_http_client(base_url: str, transport: httpx.AsyncBaseTransport | None = None):
    """An httpx client for the GitHub API; tests pass a MockTransport."""
    return httpx.AsyncClient(
        base_url=base_url, headers=GITHUB_HEADERS, timeout=30.0, transport=transport
    )


class GitHubClient:
    """The GitHub REST calls Reviewly makes, authenticated with an installation token."""

    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        """Wrap a shared http client; every call sends the token as a Bearer header."""
        self._http = http
        self._auth = {"Authorization": f"Bearer {token}"}

    async def get_pull_request(self, repo: str, pr_number: int) -> dict:
        """The PR object; Reviewly reads head.sha from it."""
        response = await self._http.get(f"/repos/{repo}/pulls/{pr_number}", headers=self._auth)
        response.raise_for_status()
        return response.json()

    async def get_file(self, repo: str, path: str, ref: str) -> str:
        """A file's text at one commit. The raw media type skips base64 and works up to 100 MB."""
        response = await self._http.get(
            f"/repos/{repo}/contents/{quote(path)}",
            params={"ref": ref},
            headers={**self._auth, "Accept": "application/vnd.github.raw+json"},
        )
        response.raise_for_status()
        return response.text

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
        """Post a conversation comment on the PR."""
        # A PR is an "issue" under the hood, so PR conversation comments use the issues API.
        response = await self._http.post(
            f"/repos/{repo}/issues/{pr_number}/comments",
            json={"body": body},
            headers=self._auth,
        )
        response.raise_for_status()

    async def create_review(
        self, repo: str, pr_number: int, commit_sha: str, body: str, comments: list[dict]
    ) -> None:
        """One review: a summary body plus inline comments, pinned to the commit we reviewed."""
        response = await self._http.post(
            f"/repos/{repo}/pulls/{pr_number}/reviews",
            json={"commit_id": commit_sha, "body": body, "event": "COMMENT", "comments": comments},
            headers=self._auth,
        )
        response.raise_for_status()

    async def create_pull_request(
        self, repo: str, head: str, base: str, title: str, body: str
    ) -> str:
        """Open a PR merging branch head into branch base; return its web URL."""
        response = await self._http.post(
            f"/repos/{repo}/pulls",
            json={"head": head, "base": base, "title": title, "body": body},
            headers=self._auth,
        )
        response.raise_for_status()
        return response.json()["html_url"]

    async def create_check_run(
        self, repo: str, head_sha: str, conclusion: str, title: str, summary: str
    ) -> None:
        """A finished check run named "Reviewly" on the commit, shown in the PR's Checks tab.

        conclusion is one of GitHub's values, e.g. success, neutral or skipped.
        """
        response = await self._http.post(
            f"/repos/{repo}/check-runs",
            json={
                "name": "Reviewly",
                "head_sha": head_sha,
                "status": "completed",
                "conclusion": conclusion,
                # GitHub rejects a summary over 65535 characters.
                "output": {"title": title, "summary": summary[:65_000]},
            },
            headers=self._auth,
        )
        response.raise_for_status()
