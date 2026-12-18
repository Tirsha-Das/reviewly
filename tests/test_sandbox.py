import shutil
import subprocess
from pathlib import Path

import pytest

from reviewly.sandbox import runner
from reviewly.sandbox.runner import TestRun, docker_run_args, requirements, run_tests


def test_requirements_merge_files_and_pyproject(tmp_path) -> None:
    (tmp_path / "requirements.txt").write_text(
        "flask==3.0  # web\n# comment\n-r dev.txt\n-e .\n./local\n\nrequests\n"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["requests", "click"]\n'
        '[project.optional-dependencies]\ntest = ["hypothesis"]\ndocs = ["sphinx"]\n'
    )
    assert requirements(tmp_path) == [
        "pytest",
        "pytest-cov",
        "flask==3.0",
        "requests",
        "click",
        "hypothesis",
    ]


def test_requirements_survive_a_broken_pyproject(tmp_path) -> None:
    (tmp_path / "pyproject.toml").write_text("not = [toml")
    assert requirements(tmp_path) == ["pytest", "pytest-cov"]


def test_run_args_carry_every_safety_limit(tmp_path) -> None:
    args = docker_run_args("img", tmp_path, "box")
    joined = " ".join(args)
    for flag in ["--network none", "--memory 1g", "--cpus 1", "--pids-limit 256", "--read-only",
                 "--user 1000:1000", "--cap-drop ALL"]:  # fmt: skip
        assert flag in joined
    assert f"{tmp_path}:/work" in args
    assert args[-len(runner.TEST_COMMAND) :] == runner.TEST_COMMAND


def test_summary_is_pytests_last_line() -> None:
    run = TestRun(1, ["t.py::a"], "....F\n===== 1 failed, 4 passed in 0.1s =====\n")
    assert run.summary == "1 failed, 4 passed in 0.1s"
    assert not run.passed
    assert TestRun(-1, [], "", timed_out=True).summary == "timed out"


class FakeDocker:
    """Stands in for the docker CLI: the image exists, and `run` prints canned pytest output."""

    def __init__(self, stdout: str = "", code: int = 0, hang: bool = False) -> None:
        self.stdout, self.code, self.hang = stdout, code, hang
        self.calls: list[list[str]] = []
        self.mounted: list[str] = []

    def __call__(self, args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if args[0] == "run":
            workdir = args[args.index("--volume") + 1].split(":")[0]
            self.mounted = sorted(p.name for p in Path(workdir).iterdir())
            if self.hang:
                raise subprocess.TimeoutExpired(args, timeout)
        code = self.code if args[0] == "run" else 0
        return subprocess.CompletedProcess(args, code, self.stdout, "")


def test_run_tests_reports_failures_and_hides_git(tmp_path, monkeypatch) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "app.py").write_text("x = 1\n")
    out = "F.\nFAILED tests/test_app.py::test_x - AssertionError\n1 failed, 1 passed in 0.1s\n"
    fake = FakeDocker(out, code=1)
    monkeypatch.setattr(runner, "_docker", fake)
    run = run_tests(tmp_path, timeout=10)
    assert (run.exit_code, run.failed) == (1, ["tests/test_app.py::test_x"])
    assert fake.mounted == ["app.py"]  # .git never reaches the container


def test_timeout_kills_the_container(tmp_path, monkeypatch) -> None:
    fake = FakeDocker(hang=True)
    monkeypatch.setattr(runner, "_docker", fake)
    run = run_tests(tmp_path, timeout=1)
    assert run.timed_out and not run.passed
    assert fake.calls[-1][0] == "kill"


def docker_works() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not docker_works(), reason="Docker is not available")
def test_real_sandbox_runs_tests_without_network(tmp_path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_calc.py").write_text(
        "import socket\n\nfrom calc import add\n\n\n"
        "def test_add():\n    assert add(2, 2) == 4\n\n\n"
        "def test_no_network():\n"
        "    try:\n        socket.create_connection(('1.1.1.1', 53), timeout=2)\n"
        "    except OSError:\n        return\n    raise AssertionError('network is reachable')\n"
    )
    run = run_tests(tmp_path, timeout=120)
    assert run.exit_code == 1, run.output
    assert run.failed == ["tests/test_calc.py::test_add"]  # the network test passed
    (tmp_path / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    assert run_tests(tmp_path, timeout=120).passed
