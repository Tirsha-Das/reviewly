# Reviewly — Build Roadmap

A step-by-step plan for building an autonomous code review and fix agent as a GitHub App.
It assumes you are starting from zero. Every phase ends with something that **works and can be demoed**.

**Total estimate:** about 10–12 weeks at 10–15 hours a week. Phases 0–4 make a solid portfolio project on their own; phases 5–8 make it stand out.

---

## Cost plan: $0 to build and run

Reviewly is built to industry standard but runs for one user at no cost.

- **Bring your own LLM.** Reviewly talks to every model through one OpenAI-compatible client. The provider is picked in `.env`, never in code:

  | `LLM_PROVIDER` | Cost | Notes |
  |---|---|---|
  | `gemini` (default) | Free tier | Good quality, large context. Free-tier data may be used for training, so use it on your own repos only |
  | `groq` | Free tier | Fast open models, lower review quality |
  | `ollama` | Free, local | No key, private, needs a decent PC |
  | `claude` | Paid API credit | Optional. A Claude Pro/Max chat plan does **not** include API usage |
  | `none` | Free | Static tools only (Semgrep, Bandit, gitleaks), no LLM step |

  Adding another OpenAI-compatible provider is one entry in a table, or set `LLM_BASE_URL` directly.
- **Everything else is free and self-hosted:** GitHub App, Docker on your own machine, Semgrep/Bandit/gitleaks, public eval datasets, Postgres and Redis in Docker Compose, GitHub Actions (free on public repos).
- **Free tiers are rate-limited, not billed.** Reviewly waits and retries on `429` instead of failing.

---

## Overview

| Phase | Name | What you have at the end | Time |
|---|---|---|---|
| 0 | Foundations | Python, Git, Docker and an LLM API working on your machine | 1 week |
| 1 | Hello GitHub App | The app comments "Hello" on any new PR | 1 week |
| 2 | First reviewer (Security) | Real security findings posted on PRs | 1.5 weeks |
| 3 | Evaluation harness | Precision/recall numbers for the Security agent | 1.5 weeks |
| 4 | Docker sandbox + Fixer | Fix PRs that are opened only when the tests pass | 2 weeks |
| 5 | More reviewers + Orchestrator | 4 reviewers, routing, one merged and ranked report | 1.5 weeks |
| 6 | Test-coverage agent | Missing tests written and verified automatically | 1 week |
| 7 | Production hardening | Queue, database, cost limits, logging, deployment | 1 week |
| 8 | Polish and showcase | Dashboard, demo video, write-up, final eval numbers | 1 week |

```
Phase 0 ─► 1 ─► 2 ─► 3 ─► 4 ─► 5 ─► 6 ─► 7 ─► 8
                     ▲
                     └── from here on, every change is measured against the eval set
```

---

## Phase 0 — Foundations (week 1)

**Goal:** have every tool installed and understood well enough to start.

### Tasks
- [ ] Install Python 3.12, `uv` (or `pip` + `venv`), Git, Docker Desktop / Docker Engine
- [ ] Create the repo `reviewly` with this structure: `src/`, `tests/`, `eval/`, `README.md`, `pyproject.toml`
- [ ] Set up `ruff` (lint/format) and `pytest`; write one test that passes
- [ ] Get a free LLM API key (Gemini or Groq), or install Ollama. Write `scripts/hello_llm.py`, which sends a prompt and prints the reply
- [ ] Make the model return **JSON** that matches a Pydantic schema (structured output)
- [ ] Run `docker run hello-world`, then `docker run python:3.12 python -c "print(1+1)"`
- [ ] Read a diff: make a branch, change a file, run `git diff main`

### You'll learn
Virtual environments, project layout, unit tests, LLM API basics, tokens and cost, structured output, what a container is.

### Done when
`pytest` passes, `hello_llm.py` returns validated JSON, and Docker runs a Python one-liner.

---

## Phase 1 — Hello GitHub App (week 2)

**Goal:** GitHub calls your server when a PR opens, and your server replies with a comment.

### Tasks
- [ ] Read about the difference between a **GitHub App** and a personal access token
- [ ] Create a GitHub App (Settings → Developer settings → GitHub Apps)
  - Permissions: Pull requests (read/write), Contents (read/write), Checks (read/write), Metadata (read)
  - Subscribe to events: `pull_request`
  - Download the private key (`.pem`) and **never commit it**
