import pathlib
from datetime import datetime, timezone
from typing import Any

import click

from commands import DATA_DIR, cli, eol, load_apps
from commands.electron_index import parse_version


def _load_version_dates() -> dict[str, datetime]:
    """Return {version: release_date} from data/versions.txt."""
    path = DATA_DIR / "versions.txt"
    if not path.exists():
        return {}
    result: dict[str, datetime] = {}
    for line in path.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) == 2:
            try:
                dt = datetime.fromisoformat(parts[1].strip())
            except ValueError:
                continue
            # Every consumer subtracts these from an aware "now".
            result[parts[0].strip()] = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return result


def _relative_age(dt: datetime) -> str:
    now = datetime.now(timezone.utc)
    days = (now - dt).days
    if days < 30:
        return f"{days}d ago"
    if days < 365:
        return f"{days // 30}mo ago"
    years, months = divmod(days // 30, 12)
    return f"{years}y {months}mo ago" if months else f"{years}y ago"


@cli.command("report")
def report() -> None:
    """Generate REPORT.md from data/apps/."""
    apps: list[dict[str, Any]] = load_apps()

    try:
        supported_majors = {s.major for s in eol.supported()}
        click.echo(f"Supported Electron majors: {sorted(supported_majors, reverse=True)}")
    except Exception as exc:
        click.echo(f"Warning: could not read endoflife.date data: {exc}", err=True)
        supported_majors = set()

    version_dates = _load_version_dates()

    rows = [a for a in apps if "electron" in a and not a.get("dead")]
    rows.sort(key=lambda a: a.get("name") or a["id"])

    lines = [
        "# Electron version report",
        "",
        f"Apps with detected Electron version: {len(rows)} / "
        f"{sum(1 for a in apps if not a.get('dead'))} tracked "
        f"({len(apps)} known, {sum(1 for a in apps if a.get('dead'))} out of scope)",
        "",
        "| App | Electron | Age | Method |",
        "| --- | -------- | --- | ------ |",
    ]

    for a in rows:
        name = a.get("name") or a["id"]
        website = a.get("website", "")
        repo = a.get("repository", "")
        app_label = f"[{name}]({website})" if website else name
        if repo:
            app_label += f" [[repo]]({repo})"
        if a.get("unmaintained"):
            app_label += " *(unmaintained)*"
        electron = a.get("electron", "")
        major = (parse_version(electron) or (None,))[0]
        flag = " ⚠️" if supported_majors and major not in supported_majors else ""
        dt = version_dates.get(electron)
        age = _relative_age(dt) if dt else ""
        method = a.get("method", "")
        lines.append(f"| {app_label} | {electron}{flag} | {age} | {method} |")

    report_path = pathlib.Path("REPORT.md")
    report_path.write_text("\n".join(lines) + "\n")
    click.echo(f"Wrote {len(rows)} rows to {report_path}.")
