# Reviewly

**An autonomous code review and fix agent, delivered as a GitHub App.**
Reviewly reviews pull requests the way a senior engineer would: it runs specialized AI reviewers, merges their findings into one ranked report, and opens **fix PRs that are only shipped after the tests pass in a Docker sandbox.**

**In 60 seconds:** open a PR, and three reviewer agents (security, performance, style) read the changed lines. You get one ranked report with inline comments. Reviewly then edits the code, runs your tests in a locked-down container, and opens a fix PR **only if they pass**. It runs on your own machine with `docker compose up`, with a free LLM key or a local model.

> **Status:** working end to end, self-hosted. Reviewer quality with an LLM is [not measured yet](#results).
>
> **Read more:** [write-up](docs/write-up.md) (what worked, what didn't) · [field guide](docs/field-guide.html) (open in a browser: architecture and code walkthrough) · [roadmap](ROADMAP.md)

---

## Why Reviewly?

Most AI review bots leave many comments and can't prove any of them are right. Reviewly differs in three ways:

1. **Specialists, not one generalist.** Separate agents for security, performance, tests and architecture, each with focused instructions and tools.
2. **Verified fixes.** Every patch is applied and tested inside an isolated Docker container. If the tests don't pass, the fix doesn't ship.
3. **Measured quality.** Precision and recall are tracked against a labeled set of real bug-fix commits, so every improvement is backed by numbers.

---

## How it works

```mermaid
flowchart TD
    GH[GitHub: PR opened / updated] -->|webhook| API[FastAPI webhook server]
    API -->|enqueue job| Q[(Redis queue)]
    Q --> W[Worker]
    W --> O{Orchestrator}
    W -->|every review, fix, token count| DB[(Postgres)]
    DB --> D[Dashboard page]

    O -->|route by changed files| S[Security agent]
    O --> P[Performance agent]
    O --> A[Style / Architecture agent]

    S --> M[Merge, dedupe and rank findings]
    P --> M
    A --> M

    M -->|inline comments + summary| GH
    M -->|fixable findings| F[Fixer agent]
    F <-->|apply patch, run tests| SB[[Docker sandbox<br/>no network, CPU/mem/time limits]]
    F -->|tests pass| FPR[Open fix PR]
    F -->|tests fail after 3 tries| NC[Comment: no verified fix]
    M -->|changed lines| T[Test-coverage agent]
    T <-->|write tests, run with coverage + mutants| SB
    T -->|pass, coverage up, mutants caught| TPR[Open test PR]
```

### The agents

| Agent | Responsibility | Tools |
|---|---|---|
| **Orchestrator** | Reads the diff, picks which reviewers to run, runs them in parallel, merges, deduplicates and ranks findings | GitHub API, agent dispatch |
| **Security** | OWASP Top 10 issues (injection, XSS, broken auth, unsafe deserialization), hardcoded secrets | Semgrep, Bandit, gitleaks, file reader |
| **Performance** | N+1 queries, expensive loops, blocking I/O in async code, missing caching | File and caller reader |
| **Test-coverage** | Finds untested changed lines and **writes the missing tests**, proven to pass, raise coverage and catch a deliberately broken copy of the code | `pytest --cov`, sandbox, `read_file`, `write_file` (new test files only), `run_tests` |
| **Style / Architecture** | Naming, duplication, oversized functions, layering violations, repo-specific rules | Ruff, repo config |
| **Fixer** | Turns a finding into a patch, tests it in the sandbox, retries on failure, opens a fix PR | `read_file`, `write_file`, `run_tests` |

Plain code (not LLMs) handles the webhooks, diff parsing, sandbox execution, Git operations and evaluation scoring.

---

## Example output

> **Reviewly review: 3 findings (1 critical, 1 medium, 1 low)**
>
> | # | Severity | Agent | Location | Issue |
> |---|---|---|---|---|
> | 1 | 🔴 Critical | Security | `app/users.py:42` | SQL injection: user input is formatted into the query |
> | 2 | 🟠 Medium | Performance | `app/orders.py:88` | N+1 query inside loop over `orders` |
> | 3 | 🟢 Low | Style | `app/utils.py:10` | Function `proc` does 4 things; consider splitting |
>
> 🔧 **Fix PR opened for #1**, with tests passing (42/42) in the sandbox.

---

## Tech stack

| Area | Choice |
|---|---|
| Language | Python 3.12 |
| Web server | FastAPI + Uvicorn |
| GitHub integration | GitHub App (JWT + installation tokens), REST API |
| LLM | Bring your own: Gemini, Groq or Ollama through one OpenAI-compatible client, with structured JSON output |
| Static analysis | Semgrep, Bandit, gitleaks, Ruff |
| Sandbox | Docker (Docker SDK for Python) |
| Queue | Redis + `arq` |
| Database | PostgreSQL (SQLAlchemy Core; SQLite in tests) |
| Testing | pytest, pytest-cov |
| CI | GitHub Actions |
| Deployment | Docker Compose |

---

## Project structure

```
reviewly/
├── src/reviewly/
│   ├── app.py            # FastAPI app: receives webhooks and queues jobs
│   ├── api/              # Routes (health, webhook) and webhook signature check
│   ├── queue.py          # Redis job queue: one job per commit, rate limit
│   ├── worker.py         # Takes jobs off the queue
│   ├── handlers.py       # One job: review, post, fix, write tests, save
│   ├── review.py         # Reviews one PR and posts the report
│   ├── orchestrator.py   # Routes files to agents, merges and ranks findings
│   ├── agents/           # security, performance, style, fixer, tester
│   ├── static_tools.py   # Semgrep, Bandit, gitleaks
│   ├── llm.py            # One client for every provider, token budget
│   ├── sandbox/          # Docker test runner with resource limits
│   ├── fix.py            # Opens fix PRs
│   ├── add_tests.py      # Opens test PRs
│   ├── github/           # App auth, REST client, git
│   ├── db.py             # Tables, saving reviews, dashboard numbers
│   ├── dashboard.py      # The dashboard page
│   └── cli.py            # `reviewly review` and `reviewly dashboard`
├── eval/                 # Labeled dataset, run_eval.py, saved results
├── tests/
├── docs/                 # Field guide, write-up, demo script, GitHub App setup
├── Dockerfile
└── docker-compose.yml
```

---

## Getting started

### Prerequisites
- Python 3.12+
- Docker
- A GitHub account (to create a GitHub App)
- A free LLM API key ([Gemini](https://aistudio.google.com/apikey) or [Groq](https://console.groq.com/keys)), or [Ollama](https://ollama.com) installed locally

### 1. Clone and install

```bash
git clone https://github.com/Tirsha-Das/reviewly.git
```

```bash
cd reviewly
```

```bash
python -m venv .venv && source .venv/bin/activate
```

```bash
pip install -e ".[dev,tools]"
```

Also install [gitleaks](https://github.com/gitleaks/gitleaks#installing) for secret scanning (optional).

### 2. Create the GitHub App

1. Go to **GitHub → Settings → Developer settings → GitHub Apps → New GitHub App**
2. **Webhook URL:** your public URL + `/webhook` (for local development use [smee.io](https://smee.io))
3. **Webhook secret:** generate a random string and keep it for `.env`
4. **Permissions:**
   - Pull requests: Read & write
   - Contents: Read & write
   - Checks: Read & write
   - Metadata: Read
5. **Subscribe to events:** Pull request
6. Create the app, then **generate a private key** (`.pem` file)
7. Install the app on a test repository

### 3. Configure environment

```bash
cp .env.example .env
```

```dotenv
GITHUB_APP_ID=123456
GITHUB_PRIVATE_KEY_PATH=./secrets/reviewly.pem
GITHUB_WEBHOOK_SECRET=change-me
LLM_PROVIDER=gemini          # gemini | groq | ollama | claude | none
LLM_API_KEY=your-key-here
MAX_FILES=50
MAX_DIFF_LINES=2000
MAX_INLINE_COMMENTS=10       # inline comments on the top N findings; the summary lists all
MAX_FIXES_PER_PR=1           # Fixer: fix the top finding per PR (0 = off; needs Docker)
WRITE_TESTS=true             # Test-coverage agent: open a PR with tests for untested code (needs Docker)
MAX_TOKENS_PER_PR=200000     # LLM tokens one PR may use across all agents (0 = no limit)
MAX_REVIEWS_PER_HOUR=60      # queued reviews per repo per hour; more get HTTP 429
# Docker Compose only
SMEE_URL=https://smee.io/your-channel
POSTGRES_PASSWORD=pick-a-password
```

Put the app's private key at `secrets/reviewly.pem` (or point `GITHUB_PRIVATE_KEY_FILE` at it).

> ⚠️ Never commit `.env` or `.pem` files. Both are in `.gitignore`.

### 4. Run

```bash
docker compose up -d --build
```

This starts five containers: `api` (receives webhooks, queues a job in Redis, replies 202), `worker` (does the reviews, up to 10 PRs at once), `redis`, `postgres` and `smee` (relays GitHub's webhooks to the api). Follow the worker with `docker compose logs -f worker`: every line is JSON, with a trace per LLM call (agent, tokens, latency, cost). Each commit is reviewed once and saved in Postgres; a newer push cancels the older review. The PR's Checks tab shows "Reviewly review — N issues".

Without Docker Compose, run Redis and Postgres yourself, then `uvicorn reviewly.app:app --port 8000` and `arq reviewly.worker.WorkerSettings` in two terminals.

Or run a review locally without posting anything:

```bash
reviewly review <owner>/<repo> <pr_number> --dry-run
```

Without `--dry-run` the review is posted and, if `MAX_FIXES_PER_PR` is above 0, the Fixer runs too. With `WRITE_TESTS=true` the test-coverage agent runs after it.

### Dashboard

```bash
docker compose exec -T worker reviewly dashboard > dashboard.html
```

One HTML page from the database, to open in a browser: findings by type and severity, how many fixes and test PRs were verified, tokens and cost per PR, and the 50 latest reviews. Run it again to refresh. Without Compose, `reviewly dashboard > dashboard.html` reads `DATABASE_URL`. Cost stays at $0 unless you set `LLM_INPUT_PRICE` and `LLM_OUTPUT_PRICE`.

### The Fixer

With `MAX_FIXES_PER_PR=1` (and Docker running), Reviewly tries to fix the top finding of each PR:

1. Clone the PR branch and run its tests in the Docker sandbox: the **baseline**.
2. The LLM edits the code with tool calls (`read_file`, `write_file`, `run_tests`); test files are off-limits.
3. The fix ships only if no test that passed before now fails (max 3 test runs).
4. Reviewly pushes `reviewly/fix-<pr>-<finding-id>` and opens a PR **into the PR's branch**, with the test results in the body. Otherwise it comments why there's no fix.

The sandbox installs the repo's dependencies when it builds the image, then runs the tests with no network, 1 CPU, 1 GB memory, 256 processes, a time limit, a non-root user and a read-only filesystem. Python repos with `pytest` only, for now.

### The test-coverage agent

With `WRITE_TESTS=true` (and Docker running), Reviewly writes tests for the PR's untested code:

1. Clone the PR branch and run its tests with coverage in the sandbox. Note which **changed lines** no test runs, and the functions they're in.
2. The LLM reads an existing test to copy its style, then creates **new** test files with tool calls. Code and existing tests are off-limits.
3. The tests ship only if they pass, raise the coverage of the changed lines, and **fail on a mutant**: each newly tested function broken on purpose (comparisons flipped, `+`/`-` swapped, `return None`). Max 3 test runs.
4. Reviewly pushes `reviewly/tests-<pr>` and opens a PR **into the PR's branch** with coverage before and after. Otherwise it comments why not.

---

## Per-repo configuration

Add a `.reviewly.yml` to any repo where the app is installed. Every key is optional; Reviewly reads it from the PR's **base** branch, so a PR can't turn off its own review:

```yaml
agents:                     # every agent is on unless turned off here
  style: false              # security | performance | style
min_severity: medium        # don't report below this level
ignore_paths:               # glob patterns; matching files are not reviewed
  - "docs/**"
  - "vendor/*"
auto_fix: false             # never open fix PRs here, even if MAX_FIXES_PER_PR > 0
auto_tests: false           # never open test PRs here, even if WRITE_TESTS=true
rules:                      # extra rules for the Style/Architecture agent
  - "Views never import from the db package directly."
```

The Orchestrator also routes by file kind on its own: docs go only to the Style agent, config files only to Security, tests skip Performance, and migrations skip Style. Files whose path looks like auth code are marked high priority for the Security agent.

---

## Evaluation

Reviewly is measured on a labeled dataset in `eval/dataset/`: real security fixes from open-source Python projects (CVE/GHSA advisories, the source **CVEfixes** uses), small synthetic PRs for the Performance and Style agents, plus clean PRs to measure false alarms. Each case is a fake PR that goes through the same review code as a real one.

- **Fix commit, reversed** → a PR that introduces the bug; Reviewly reviews it
- **Labeled lines** → where the bug is in that PR
- A finding counts as correct if it is in the labeled file within 3 lines of the bug (`--tolerance`)

```bash
python eval/run_eval.py                              # all agents; provider from .env
python eval/run_eval.py --agent performance          # one agent, scored on its own labeled bugs
python eval/run_eval.py --provider none gemini groq  # compare providers (keys: GEMINI_API_KEY, GROQ_API_KEY)
python eval/run_eval.py --min-confidence 0.5         # try a confidence threshold
```

Every run is saved to `eval/results/<date>_<git-sha>.json`, and `eval/results/report.md` compares all saved runs. See `eval/dataset/README.md` to add cases.

### Results

7 cases: 7 labeled bugs (4 security, 2 performance, 1 style) in 6 of them, and 1 clean PR. One bug moves recall by 14 points, so read them as a trend.

| Run | Bugs caught (recall) | True / all findings (precision) | Time / PR |
|---|---|---|---|
| Scanners only (Semgrep + Bandit + gitleaks), no LLM | 0/7 (0.00) | 0/1 (0.00) | 2.9 s |
| With an LLM | not measured yet | not measured yet | – |

The scanners catch none of these bugs: the security ones are logic flaws (a regex `match` that should be `fullmatch`, `commonprefix` instead of `commonpath`), not known-bad patterns. That gap is what the LLM step is for. To fill in the LLM row, run `python eval/run_eval.py --agent all --provider gemini` with your key. All runs: [`eval/results/report.md`](eval/results/report.md).

---

## Safety and security

- **Sandboxed execution:** PR code and fixes run in Docker with no network, CPU/memory/PID limits, a time limit, a non-root user and a read-only root filesystem.
- **Verified webhooks:** every request is checked with HMAC-SHA256 against the webhook secret.
- **Least privilege:** the GitHub App asks only for the permissions it needs.
- **Cost limits:** a per-PR token budget and a per-repo hourly review limit; very large diffs are skipped with a comment.
- **No secrets in logs:** GitHub tokens, auth headers, private keys and configured secrets are redacted from every log line.
- **Changed lines only:** reviewers comment only on code the PR changed.
- **Fixes never auto-merge:** fix PRs always need a human to approve them.

---

## Roadmap

See [ROADMAP.md](ROADMAP.md) for the full phase-by-phase plan.

- [x] Phase 0 — Foundations
- [x] Phase 1 — Hello GitHub App
- [x] Phase 2 — Security agent
- [x] Phase 3 — Evaluation harness
- [x] Phase 4 — Docker sandbox + Fixer
- [x] Phase 5 — More reviewers + Orchestrator
- [x] Phase 6 — Test-coverage agent
- [x] Phase 7 — Production hardening
- [ ] Phase 8 — Polish and showcase (left: demo video, eval with an LLM)

---

## License

MIT
