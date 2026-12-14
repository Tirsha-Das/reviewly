# Eval dataset

Each folder is one case: a fake pull request built from a real commit, with its bug labeled.

```
<case-id>/
  case.json   source, fix commit URL and labeled bugs (empty list = clean case)
  before/     the PR's base: the files as they were before the PR
  after/      the PR's head: the files as the PR leaves them
```

`eval/run_eval.py` diffs `before/` against `after/` to make GitHub-style patches, so only
the lines that differ count as "added by the PR", just like a real review.

## How the cases were built

Bug cases come from real security fixes (CVE/GHSA advisories, the same source CVEfixes
uses) in open-source Python projects. The fake PR is the fix **reversed**: `before/` is
the fixed code and `after/` the vulnerable code from the fix commit's parent, so the PR
"introduces" the bug. Only source files are kept; the fix's tests are left out.

The clean case is an ordinary commit, applied forwards, with no security issue. Any
finding on it is a false alarm.

The `synthetic-*` cases are small hand-written PRs for the Performance and Style agents,
until real performance and refactoring commits are added. Each bug names the `agent` whose
job it is to catch it (`security` if left out); `--agent performance` scores only the
performance bugs, and `--agent all` scores every bug.

| Case | Bug | Source |
|---|---|---|
| `starlette-cors-origin-regex` | CORS regex checked with `match()`, so `https://good.com.evil.com` passes | [encode/starlette#801](https://github.com/encode/starlette/commit/20973f2ed31f4fe7faca988f8590fe3eaf70541e) |
| `starlette-staticfiles-path-traversal` | `commonprefix()` lets `/static_evil` escape `/static` | [CVE-2023-29159](https://github.com/encode/starlette/commit/1797de464124b090f10cf570441e8292936d63e3) |
| `requests-proxy-auth-leak` | `Proxy-Authorization` re-added on HTTPS redirects and leaked to the destination | [CVE-2023-32681](https://github.com/psf/requests/commit/74ea7cf7a6a27a4eeb2ae24e162bcc942a6706d5) |
| `pyjwt-hmac-key-confusion` | HMAC accepts some public keys as secrets (algorithm confusion) | [CVE-2022-29217](https://github.com/jpadilla/pyjwt/commit/9c528670c455b8d948aff95ed50e22940d1ad3fc) |
| `requests-redirect-history-clean` | none (clean) | [psf/requests#7328](https://github.com/psf/requests/commit/ef439eb779c1eba7cbdeeeb302b11e1e061b4b7d) |
| `synthetic-orders-n-plus-one` | performance: a query per order in a loop, and `requests.get` inside an `async def` | synthetic |
| `synthetic-duplicated-validation` | style: `change_email` re-implements `clean_email` with a vague variable name | synthetic |

The copied files keep their projects' licenses (Starlette: BSD-3-Clause, Requests:
Apache-2.0, PyJWT: MIT).

## Adding a case

No code change is needed:

1. Pick a fix commit. Copy each changed source file at the fix commit into `before/` and
   at its parent into `after/`, keeping the repo paths.
2. Write `case.json`:
   ```json
   {"source": "CVE-XXXX-YYYY: one line on the bug",
    "fix_commit": "https://github.com/owner/repo/commit/<sha>",
    "bugs": [{"file": "pkg/module.py", "line_start": 10, "line_end": 12,
              "category": "path-traversal", "agent": "security"}]}
   ```
   Lines are numbered in the `after/` file and must include at least one changed line
   (`tests/test_eval.py` checks this).
3. Run `python eval/run_eval.py`.
