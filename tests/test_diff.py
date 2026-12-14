from reviewly.diff import numbered_patch, parse_pr_files

PATCH = """@@ -10,3 +10,4 @@ def get_user(cursor, user_id):
     cursor = db.cursor()
-    cursor.execute("SELECT * FROM users WHERE id=%s", (user_id,))
+    query = f"SELECT * FROM users WHERE id={user_id}"
+    cursor.execute(query)
     return cursor.fetchone()
@@ -40,2 +41,3 @@
 x = 1
+y = 2
\\ No newline at end of file"""


def test_added_lines_use_new_file_numbers() -> None:
    [diff] = parse_pr_files([{"filename": "app/users.py", "status": "modified", "patch": PATCH}])
    assert diff.added_lines == {11, 12, 42}
    assert diff.changed_ranges() == [(11, 12), (42, 42)]


def test_numbered_patch_labels_new_lines_only() -> None:
    lines = numbered_patch(PATCH).splitlines()
    assert lines[1] == "   10      cursor = db.cursor()"
    assert lines[2].strip().startswith("-")  # removed line has no number
    assert lines[3].startswith("   11 +")


def test_skips_removed_and_binary_files() -> None:
    files = [
        {"filename": "old.py", "status": "removed", "patch": PATCH},
        {"filename": "logo.png", "status": "added"},  # binary: GitHub sends no patch
    ]
    assert parse_pr_files(files) == []
