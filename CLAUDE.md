# Reviewly — project guidelines

Rules for anyone (human or AI) changing this repo. `ROADMAP.md` says *what* to build; this file says *how*.

## Branches and pull requests

- **Never touch `main`.** No commits, pushes, merges, rebases or PRs targeting `main`. The owner promotes `dev` → `main` by hand.
- **`dev` is the integration branch.** Every change starts from the latest `dev` and goes back through a PR into `dev`.
- **One branch per roadmap phase or change**, named `feature/<short-kebab-name>` (e.g. `feature/security-agent`).
- Never push directly to `dev`; always open a PR. Never force-push a shared branch.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`.
- A PR description says what changed, why, and how it was tested.

## Code style

- **Smallest complete change** (ponytail mode): no speculative features, options or abstractions. Reuse what exists before writing new code.
- **Don't repeat code.** Shared logic lives in one place and is imported.
- **Industry standard Python 3.12**: type hints everywhere, `ruff` clean, small focused functions, follow the existing layout (`api/`, `github/`, …).
- **Every function and class has a docstring** saying what it does, plus args/returns when they aren't obvious from the signature. Inline comments explain *why*, not *what*.
- A known limitation gets a comment: `shortcut: <the limit>, <when to upgrade>`.

## Tests and checks

- New logic comes with a `pytest` test. Before opening a PR, `ruff check .` and `pytest` pass.
- Tests never call real GitHub or real LLMs; use fakes (see `tests/conftest.py`).

## Documentation

- `docs/field-guide.html` is the one place that explains the whole project: architecture (as built and planned), how a PR flows through the code, what each function takes and returns, config, tests, known limits and a glossary. Write it so someone new to the project understands it.
- Any change to behaviour, structure, setup or config, and every finished roadmap phase, updates the field guide in the same PR. Also tick the matching `ROADMAP.md` boxes and update `README.md` if usage changed.
- A pure refactor or a fix with no visible change updates only what became untrue.

## Security and cost

- Never commit secrets (`.env`, `*.pem`, API keys). Settings come from environment variables via `reviewly.config`.
- Verify webhook signatures; validate all external input (webhooks, LLM output) at the boundary.
- Keep the project free to run: the LLM provider is chosen in `.env` (bring your own key), and no paid service becomes a requirement.
