"""The dashboard: one static HTML page built from the database, with no server to run.

reviewly dashboard > dashboard.html
"""

from datetime import UTC, datetime
from html import escape

from sqlalchemy import RowMapping

from reviewly.db import Stats
from reviewly.findings import SEVERITY_ORDER

STYLE = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#191919);--ink:light-dark(#191919,#efefef);
--soft:light-dark(#666,#9c9c9c);--line:light-dark(#e2e2e2,#333);--bar:light-dark(#257de0,#338ced)}
*{box-sizing:border-box}
body{margin:0 auto;max-width:1100px;padding:32px 16px;background:var(--bg);color:var(--ink);
font:16px/1.5 system-ui,sans-serif}
h1{font-size:32px;margin:0}h2{font-size:20px;margin:36px 0 8px}
.soft{color:var(--soft)}
.tiles,.charts{display:grid;gap:16px 32px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.tiles{margin-top:24px}.charts{grid-template-columns:repeat(auto-fit,minmax(min(100%,400px),1fr))}
.tiles b{display:block;font-size:32px;line-height:1.2}
.bar{display:grid;grid-template-columns:10em 1fr 3em;gap:10px;align-items:center;padding:4px 0}
.bar span{overflow-wrap:anywhere}.bar i{height:14px;background:var(--bar);border-radius:0 4px 4px 0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
.num{text-align:right;font-variant-numeric:tabular-nums}
"""


def tile(label: str, value: str) -> str:
    """One headline number with its label."""
    return f"<div><b>{escape(value)}</b><span class=soft>{escape(label)}</span></div>"


def success_tile(label: str, succeeded: int, tried: int) -> str:
    """A success rate with its counts, e.g. "75%" over "fixes verified (3 of 4)"."""
    rate = f"{succeeded / tried:.0%}" if tried else "none yet"
    return tile(f"{label} ({succeeded} of {tried})", rate)


def bars(title: str, counts: list[tuple[str, int]]) -> str:
    """A horizontal bar chart: one labeled row per (name, count), longest bar full width."""
    top = max((n for _, n in counts), default=0)
    rows = "".join(
        f"<div class=bar><span>{escape(name)}</span>"
        f'<i style="width:{100 * n / top:.1f}%"></i><span class=num>{n}</span></div>'
        for name, n in counts
    )
    return (
        f"<section><h2>{escape(title)}</h2>{rows or '<p class=soft>No findings yet.</p>'}</section>"
    )


def review_row(r: RowMapping) -> str:
    """One table row of the recent reviews, linked to its pull request."""
    url = f"https://github.com/{r['repo']}/pull/{r['pr_number']}"
    result = "skipped (too big)" if r["skipped_reason"] else str(r["findings"])
    return (
        f"<tr><td>{r['created_at']:%Y-%m-%d %H:%M}</td>"
        f'<td><a href="{escape(url)}">{escape(r["repo"])} #{r["pr_number"]}</a></td>'
        f"<td>{escape(r['head_sha'][:7])}</td><td class=num>{result}</td>"
        f"<td class=num>{r['tokens']:,}</td><td class=num>${r['cost_usd']:.4f}</td>"
        f"<td class=num>{r['duration_ms'] / 1000:.1f} s</td></tr>"
    )


def render(stats: Stats) -> str:
    """The whole page. Repo names and categories are escaped: LLMs and PR authors write them."""
    prs = stats.prs or 1
    tiles = [
        tile("pull requests reviewed", str(stats.prs)),
        tile("findings", str(sum(stats.by_category.values()))),
        success_tile("fixes verified", *stats.attempts.get("fix", (0, 0))),
        success_tile("test PRs verified", *stats.attempts.get("tests", (0, 0))),
        tile("cost per PR", f"${stats.cost_usd / prs:.4f}"),
        tile("tokens per PR", f"{stats.tokens / prs:,.0f}"),
    ]
    by_severity = [(s, stats.by_severity[s]) for s in SEVERITY_ORDER if s in stats.by_severity]
    by_category = sorted(stats.by_category.items(), key=lambda item: (-item[1], item[0]))
    head = "".join(
        f"<th{' class=num' if i > 2 else ''}>{name}</th>"
        for i, name in enumerate(
            ["When (UTC)", "Pull request", "Commit", "Findings", "Tokens", "Cost", "Time"]
        )
    )
    return (
        "<!DOCTYPE html>\n<html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width, initial-scale=1">'
        f"<title>Reviewly dashboard</title><style>{STYLE}</style></head><body>"
        f"<h1>Reviewly dashboard</h1><p class=soft>"
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. "
        "Cost is 0 unless LLM_INPUT_PRICE and LLM_OUTPUT_PRICE are set.</p>"
        f"<div class=tiles>{''.join(tiles)}</div>"
        f"<div class=charts>{bars('Findings by type', by_category)}"
        f"{bars('Findings by severity', by_severity)}</div>"
        f"<h2>Recent reviews</h2><div class=scroll><table><thead><tr>{head}</tr></thead>"
        f"<tbody>{''.join(review_row(r) for r in stats.recent)}</tbody></table></div>"
        "</body></html>\n"
    )
