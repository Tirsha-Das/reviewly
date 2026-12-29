import json
import shutil
from pathlib import Path

import pytest

from reviewly.static_tools import parse_bandit, parse_gitleaks, parse_semgrep, run_static_tools


def test_bandit_redacts_hardcoded_password() -> None:
    output = json.dumps(
        {
            "results": [
                {
                    "filename": "./app/x.py",
                    "line_number": 3,
                    "line_range": [3],
                    "issue_severity": "LOW",
                    "issue_confidence": "MEDIUM",
                    "test_id": "B105",
                    "test_name": "hardcoded_password_string",
                    "issue_text": "Possible hardcoded password: 'hunter2'",
                }
            ]
        }
    )
    [finding] = parse_bandit(output)
    assert finding.file == "app/x.py"
    assert "hunter2" not in finding.explanation
    assert finding.category == "hardcoded-password-string"


def test_semgrep_maps_severity_and_rule() -> None:
    output = json.dumps(
        {
            "results": [
                {
                    "check_id": "python.lang.security.audit.formatted-sql-query",
                    "path": "app/x.py",
                    "start": {"line": 4},
                    "end": {"line": 5},
                    "extra": {"message": "SQL built with a string", "severity": "ERROR"},
                }
            ]
        }
    )
    [finding] = parse_semgrep(output)
    assert (finding.severity, finding.category) == ("high", "formatted-sql-query")
    assert (finding.line_start, finding.line_end) == (4, 5)


def test_gitleaks_never_copies_the_secret() -> None:
    output = json.dumps(
        [
            {
                "RuleID": "aws-access-token",
                "Description": "AWS key",
                "File": "app/x.py",
                "StartLine": 2,
                "EndLine": 2,
                "Match": "AKIAREALKEY",
                "Secret": "AKIAREALKEY",
            }
        ]
    )
    [finding] = parse_gitleaks(output)
    assert finding.severity == "critical"
    assert "AKIAREALKEY" not in finding.model_dump_json()


def test_gitleaks_that_printed_nothing_is_a_failure() -> None:
    """gitleaks before 8.19 has no `dir` command and prints nothing; that must not look clean."""
    with pytest.raises(ValueError):  # run_static_tools() logs it as a warning
        parse_gitleaks("")
    assert parse_gitleaks("[]\n") == []


@pytest.mark.skipif(not shutil.which("bandit"), reason="bandit not installed")
def test_bandit_flags_sql_injection_for_real(tmp_path: Path, monkeypatch) -> None:
    from reviewly import static_tools

    monkeypatch.setattr(static_tools, "TOOLS", [t for t in static_tools.TOOLS if t[0] == "bandit"])
    (tmp_path / "users.py").write_text(
        "def get_user(cursor, user_id):\n"
        '    cursor.execute(f"SELECT * FROM users WHERE id={user_id}")\n'
    )
    [finding] = run_static_tools(tmp_path)
    assert (finding.file, finding.line_start) == ("users.py", 2)