- [ ] Build a FastAPI server with a `POST /webhook` endpoint
- [ ] **Verify the webhook signature** (`X-Hub-Signature-256`, HMAC-SHA256). Reject anything unsigned
- [ ] Expose your local server with `smee.io` or `ngrok` so GitHub can reach it
- [ ] Authenticate as the app: JWT → installation access token
- [ ] On `pull_request.opened` / `synchronize`, fetch the diff and post a comment: "👋 Reviewly saw N changed files"
- [ ] Create a test repo (`reviewly-playground`) and install the app on it

### You'll learn
Webhooks, HMAC signatures, JWT, GitHub REST API, env vars and secret handling.

### Done when
Opening a PR in the playground repo produces a comment within a few seconds.

---

## Phase 2 — First reviewer: Security agent (weeks 3–4)

**Goal:** one real agent that finds real problems.

### Tasks
- [x] **Provider-agnostic LLM client** (`reviewly/llm.py`): one OpenAI-compatible client, configured by `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL` and optional `LLM_BASE_URL`
  - Move the provider table from `scripts/hello_llm.py` into this module (the switch from `anthropic` to `openai` was done in Phase 0)
  - Validate every reply against the `Finding` schema; retry once, then drop invalid output
  - Retry with backoff on `429` (free-tier rate limits)
  - `LLM_PROVIDER=none` skips the LLM step and posts static-tool findings only
- [x] **Budget limits from day one**: max files and max diff size per PR; skip oversized PRs with a polite comment
- [x] Define the shared **`Finding` schema** (all agents will use it):
  ```python
  class Finding(BaseModel):
      agent: str            # "security"
      file: str
      line_start: int
      line_end: int
      severity: Literal["critical", "high", "medium", "low", "info"]
      category: str         # e.g. "sql-injection", "hardcoded-secret"
      title: str
      explanation: str
      suggested_fix: str | None
      confidence: float     # 0.0–1.0
  ```
