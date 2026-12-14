import subprocess

from reviewly.github import git


def sh(*args: str, cwd=None) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_remote(tmp_path):
    """A bare repo with one commit on branch `feature`, standing in for GitHub."""
    remote, seed = tmp_path / "remote.git", tmp_path / "seed"
    sh("git", "init", "-q", "--bare", str(remote))
    sh("git", "init", "-q", "-b", "feature", str(seed))
    (seed / "app.py").write_text("x = 1\n")
    sh("git", "add", ".", cwd=seed)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", cwd=seed)
    sh("git", "push", "-q", str(remote), "feature", cwd=seed)
    return remote, sh("git", "rev-parse", "HEAD", cwd=seed).strip()


def test_clone_then_push_a_fix_branch(tmp_path) -> None:
    remote, sha = make_remote(tmp_path)
    checkout = tmp_path / "checkout"
    assert git.clone(f"file://{remote}", "feature", checkout) == sha

    (checkout / "app.py").write_text("x = 2\n")
    git.commit_and_push(checkout, "reviewly/fix-7-abc", "fix: x")
    log = sh("git", "log", "--format=%an|%s", "reviewly/fix-7-abc", cwd=remote)
    assert log.splitlines()[0] == "reviewly[bot]|fix: x"


def test_token_goes_in_env_after_existing_config(monkeypatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.askPass")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "")
    env = git._env("secret-token")
    assert env["GIT_CONFIG_COUNT"] == "2"
    assert env["GIT_CONFIG_KEY_0"] == "core.askPass"  # existing entry kept
    assert env["GIT_CONFIG_KEY_1"] == "http.extraHeader"
    assert env["GIT_CONFIG_VALUE_1"].startswith("Authorization: Basic ")
    assert "secret-token" not in env["GIT_CONFIG_VALUE_1"]  # base64-encoded
    assert git._env(None)["GIT_CONFIG_COUNT"] == "1"
