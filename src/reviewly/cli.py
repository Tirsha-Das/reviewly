"""Command line: review a PR by hand, or print the dashboard.

reviewly review octo/playground 7 --dry-run   # print findings, post nothing
reviewly review octo/playground 7             # post, then try fixes and tests, like the webhook
reviewly dashboard > dashboard.html           # one HTML page of everything in the database
"""

import argparse
import asyncio
import logging

from reviewly import dashboard, db
from reviewly.add_tests import add_tests_for_pr
from reviewly.config import get_settings
from reviewly.fix import fix_pull_request
from reviewly.github.auth import create_app_jwt, get_installation_token, get_repo_installation_id
from reviewly.github.client import GitHubClient, make_http_client
from reviewly.review import Review, format_summary, post_review, review_pull_request


def print_review(review: Review) -> None:
    """Print the skip message, or the summary followed by each inline comment."""
    if review.skipped_reason:
        print(review.skipped_reason)
        return
    print(format_summary(review.findings, review.agents, len(review.comments)))
    for comment in review.comments:
        print(f"\n--- {comment['path']}:{comment['line']}\n{comment['body']}")


async def run_review(repo: str, pr_number: int, dry_run: bool) -> Review:
    """Review one PR as the GitHub App; unless dry_run, post it, then run Fixer and tests."""
    settings = get_settings()
    async with make_http_client(settings.github_api_url) as http:
        app_jwt = create_app_jwt(settings.github_app_id, settings.private_key())
        installation_id = await get_repo_installation_id(http, app_jwt, repo)
        token = await get_installation_token(http, app_jwt, installation_id)
        github = GitHubClient(http, token)
        review = await review_pull_request(github, repo, pr_number, settings)
        if not dry_run:
            await post_review(github, repo, pr_number, review)
            await fix_pull_request(github, token, repo, pr_number, review, settings)
            await add_tests_for_pr(github, token, repo, pr_number, review, settings)
    return review


async def build_dashboard(database_url: str) -> str:
    """The dashboard page for every review saved in this database."""
    engine = await db.connect(database_url)
    try:
        return dashboard.render(await db.load_stats(engine))
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    """Entry point of the `reviewly` command. argv defaults to sys.argv[1:]."""
    parser = argparse.ArgumentParser(prog="reviewly", description="Reviewly code review bot")
    commands = parser.add_subparsers(dest="command", required=True)
    review = commands.add_parser("review", help="review one pull request")
    review.add_argument("repo", help="owner/name, e.g. octo/playground")
    review.add_argument("pr_number", type=int)
    review.add_argument("--dry-run", action="store_true", help="print findings without posting")
    commands.add_parser("dashboard", help="print an HTML page of all saved reviews")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO)
    if args.command == "dashboard":
        print(asyncio.run(build_dashboard(get_settings().database_url)), end="")
        return
    print_review(asyncio.run(run_review(args.repo, args.pr_number, args.dry_run)))
    if not args.dry_run:
        print(f"\nPosted to https://github.com/{args.repo}/pull/{args.pr_number}")


if __name__ == "__main__":
    main()
