"""The database: one row per reviewed commit, with its findings, fix attempts and token usage.

Postgres in production (DATABASE_URL=postgresql+asyncpg://...); the tests use SQLite.
SQLAlchemy Core keeps the SQL plain and the same on both.
"""

from dataclasses import dataclass

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    RowMapping,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    insert,
    select,
)
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from reviewly.findings import Finding
from reviewly.llm import Usage

metadata = MetaData()

reviews = Table(
    "reviews",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("repo", String, nullable=False),
    Column("pr_number", Integer, nullable=False),
    Column("head_sha", String, nullable=False),
    Column("skipped_reason", Text),  # set when the PR was too big to review
    Column("prompt_tokens", Integer, nullable=False),
    Column("completion_tokens", Integer, nullable=False),
    Column("llm_calls", Integer, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    # Idempotency: a commit is reviewed once. A second save of the same commit fails.
    UniqueConstraint("repo", "pr_number", "head_sha"),
)

findings = Table(
    "findings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("review_id", ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False),
    Column("agent", String, nullable=False),
    Column("severity", String, nullable=False),
    Column("category", String, nullable=False),
    Column("file", String, nullable=False),
    Column("line_start", Integer, nullable=False),
    Column("title", Text, nullable=False),
    Column("confidence", Float, nullable=False),
)

fix_attempts = Table(
    "fix_attempts",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("review_id", ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False),
    Column("kind", String, nullable=False),  # "fix" (Fixer) or "tests" (test-coverage agent)
    Column("target", Text, nullable=False),  # the finding's title, or the functions tested
    Column("succeeded", Boolean, nullable=False),
    Column("reason", Text),  # why it failed; empty when it succeeded
)


@dataclass
class Attempt:
    """One Fixer or test-coverage run, as stored in fix_attempts."""

    kind: str
    target: str
    succeeded: bool
    reason: str = ""


@dataclass
class Stats:
    """Totals over every saved review, plus the latest reviews, for the dashboard."""

    prs: int  # distinct pull requests; one PR can have several reviewed commits
    tokens: int
    cost_usd: float
    by_category: dict[str, int]
    by_severity: dict[str, int]
    attempts: dict[str, tuple[int, int]]  # kind ("fix" or "tests") -> (succeeded, tried)
    recent: list[RowMapping]


async def connect(url: str) -> AsyncEngine:
    """An engine for DATABASE_URL, with the tables created if they don't exist yet."""
    engine = create_async_engine(url)
    # shortcut: create_all only adds missing tables; use Alembic migrations once a column changes.
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
    return engine


async def already_reviewed(engine: AsyncEngine, repo: str, pr_number: int, sha: str) -> bool:
    """True if this commit of this PR has a saved review."""
    query = select(reviews.c.id).where(
        reviews.c.repo == repo, reviews.c.pr_number == pr_number, reviews.c.head_sha == sha
    )
    async with engine.connect() as conn:
        return (await conn.execute(query)).first() is not None


async def save_review(
    engine: AsyncEngine,
    repo: str,
    pr_number: int,
    head_sha: str,
    skipped_reason: str | None,
    found: list[Finding],
    attempts: list[Attempt],
    usage: Usage,
    duration_ms: int,
) -> int:
    """Store one review with its findings and attempts in one transaction; return its id."""
    async with engine.begin() as conn:
        result = await conn.execute(
            insert(reviews).values(
                repo=repo,
                pr_number=pr_number,
                head_sha=head_sha,
                skipped_reason=skipped_reason,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                llm_calls=usage.calls,
                cost_usd=usage.cost_usd,
                duration_ms=duration_ms,
            )
        )
        review_id = result.inserted_primary_key[0]
        if found:
            await conn.execute(
                insert(findings),
                [
                    {
                        "review_id": review_id,
                        "agent": f.agent,
                        "severity": f.severity,
                        "category": f.category,
                        "file": f.file,
                        "line_start": f.line_start,
                        "title": f.title,
                        "confidence": f.confidence,
                    }
                    for f in found
                ],
            )
        if attempts:
            await conn.execute(
                insert(fix_attempts),
                [{"review_id": review_id, **vars(a)} for a in attempts],
            )
    return review_id


async def load_stats(engine: AsyncEngine, recent: int = 50) -> Stats:
    """Read the dashboard's numbers; recent is how many of the latest reviews to list."""
    tokens = reviews.c.prompt_tokens + reviews.c.completion_tokens
    found = select(func.count()).where(findings.c.review_id == reviews.c.id).scalar_subquery()
    # An oversized PR was never reviewed, so it doesn't count towards the per-PR averages.
    prs = (
        select(reviews.c.repo, reviews.c.pr_number)
        .where(reviews.c.skipped_reason.is_(None))
        .distinct()
        .subquery()
    )
    a = fix_attempts.c
    async with engine.connect() as conn:

        async def counts(column: Column) -> dict[str, int]:
            """How many findings have each value of one column."""
            query = select(column, func.count()).group_by(column)
            return {value: n for value, n in await conn.execute(query)}

        totals = (await conn.execute(select(func.sum(tokens), func.sum(reviews.c.cost_usd)))).one()
        tried = await conn.execute(
            select(a.kind, func.count().filter(a.succeeded), func.count()).group_by(a.kind)
        )
        latest = await conn.execute(
            select(reviews, tokens.label("tokens"), found.label("findings"))
            .order_by(reviews.c.id.desc())
            .limit(recent)
        )
        return Stats(
            prs=(await conn.execute(select(func.count()).select_from(prs))).scalar_one(),
            tokens=totals[0] or 0,
            cost_usd=totals[1] or 0.0,
            by_category=await counts(findings.c.category),
            by_severity=await counts(findings.c.severity),
            attempts={kind: (ok, n) for kind, ok, n in tried},
            recent=list(latest.mappings()),
        )