- [x] Parse the diff into hunks: file, changed line ranges, surrounding context
- [x] Run static tools first (cheap and reliable): **Semgrep**, **Bandit** (Python), **gitleaks** (secrets)
- [x] Give the LLM the diff and the tool output. Ask it to (a) confirm or drop each tool hit and (b) find what the tools missed
- [x] Keep only findings on **changed lines** (don't blame the PR author for old code)
- [x] Post findings as **inline review comments** on the exact lines, plus one summary comment
- [x] Add a `--dry-run` CLI: `reviewly review <owner/repo> <pr_number>` prints findings without posting

### You'll learn
OWASP Top 10, static analysis, prompt design, how to cut down false positives, how the GitHub review API works.

### Done when
A PR adding `cursor.execute(f"SELECT * FROM users WHERE id={user_id}")` gets an inline "SQL injection" comment, and a PR with an AWS key gets a "secret" comment.

---

## Phase 3 — Evaluation harness (weeks 4–5)

**Goal:** stop guessing whether the agent is good. **Measure it.**
This is the phase that sets the project apart from most portfolio projects, so don't skip it.

### Tasks
- [x] Build a labeled dataset in `eval/dataset/`:
  - Start from public datasets of real bug-fix commits: **BugsInPy** (Python bugs) and **CVEfixes** (security fixes)
  - Done with 4 CVE/GHSA security fixes. BugsInPy bugs are functional, not security, so they wait for the Phase 5 reviewers
  - For each case: the **buggy commit**, the **fix commit**, and the labeled file and lines of the bug
  - Add **clean cases** (normal PRs with no bug) so you can measure false alarms
  - Target: **5 cases** (at least 1 clean case). Enough to prove the harness works; with 5 cases one miss moves recall by 20%, so read the numbers as a trend, not a verdict. Adding cases later needs no code change
- [x] Write `eval/run_eval.py`:
  1. Turn each buggy commit into a "fake PR" diff
  2. Run the agent(s) on it
  3. A finding is a **true positive** if it points at the labeled file within ±N lines of the bug
  4. Calculate **precision, recall, F1**, cost per PR, and time per PR
     - Cost is counted in LLM tokens per PR: free tiers bill nothing, and prices change per provider
- [x] Save every run to `eval/results/<date>_<git-sha>.json`
- [x] Generate a simple Markdown/HTML report comparing runs
- [x] Use the harness to tune: prompt changes, confidence threshold, which tools to include
  - First tuning: skipping Bandit's `assert` check cut false alarms from 5 to 1. Prompt and threshold tuning need a run with an LLM key
- [x] `--provider` flag: run the same cases on Gemini, Groq, Ollama and `none`, and compare them in one table (all free)

### Metrics
- **Precision** = true findings ÷ all findings → "how often is it right when it complains?"
- **Recall** = bugs caught ÷ all real bugs → "how many bugs does it miss?"
- **F1** = balance of the two
- **Cost/PR** and **latency/PR**

### You'll learn
Building datasets, evaluation methodology, precision/recall tradeoffs, experiment tracking.

### Done when
`python eval/run_eval.py --agent security` prints a metrics table, and you have one before/after improvement backed by numbers.

---

## Phase 4 — Docker sandbox + Fixer agent (weeks 6–7)

**Goal:** patches that are **proven** to work before any human sees them.

### 4a. Sandbox
Plain `docker run` on your own machine (free; Docker Desktop is free for personal use). No paid sandbox service.
- [x] `sandbox/runner.py`: clone the PR branch into a temp dir and start a container from a per-language image
- [x] Safety limits (a must, because you're running untrusted code):
  - `--network none` (no internet)
  - CPU, memory and PID limits (`--cpus 1 --memory 1g --pids-limit 256`)
  - wall-clock timeout (e.g. 5 minutes), then kill
  - non-root user, read-only root filesystem, only the repo mounted writable
- [x] Detect how to run tests (`pytest`, `npm test`, …) and install dependencies **in the image build step**, not at run time with network on
  - Done for Python (`pytest`, dependencies from `requirements*.txt` and `pyproject.toml`). Other languages wait for the multi-language stretch goal
- [x] Return structured results: passed/failed, failing test names, trimmed output

### 4b. Fixer agent
- [x] Input: one `Finding` and the relevant file(s)
- [x] The agent loop, using **tool calls**: `read_file`, `write_file`, `run_tests`
  - Check that the chosen provider/model supports tool calling; if not, the Fixer is skipped with a clear message
- [x] Rules:
  - run the **baseline** tests first. If they already fail, record that and don't blame the fix
  - apply the patch, run the tests, read the failures, retry (**max 3 attempts**)
  - ship only if the tests pass **and** no test that passed before now fails
- [x] If successful: create branch `reviewly/fix-<pr>-<finding-id>`, commit, and open a PR **into the original PR branch**, linking the finding
- [x] If not: comment "couldn't produce a verified fix" with the reason
- [x] Off by default: `MAX_FIXES_PER_PR` (in `.env`) sets how many of the top findings get a fix attempt

### You'll learn
Docker security, agent loops, tool use, retry/stop logic, Git automation.

### Done when
The SQL injection PR from Phase 2 gets an automatic fix PR that uses a parameterized query, with green tests shown in the PR body.

---

## Phase 5 — More reviewers + Orchestrator (weeks 8–9)

**Goal:** the full multi-agent review.

### Tasks
- [x] **Performance agent**: N+1 queries, nested loops over large data, blocking I/O in async code, missing caching
- [x] **Style/Architecture agent**: naming, duplication, oversized functions, layer violations; reads optional repo rules from `.reviewly.yml`
- [x] **Orchestrator**:
  - **Routing**: decide which agents run based on changed files (docs only → skip security/perf; migrations → perf; auth code → security high priority). A small, cheap model or plain rules is enough here
  - **Run agents in parallel** (`asyncio.gather`)
  - **Merge**: deduplicate findings on the same lines that describe the same thing
  - **Rank**: severity × confidence, critical first
    - Done as severity first, then confidence: a likely-wrong critical still outranks a sure low, so the most dangerous issue is never buried
  - **Report**: one summary comment with a table plus inline comments for the top N
- [x] Per-repo config file `.reviewly.yml`: enabled agents, minimum severity, paths to ignore, auto-fix on/off
  - Read from the PR's base branch, so a PR can't switch off its own review
- [x] Run the eval for **every agent** and the combined system
  - `--agent security|performance|style|all`, with 2 synthetic cases for the new agents. Baseline run without an LLM is saved; the Performance and Style agents are LLM-only, so their real numbers need a run with an LLM key

### You'll learn
Multi-agent orchestration, concurrency, deduplication/ranking, configuration design.

### Done when
One PR produces a single ranked report with findings from several agents and no duplicates.

---

## Phase 6 — Test-coverage agent (week 10)

**Goal:** find untested changed code and write tests for it.

### Tasks
- [x] Run `pytest --cov` in the sandbox and get coverage for the **changed lines only**
  - Modules no test imports are missing from coverage's report; their statements count as untested
- [x] For uncovered functions, the agent writes tests that follow the repo's existing test style
  - It may only create new test files (not `conftest.py`), and reads an existing test first
- [x] Verify inside the sandbox:
  - the new tests **pass** on the PR code
  - coverage of changed lines **went up**
  - (bonus) **mutation check**: break the code on purpose and the new test must fail. This proves the test actually tests something
    - Done and required: one mutant per newly tested function (comparisons flipped, `+`/`-` swapped, `return None`), up to 3 per run
- [x] Open the tests as a fix PR, just like the Fixer
  - Branch `reviewly/tests-<pr>` into the PR's branch. Off by default: `WRITE_TESTS=true` turns it on, `auto_tests: false` in `.reviewly.yml` turns it off per repo

### You'll learn
Coverage tools, what makes a good test, mutation testing.

### Done when
A PR adding an untested function gets a follow-up PR with passing tests that raise coverage.

---

## Phase 7 — Production hardening (week 11)

**Goal:** make it reliable enough that someone else could install it.

### Tasks
- [x] **Job queue**: the webhook replies `202` right away and pushes a job to Redis. A worker (`arq` or `RQ`) does the review
- [x] **Idempotency**: the same commit SHA is never reviewed twice; a new push cancels the old job
- [x] **Database** (Postgres): store reviews, findings, fix attempts, token usage
- [x] **Budgets**: add max tokens per PR on top of the Phase 2 file/diff limits
- [x] **Observability**: structured logs, a trace per agent call (prompt, tokens, latency, cost)
- [x] **GitHub Check Run**: show "Reviewly review — 3 issues" in the PR checks tab
- [x] **Security of the app itself**: secrets in env/secret manager, minimum permissions, rate limiting, never log secrets
- [x] **Deploy**: Docker Compose (api + worker + redis + postgres), all self-hosted on your own machine with smee.io relaying webhooks. Free. Moving to a VM later is the same Compose file
- [x] CI with GitHub Actions: lint + tests + a small eval smoke test on every push

### You'll learn
Queues, idempotency, databases, cost control, observability, deployment, CI/CD.

### Done when
The deployed app reviews PRs on a repo with no laptop involved, and a burst of 10 PRs doesn't break anything.

---

## Phase 8 — Polish and showcase (week 12)

**Goal:** turn a working system into a portfolio piece.

### Tasks
- [ ] Final eval run on the full dataset; put the **real numbers** in the README
  - Scanners-only run done and in the README. Left: a run with an LLM key, `python eval/run_eval.py --agent all --provider gemini`
- [x] Simple dashboard (Streamlit or a static HTML report): recent reviews, findings by type, fix success rate, cost per PR
  - `reviewly dashboard > dashboard.html`: static HTML from the database, no extra service
- [x] Architecture diagram (README)
- [ ] A 2–3 minute demo video: open PR → review → fix PR with green tests
  - Script and sample code ready in `docs/demo-script.md`. Left: record it
- [x] Blog post / write-up: what worked, what didn't, the precision/recall journey (`docs/write-up.md`)
- [x] Write clean issues for "future work" so the repo looks alive

### Done when
A recruiter can understand the project in 60 seconds from the README and see it working in the video.

---

## Stretch goals (after v1)

- Multi-language support (JavaScript/TypeScript with ESLint + Jest)
- Learn from feedback: 👍/👎 reactions on comments feed back into the eval set
- Repo-wide context with code search / embeddings (find callers of a changed function)
- "Explain this finding" chat by replying to a comment
- Compare against an existing review tool on the same eval set

---

## Common mistakes to avoid

1. **Building all agents before measuring any.** Build the eval harness in Phase 3, not at the end.
2. **Making everything an LLM call.** Webhooks, sandboxing, diff parsing and scoring are plain code.
3. **Running untrusted code without limits.** The sandbox must have no network and hard limits.
4. **Commenting on unchanged lines.** Authors hate it, and it ruins precision.
5. **Trusting a fix without baseline tests.** Always run the tests before *and* after.
6. **Committing secrets.** Add `.env` and `*.pem` to `.gitignore` on day one.
7. **No cost limits.** One huge PR can burn your free-tier quota (or paid credit). Limits start in Phase 2.
8. **Hard-coding one LLM provider.** Keep the provider in `.env` so anyone can bring their own key.
