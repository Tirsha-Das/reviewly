"""Turn GitHub's per-file patches into the facts a reviewer needs.

GitHub's "list PR files" API gives each file a unified-diff `patch`, e.g.:

    @@ -10,3 +10,4 @@ def get_user(cursor, user_id):
         cursor = db.cursor()
    -    cursor.execute("SELECT * FROM users WHERE id=%s", (user_id,))
    +    query = f"SELECT * FROM users WHERE id={user_id}"
    +    cursor.execute(query)

Only `+` lines are new code, so only they may get a comment.
"""

import re
from dataclasses import dataclass, field

HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass
class FileDiff:
    """One changed file: its path, raw patch, and the new-file line numbers it added."""

    path: str
    patch: str
    added_lines: set[int] = field(default_factory=set)

    def changed_ranges(self) -> list[tuple[int, int]]:
        """Added lines grouped into runs, e.g. {3, 4, 5, 9} -> [(3, 5), (9, 9)]."""
        ranges: list[tuple[int, int]] = []
        for line in sorted(self.added_lines):
            if ranges and line == ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], line)
            else:
                ranges.append((line, line))
        return ranges


def walk_patch(patch: str) -> list[tuple[str, int | None, str]]:
    """Each patch line as (kind, line number in the new file, text).

    kind is "+" (added), "-" (removed), " " (unchanged context) or "@" (hunk header).
    Removed lines and headers don't exist in the new file, so their number is None.
    """
    rows: list[tuple[str, int | None, str]] = []
    new_line = 0
    for raw in patch.splitlines():
        header = HUNK_HEADER.match(raw)
        if header:
            new_line = int(header.group(1))
            rows.append(("@", None, raw))
        elif raw.startswith("-"):
            rows.append(("-", None, raw[1:]))
        elif raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        else:
            kind = "+" if raw.startswith("+") else " "
            rows.append((kind, new_line, raw[1:]))
            new_line += 1
    return rows


def numbered_patch(patch: str) -> str:
    """The patch with new-file line numbers in front, so the LLM can cite exact lines."""
    out = []
    for kind, number, text in walk_patch(patch):
        if kind == "@":
            out.append(text)
        else:
            out.append(f"{number if number is not None else '':>5} {kind}{text}")
    return "\n".join(out)


def parse_pr_files(files: list[dict]) -> list[FileDiff]:
    """FileDiffs for files that still exist and have a text patch (skips deletions and binaries)."""
    diffs = []
    for f in files:
        patch = f.get("patch")
        if f.get("status") == "removed" or not patch:
            continue
        added = {n for kind, n, _ in walk_patch(patch) if kind == "+" and n is not None}
        diffs.append(FileDiff(path=f["filename"], patch=patch, added_lines=added))
    return diffs
