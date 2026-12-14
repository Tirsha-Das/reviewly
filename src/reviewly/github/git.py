"""The few git commands the Fixer needs: clone a PR branch, then commit and push a fix branch.

The installation token goes to git through environment variables, never on the command line
or in a URL, so it doesn't show up in `ps`, in error messages or in the clone's .git/config.
"""

import base64
import os
import subprocess  # noqa: S404  # fixed argument lists, never a shell
from pathlib import Path

GIT_TIMEOUT_SECONDS = 120
BOT_NAME = "reviewly[bot]"
BOT_EMAIL = "reviewly[bot]@users.noreply.github.com"


def _env(token: str | None) -> dict[str, str]:
    """Environment for git: never prompt, and send the token as an HTTP header if there is one."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        n = int(env.get("GIT_CONFIG_COUNT", "0"))  # append after any config already set this way
        env |= {
            "GIT_CONFIG_COUNT": str(n + 1),
            f"GIT_CONFIG_KEY_{n}": "http.extraHeader",
            f"GIT_CONFIG_VALUE_{n}": f"Authorization: Basic {basic}",
        }
    return env


def _git(args: list[str], cwd: Path | None = None, token: str | None = None) -> str:
    """Run one git command and return its stdout. Raises CalledProcessError if it fails."""
    return subprocess.run(  # noqa: S603  # fixed argument list
        ["git", *args],  # noqa: S607  # git from PATH, like every developer machine
        cwd=cwd,
        env=_env(token),
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
        check=True,
    ).stdout


def clone(url: str, branch: str, dest: Path, token: str | None = None) -> str:
    """Shallow-clone one branch into dest and return the commit SHA it checked out."""
    _git(["clone", "--depth", "1", "--branch", branch, url, str(dest)], token=token)
    return _git(["rev-parse", "HEAD"], cwd=dest).strip()


def commit_and_push(repo: Path, branch: str, message: str, token: str | None = None) -> None:
    """Commit every change in repo on a new branch and push it, replacing an older fix branch."""
    _git(["checkout", "-b", branch], cwd=repo)
    _git(["add", "--all"], cwd=repo)
    _git(
        [
            "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
            "-c", "core.hooksPath=/dev/null",  # the PR's repo must not run hooks on our host
            "commit", "--message", message,
        ],
        cwd=repo,
    )  # fmt: skip
    # --force: the branch belongs to Reviewly alone; a newer fix for the same finding replaces it.
    _git(["push", "--force", "origin", branch], cwd=repo, token=token)
