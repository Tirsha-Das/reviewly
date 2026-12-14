from reviewly.repo_config import RepoConfig, parse_repo_config


def test_missing_or_empty_file_gives_defaults() -> None:
    assert parse_repo_config(None) == RepoConfig()
    assert parse_repo_config("") == RepoConfig()
    assert parse_repo_config("# only a comment\n") == RepoConfig()


def test_reads_every_field() -> None:
    config = parse_repo_config(
        "agents:\n  style: false\nmin_severity: medium\nignore_paths: ['docs/**']\n"
        "auto_fix: false\nrules: ['No print() in library code']\n"
    )
    assert not config.enabled("style") and config.enabled("security")
    assert config.severe_enough("high") and not config.severe_enough("low")
    assert config.ignored("docs/a/b.md") and not config.ignored("src/app.py")
    assert config.auto_fix is False
    assert config.rules == ["No print() in library code"]


def test_invalid_file_is_ignored_not_fatal(caplog) -> None:
    for text in ("min_severity: urgent\n", "agents: [", "- a list\n", "typo_key: 1\n"):
        assert parse_repo_config(text) == RepoConfig(), text
    assert "Ignoring invalid .reviewly.yml" in caplog.text
