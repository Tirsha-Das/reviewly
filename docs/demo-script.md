# Demo video script (2–3 minutes)

One take: open a PR with a SQL injection, watch the review arrive, then open the fix PR with its
passing tests.

## Before recording

1. In `.env`: a real `LLM_API_KEY`, `MAX_FIXES_PER_PR=1`, `SMEE_URL` and `POSTGRES_PASSWORD`.
2. `docker compose up -d --build`, then check `docker compose ps` shows five running services.
3. In a playground repo where the app is installed, put this on `main`:

   `app/__init__.py`: empty.

   `app/users.py`:

   ```python
   import sqlite3


   def find_user(db: sqlite3.Connection, name: str):
       """The user row with this name, or None."""
       return db.execute("SELECT id, name FROM users WHERE name = ?", (name,)).fetchone()
   ```

   `tests/test_users.py`:

   ```python
   import sqlite3

   from app.users import find_user


   def test_find_user():
       db = sqlite3.connect(":memory:")
       db.execute("CREATE TABLE users (id INTEGER, name TEXT)")
       db.execute("INSERT INTO users VALUES (1, 'ada')")
       assert find_user(db, "ada") == (1, "ada")
       assert find_user(db, "bob") is None
   ```

   `pyproject.toml`, so the tests can import `app`:

   ```toml
   [tool.pytest.ini_options]
   pythonpath = ["."]
   ```

4. Make a branch where the query in `find_user` is this instead. Push it, but don't open the PR yet:

   ```python
       return db.execute(f"SELECT id, name FROM users WHERE name = '{name}'").fetchone()
   ```

5. Rehearse once with another branch. The first fix builds the sandbox image, which is slow; later
   runs reuse it.

## The take

| Time | On screen | Say |
|---|---|---|
| 0:00 | README, first screen | "Reviewly reviews pull requests, and proves its fixes by running the tests." |
| 0:15 | The branch's diff | "This change puts a name straight into SQL. The tests still pass, so CI wouldn't catch it." |
| 0:30 | Click **Create pull request**; next to it, `docker compose logs -f worker` | "GitHub sends a webhook. The API queues a job and a worker picks it up." |
| 0:50 | The review: summary table, then the inline comment | "Three agents looked at it. Here's the injection, on the exact line." |
| 1:20 | The Checks tab | "The result is on the commit too." |
| 1:30 | The fix PR: its diff, then the before/after test table | "The Fixer rewrote the query and ran the tests in a sandbox with no network. It opened this PR only because they passed. A human still merges it." |
| 2:10 | `docker compose exec -T worker reviewly dashboard > dashboard.html`, then the page | "Every review is saved: findings, fix success rate, tokens and cost per PR." |
| 2:30 | README results table | "And the reviewers are scored on known bugs, so I can tell if a change makes them better." |

Cut the waiting time in editing, and say so on screen ("sped up"). If the Fixer comments "no
verified fix" instead, keep it as a second clip: it shows Reviewly doesn't ship what it can't prove.
