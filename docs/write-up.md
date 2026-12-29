# Building Reviewly: what worked, what didn't

Reviewly is a GitHub App that reviews pull requests with several focused AI agents, then tries to
prove its own suggestions: a fix is opened as a PR only after the repo's tests pass in a sandbox.
This is the story of building it in eight phases, with the numbers measured so far.

## The idea

Most AI review bots leave comments and stop there. Two questions stay open: is the comment right,
and does the suggested fix work? Reviewly tries to answer both with evidence. An eval harness
scores the reviewers on known bugs, and a Docker sandbox runs the tests on every fix.

## What worked

**Plain code around a small LLM step.** The LLM reads a diff and returns findings as JSON.
Everything else is ordinary Python: webhook checks, diff parsing, routing files to agents,
removing duplicates, ranking, and deciding where a comment goes. Every item the LLM returns is
validated, and errors are sent back once. If the LLM is down, the scanner findings still go out.

**Building the eval before the second agent.** The harness came in phase 3, with one agent to
measure. Its first run paid for itself: four of the five findings were Bandit complaining about
`assert` in test code. Turning that check off cut false alarms from 5 to 1 without losing a bug.

**Making "verified" a rule in code, not a request in a prompt.** The Fixer can't edit tests, and
it doesn't decide whether it succeeded. Plain code runs the tests before and after, and ships only
if nothing that passed now fails. The test-writing agent has a harder bar: its tests must pass,
raise coverage of the changed lines, and fail on a deliberately broken copy of the code.

**Treating the PR as untrusted.** PR code runs with no network, a non-root user, a read-only
filesystem, and CPU, memory and time limits. Repo settings are read from the base branch, so a PR
can't switch off its own review.

## What didn't

**Scanners alone found none of the bugs.** The dataset holds 7 labeled bugs. Semgrep, Bandit
and gitleaks together caught 0 of 7. The real security bugs are logic flaws, such as `match()` where `fullmatch()` was
needed, not known-bad patterns. This is why there is an LLM step, and it is a useful baseline.

**A security tool failed silently.** The Docker image pinned a gitleaks version without the `dir`
command Reviewly uses. gitleaks printed an error, Reviewly read "no output" as "no secrets", and
secret scanning did nothing. The unit tests passed, because they only covered the parser. It
surfaced in phase 8, when the pinned version was run for real. Now empty output counts as a
failure. The lesson: a check that can't run must never look like a check that passed.

**The dataset is small.** With 7 bugs, one more catch moves recall by 14 points. The performance
and style cases are also synthetic. The numbers show a trend, not a verdict.

## The precision and recall journey

| Step | Bugs caught | True / all findings |
|---|---|---|
| Phase 3: scanners only, first run (4 bugs) | 0/4 | 0/5 |
| Phase 3: Bandit's `assert` check off | 0/4 | 0/1 |
| Phase 8: all three scanners, full dataset (7 bugs) | 0/7 | 0/1 |
| With an LLM | not measured yet | not measured yet |

Semgrep ran only in the last scanner run; the earlier ones used the others. Every run is saved in
[`eval/results/`](../eval/results/report.md) with the commit that produced it. The LLM row needs a
run with an API key:

```bash
python eval/run_eval.py --agent all --provider gemini
```

## What I'd do differently

- Run the real container image earlier. Fakes made the tests fast, but hid the gitleaks problem.
- Collect real performance and style bugs from the start instead of writing small ones by hand.
- Score the Fixer and the test-writing agent in the eval too, not only the reviewers.
