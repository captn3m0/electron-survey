"""Print Electron's support status and how far the tracked corpus sits behind it.

Answers two questions from endoflife.date: what is the newest release on each
still-supported major line, and how many of the apps we track are on one.
Reads ``data/freshness.yml`` when it exists (run ``freshness`` first); without
it, only the upstream support table is printed.
"""

import collections
from datetime import datetime, timezone

import click
import yaml

from commands import DATA_DIR, cli, eol


def _fmt_days(days: int | None) -> str:
    if days is None:
        return "—"
    return f"in {days}d" if days >= 0 else f"{-days}d ago"


@cli.command("support")
@click.option("--all", "show_all", is_flag=True, help="Include end-of-life majors, not just supported ones.")
def support(show_all: bool) -> None:
    """Show supported Electron versions and the corpus's distance from them."""
    streams = eol.streams()
    if not streams:
        raise click.ClickException("no endoflife.date data (run `make meta/eol-electron.json`)")

    current = eol.current()
    today = datetime.now(timezone.utc).date()

    fresh: dict[str, dict] = {}
    path = DATA_DIR / "freshness.yml"
    if path.exists():
        fresh = yaml.safe_load(path.read_text()) or {}
    on_major = collections.Counter(r["major"] for r in fresh.values() if r.get("major"))

    click.echo(
        f"Current stream: Electron {current.major} — latest {current.latest} "
        f"({current.latest_on}), Chromium M{current.chromium_major}, "
        f"EOL {current.eol_on} ({_fmt_days(eol.days_until_eol(current.major, today))})"
    )
    click.echo()
    click.echo(
        f"{'major':>5}  {'latest':<10} {'latest on':<11} {'chromium':<9} "
        f"{'eol':<11} {'remaining':<10} {'apps':>5}"
    )
    for s in streams:
        if s.is_eol and not show_all:
            continue
        click.echo(
            f"{s.major:>5}  {s.latest or '—':<10} {str(s.latest_on or '—'):<11} "
            f"M{s.chromium_major or '?':<8} {str(s.eol_on or '—'):<11} "
            f"{_fmt_days(eol.days_until_eol(s.major, today)):<10} {on_major.get(s.major, 0):>5}"
        )

    if not fresh:
        click.echo("\n(no data/freshness.yml — run `uv run main.py freshness` for corpus figures)")
        return

    supported_majors = {s.major for s in eol.supported()}
    on_supported = sum(n for m, n in on_major.items() if m in supported_majors)
    on_current = on_major.get(current.major, 0)
    behind = sorted(r["majors_behind"] for r in fresh.values() if r.get("majors_behind") is not None)
    stream_lag = sorted(
        r["stream_days_behind"] for r in fresh.values() if r.get("stream_days_behind") is not None
    )
    median_behind = behind[len(behind) // 2] if behind else 0
    median_stream = stream_lag[len(stream_lag) // 2] if stream_lag else 0
    total = len(fresh)

    click.echo()
    click.echo(f"Tracked apps with a resolved version: {total}")
    click.echo(f"  on a supported major:  {on_supported} ({100 * on_supported // total}%)")
    click.echo(f"  on the current major:  {on_current} ({100 * on_current // total}%)")
    click.echo(f"  median majors behind {current.major}: {median_behind}")
    click.echo(f"  median lag to the newest patch in their own major: {median_stream}d")
