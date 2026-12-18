"""Per-repo settings from an optional `.reviewly.yml` at the root of the repo.

agents:              # every agent is on unless turned off here
  style: false
min_severity: medium # drop findings below this level
ignore_paths:        # glob patterns; matching files are not reviewed
  - "docs/**"
auto_fix: false      # never open fix PRs here, even if MAX_FIXES_PER_PR > 0
auto_tests: false    # never open test PRs here, even if WRITE_TESTS=true
rules:               # extra rules for the Style/Architecture agent
  - "Views never import from the db package directly."
"""

import fnmatch
import logging

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from reviewly.findings import SEVERITY_ORDER, Severity

log = logging.getLogger(__name__)

CONFIG_FILE = ".reviewly.yml"
AGENTS = ("security", "performance", "style")


class RepoConfig(BaseModel):
    """A repo's `.reviewly.yml`. Every field has a default, so a missing file means defaults."""

    model_config = ConfigDict(extra="forbid")  # a typo'd key is an error, not silently ignored

    agents: dict[str, bool] = {}
    min_severity: Severity = "info"
    ignore_paths: list[str] = []
    auto_fix: bool = True
    auto_tests: bool = True
    rules: list[str] = []

    def enabled(self, agent: str) -> bool:
        """True unless the repo turned this agent off."""
        return self.agents.get(agent, True)

    def ignored(self, path: str) -> bool:
        """True if the path matches one of ignore_paths (fnmatch globs; `*` also crosses `/`)."""
        return any(fnmatch.fnmatch(path, pattern) for pattern in self.ignore_paths)

    def severe_enough(self, severity: str) -> bool:
        """True if a finding of this severity is at or above min_severity."""
        return SEVERITY_ORDER[severity] <= SEVERITY_ORDER[self.min_severity]


def parse_repo_config(text: str | None) -> RepoConfig:
    """The config in a `.reviewly.yml`'s text. None, an empty file or an invalid one gives defaults.

    The file is external input, so it is validated here; a broken file is logged, never fatal.
    """
    if not text:
        return RepoConfig()
    try:
        data = yaml.safe_load(text) or {}
        config = RepoConfig.model_validate(data)
    except (yaml.YAMLError, ValidationError) as exc:
        log.warning("Ignoring invalid %s: %s", CONFIG_FILE, exc)
        return RepoConfig()
    unknown = set(config.agents) - set(AGENTS)
    if unknown:
        log.warning("%s names unknown agents %s; known: %s", CONFIG_FILE, unknown, AGENTS)
    return config
