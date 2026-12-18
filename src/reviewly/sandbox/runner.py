"""Run a repo's tests inside a locked-down Docker container.

Two steps, so the PR's code never runs with the network on:

1. **Build** an image holding only the repo's *dependencies*, from its dependency lists
   (requirements*.txt, pyproject.toml). The repo's own code is not in the build. This is the
   only step with network, because pip has to download packages.
2. **Run** the tests on a copy of the repo mounted into that image: no network, CPU, memory
   and PID limits, a wall-clock timeout, a non-root user and a read-only root filesystem.

Plain `docker` commands, no SDK: free, and the same on any machine with Docker installed.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess  # noqa: S404  # fixed argument lists, never a shell
import tempfile
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path

# shortcut: Python repos only (pytest), add a row per language when multi-language support lands.
BASE_IMAGE = "python:3.12-slim"
TEST_COMMAND = ["python", "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider"]
REQUIREMENT_FILES = ("requirements.txt", "requirements-dev.txt", "requirements-test.txt")
TEST_EXTRAS = ("test", "tests", "testing", "dev")  # pyproject extras that hold test dependencies
BUILD_TIMEOUT_SECONDS = 600
OUTPUT_LIMIT = 4000  # characters of test output kept: the tail, where pytest prints failures

# Safety limits for running untrusted code. Each flag closes one way out.
LIMITS = [
    "--network", "none",  # no internet: nothing can be downloaded or leaked
    "--cpus", "1",
    "--memory", "1g",
    "--pids-limit", "256",  # stops fork bombs
    "--read-only",  # the image can't be changed ...
    "--tmpfs", "/tmp",  # noqa: S108  # ... except a scratch /tmp that dies with the container
    "--user", "1000:1000",  # not root
    "--cap-drop", "ALL",
    "--security-opt", "no-new-privileges",
    "--env", "HOME=/tmp",
    "--env", "PYTHONDONTWRITEBYTECODE=1",
    "--env", "PYTHONPATH=/work/src:/work",  # import the repo without installing it
]  # fmt: skip

# Coverage (Phase 6): pytest-cov writes a JSON report into the mounted copy; read after the run.
COVERAGE_REPORT = ".reviewly-coverage.json"
COVERAGE_ARGS = ["--cov=/work", f"--cov-report=json:/work/{COVERAGE_REPORT}"]

FAILURE_LINE = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.MULTILINE)


class SandboxError(Exception):
    """Docker is missing, or the dependency image could not be built."""


@dataclass
class TestRun:
    """The result of one test run: pytest's exit code, failing test ids and the output's tail.

    pytest exit codes: 0 all passed, 1 some failed, 2 interrupted or collection error,
    5 no tests found. Anything else (e.g. 137) means Docker killed the run.
    """

    __test__ = False  # not a pytest test class, despite the name

    exit_code: int
    failed: list[str]
    output: str
    timed_out: bool = False
    # Only for runs with coverage: repo-relative path -> line numbers that ran / didn't run.
    executed: dict[str, set[int]] = field(default_factory=dict)
    missing: dict[str, set[int]] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """True when every test passed."""
        return self.exit_code == 0 and not self.timed_out

    @property
    def summary(self) -> str:
        """pytest's last line, e.g. '2 failed, 40 passed in 1.2s'."""
        if self.timed_out:
            return "timed out"
        lines = [line.strip("= ") for line in self.output.splitlines() if line.strip()]
        return lines[-1] if lines else f"exit code {self.exit_code}"


def requirements(repo: Path) -> list[str]:
    """The packages the repo's tests need: pytest plus its requirements files and pyproject deps.

    Lines that point at local paths or other files (`-e .`, `-r dev.txt`, `./pkg`) are skipped,
    because the build only sees this list, not the repo.
    """
    reqs = ["pytest", "pytest-cov"]
    for name in REQUIREMENT_FILES:
        path = repo / name
        if path.is_file():
            for line in path.read_text().splitlines():
                line = line.split(" #")[0].strip()
                if line and not line.startswith(("#", "-", ".", "/")):
                    reqs.append(line)
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            project = tomllib.loads(pyproject.read_text()).get("project", {})
        except tomllib.TOMLDecodeError:
            project = {}
        reqs += project.get("dependencies", [])
        extras = project.get("optional-dependencies", {})
        for extra in TEST_EXTRAS:
            reqs += extras.get(extra, [])
    return list(dict.fromkeys(reqs))  # drop duplicates, keep order


