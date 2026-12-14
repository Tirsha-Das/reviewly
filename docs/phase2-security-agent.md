# Phase 2: the Security agent

Phase 1 commented "👋 Reviewly saw N changed files". Phase 2 replaces that with a real
security review: inline comments on the exact lines that introduce a problem, plus one
summary comment.

## How a review runs

```
PR opened / pushed
  │
  ├─ 1. fetch the PR (head commit) and its changed files
  ├─ 2. budget check: too many files or changed lines? post a polite "skipped" comment and stop
  ├─ 3. parse each patch: which lines did this PR add?
  ├─ 4. download the changed files at the head commit into a temp folder
  ├─ 5. static tools: Semgrep, Bandit, gitleaks (each optional, skipped if not installed)
  ├─ 6. LLM: numbered diff + tool hits → keep real hits, drop false alarms, add what they missed
  │       (LLM_PROVIDER=none skips this step; an LLM failure falls back to the tool hits)
  ├─ 7. keep only findings on lines this PR added, most severe first
  └─ 8. post one GitHub review: summary table + inline comments
```

## Setup

```bash
pip install -e ".[dev,tools]"   # adds bandit and semgrep
```

gitleaks is a single Go binary: see https://github.com/gitleaks/gitleaks#installing
(for example `brew install gitleaks`). Without it, secrets are still caught by Bandit
and the LLM, just less reliably.

Pick an LLM in `.env` (see `.env.example`):

| `LLM_PROVIDER` | Key | Default model |
|---|---|---|
| `gemini` | free key from Google AI Studio | `gemini-3.8-flash` |
| `groq` | free key from console.groq.com | `openai/gpt-oss-120b` |
| `ollama` | none (runs locally) | `qwen2.5-coder:7b` |
| `claude` | paid Anthropic API key | `claude-opus-5-5` |
| `none` | none | static tools only |

`LLM_MODEL` and `LLM_BASE_URL` override the defaults; any other OpenAI-compatible
provider works by setting both.

Check the LLM works:

```bash
python scripts/hello_llm.py
```

## Try it without posting

```bash
reviewly review <owner>/<repo> <pr_number> --dry-run
```

This uses the GitHub App credentials from `.env`, so the app must be installed on the repo.
Drop `--dry-run` to post the review.

## Done when

- A PR adding `cursor.execute(f"SELECT * FROM users WHERE id={user_id}")` gets an inline
  "SQL injection" comment.
- A PR adding an AWS key gets a "secret" comment.

The comment text never repeats the secret: gitleaks runs with `--redact`, Bandit's
hardcoded-password text is redacted, and the LLM is told not to quote secrets.