def _docker(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    """Run one docker command, capturing its output. Raises SandboxError if Docker is missing."""
    try:
        return subprocess.run(  # noqa: S603  # fixed argument list
            ["docker", *args],  # noqa: S607  # docker from PATH
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise SandboxError("Docker is not installed or not on PATH") from exc


def build_image(repo: Path) -> str:
    """Build (or reuse) the image with the repo's test dependencies and return its tag.

    The tag is a hash of the dependency list, so repos with the same dependencies share
    one image and an unchanged repo is never rebuilt.
    """
    reqs = "\n".join(requirements(repo)) + "\n"
    tag = "reviewly-sandbox:" + hashlib.sha256((BASE_IMAGE + reqs).encode()).hexdigest()[:12]
    if _docker(["image", "inspect", tag], timeout=30).returncode == 0:
        return tag
    with tempfile.TemporaryDirectory(prefix="reviewly-build-") as ctx:
        (Path(ctx) / "requirements.txt").write_text(reqs)
        (Path(ctx) / "Dockerfile").write_text(
            f"FROM {BASE_IMAGE}\n"
            "COPY requirements.txt /tmp/requirements.txt\n"
            "RUN pip install --no-cache-dir -r /tmp/requirements.txt\n"
        )
        try:
            built = _docker(["build", "-q", "-t", tag, ctx], timeout=BUILD_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            raise SandboxError("building the test image timed out") from exc
    if built.returncode != 0:
        raise SandboxError(f"building the test image failed:\n{built.stderr[-OUTPUT_LIMIT:]}")
    return tag


def docker_run_args(
    image: str, workdir: Path, name: str, pytest_args: list[str] | None = None
) -> list[str]:
    """The `docker run` arguments: safety limits, the repo copy mounted at /work, then pytest.

    pytest_args are added after pytest's own flags, e.g. coverage flags or test file paths.
    """
    return [
        "run", "--rm", "--name", name, *LIMITS,
        "--volume", f"{workdir}:/work", "--workdir", "/work",
        image, *TEST_COMMAND, *(pytest_args or []),
    ]  # fmt: skip


def _copy_repo(repo: Path, dest: Path) -> None:
    """Copy the repo's files, without .git, and let the container's user write to them.

    The container never sees the real checkout: code the PR runs can't plant git hooks or
    config that would later run on the host when Reviewly commits the fix.
    """
    # symlinks=True copies links as links. Following them would copy host files (a link
    # to ~/.ssh, say) into the sandbox, where the tests could print them.
    shutil.copytree(repo, dest, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    for folder, _, files in os.walk(dest):
        os.chmod(folder, 0o777)  # noqa: S103  # throwaway copy, only the sandbox user uses it
        for f in files:
            path = Path(folder) / f
            if not path.is_symlink():
                os.chmod(path, 0o666)  # noqa: S103


def read_coverage(report: Path) -> tuple[dict[str, set[int]], dict[str, set[int]]]:
    """(executed, missing) line numbers per repo-relative file from a coverage JSON report.

    The report was written by code the PR runs, so it is untrusted: a link is never followed
    (it could point at a host file), and a malformed report counts as no coverage at all.
    """
    executed: dict[str, set[int]] = {}
    missing: dict[str, set[int]] = {}
    if report.is_symlink() or not report.is_file():
        return executed, missing
    try:
        files = json.loads(report.read_text())["files"]
        for path, data in files.items():
            rel = path.removeprefix("/work/")
            executed[rel] = {int(n) for n in data["executed_lines"]}
            missing[rel] = {int(n) for n in data["missing_lines"]}
    except (ValueError, KeyError, TypeError, AttributeError):  # JSONDecodeError is a ValueError
        return {}, {}
    return executed, missing


def run_tests(
    repo: Path, timeout: int, coverage: bool = False, paths: list[str] | None = None
) -> TestRun:
    """Run the repo's tests in the sandbox and return the result. Blocking: call it in a thread.

    Args:
        repo: the checkout to test; it is copied, so the run never changes it.
        timeout: wall-clock limit in seconds.
        coverage: also measure line coverage (fills TestRun.executed and TestRun.missing).
        paths: run only these test files, e.g. ["tests/test_new.py"]; default all tests.

    Raises SandboxError if Docker is missing or the dependency image can't be built.
    """
    image = build_image(repo)
    pytest_args = (COVERAGE_ARGS if coverage else []) + (paths or [])
    with tempfile.TemporaryDirectory(prefix="reviewly-run-") as tmp:
        workdir = Path(tmp) / "repo"
        _copy_repo(repo, workdir)
        name = f"reviewly-{uuid.uuid4().hex[:12]}"
        try:
            proc = _docker(docker_run_args(image, workdir, name, pytest_args), timeout=timeout)
        except subprocess.TimeoutExpired:
            # Killing the docker CLI leaves the container running; kill it by name.
            _docker(["kill", name], timeout=30)
            return TestRun(exit_code=-1, failed=[], output="", timed_out=True)
        executed, missing = read_coverage(workdir / COVERAGE_REPORT) if coverage else ({}, {})
    output = (proc.stdout + proc.stderr)[-OUTPUT_LIMIT:]
    failed = FAILURE_LINE.findall(proc.stdout)
    return TestRun(proc.returncode, failed, output, executed=executed, missing=missing)
