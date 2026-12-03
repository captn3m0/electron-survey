"""Compute per-app Electron freshness and write data/freshness.yml.

For every app with a detected ``electron`` version, record how stale that
Electron (and therefore Chromium) is, from three sources: ``data/versions.txt``
(every stable release + its date), ``commands.eol`` (endoflife.date support
windows per major line) and ``commands.electron_index`` (the Chromium build
each release bundles).

Output row, consumed by the docs/ site (data/ is symlinked to docs/_data):

    <id>:
      electron: "37.6.0"
      major: 37
      age_label: "6mo ago"          # age of that exact release
      age_days: 187                 # same, as a sortable number
      eol: true
      eol_on: '2026-01-13'          # when this major stopped getting fixes
      eol_in_days: -227             # days until that; negative once past
      majors_behind: 6              # newest supported major − this major
      latest_in_major: "37.10.3"    # newest patch in the same major line
      latest_in_major_on: '2025-11-26'
      patches_behind: 4             # newer stable releases in that major line
      stream_days_behind: 258       # age gap to that newest patch — the part
                                    # of the lag a patch bump alone would close
      status: red                   # green=supported, orange=recently EOL, red=old
      chromium: "128.0.6613.186"    # Chromium this Electron bundles
      chromium_major: 128
      chromium_majors_behind: 6
      chromium_days_behind: 412     # days since a newer Chromium major reached
                                    # stable Electron — the exposure window
      cves_critical: 155            # Chromium CVEs of each severity fixed in a
      cves_high: 929                # build newer than this one, i.e. still open
      cves_total: 1882              # in what this app ships
      emudhra: exposed              # eMudhra G3 block: patched | exposed
      emudhra_how: version          # binary (native scan) | version

``chromium_days_behind`` is the headline number: from the day stable Electron
first shipped Chromium *major + 1*, every security fix that landed only in that
newer major is one this app cannot receive as a patch. ``stream_days_behind``
is the cheap half of it — how much of the gap the app could close without ever
leaving its own major line.
"""

import collections
from datetime import datetime, timezone

import click
import yaml

from commands import DATA_DIR, cli, load_apps
from commands import cves as cve_data
from commands import emudhra
from commands import electron_index, eol
from commands.electron_index import parse_version as _parse_ver
from commands.report import _load_version_dates, _relative_age

# A major EOL more recently than this many months is "orange"; older is "red".
_ORANGE_MONTHS = 6


@cli.command("freshness")
@click.option("--app", "app_ids", multiple=True, help="Recompute only these app id(s), splicing the fresh row(s) into the existing data/freshness.yml and leaving every other row (and its now-relative age_days) untouched.")
def freshness(app_ids: tuple[str, ...]) -> None:
    """Compute Electron staleness per app -> data/freshness.yml."""
    dates = _load_version_dates()  # {version: datetime}
    by_major: dict[int, list[tuple[int, ...]]] = collections.defaultdict(list)
    for v in dates:
        t = _parse_ver(v)
        if t:
            by_major[t[0]].append(t)

    streams = eol.by_major()
    current_stream = eol.current()
    current_major = current_stream.major if current_stream else max(by_major, default=0)

    try:
        current_chromium = electron_index.current_chromium_major()
    except Exception as exc:  # index missing and the live fetch failed
        click.echo(f"warning: no Electron release index, skipping Chromium fields: {exc}", err=True)
        current_chromium = 0

    # Unpatched Chromium CVE counts, keyed by the exact bundled build. Absent
    # until `uv run main.py cves` has run at least once.
    cve_by_chromium = cve_data.load_by_chromium()
    if not cve_by_chromium:
        click.echo("warning: data/cves.yml missing; CVE counts omitted (run `main.py cves`)", err=True)

    now = datetime.now(timezone.utc)
    today = now.date()
    wanted = set(app_ids)
    retired: set[str] = set()
    out: dict[str, dict] = {}
    for app in load_apps():
        if wanted and app["id"] not in wanted:
            continue
        if app.get("dead"):
            retired.add(app["id"])
            continue
        raw = app.get("electron")
        if not raw:
            continue
        t = _parse_ver(str(raw))
        if not t:
            continue
        major = t[0]
        stream = streams.get(major)
        # endoflife.date has no stream for 1.x; an unknown older major is EOL, not supported.
        is_eol = bool(stream.is_eol) if stream else major < current_major

        latest_in_major = stream.latest if stream else None
        if not latest_in_major and by_major.get(major):
            latest_in_major = ".".join(map(str, max(by_major[major])))
        patches_behind = sum(1 for o in by_major.get(major, []) if o > t)

        eol_on = stream.eol_on.isoformat() if stream and stream.eol_on else None
        eol_in_days = (stream.eol_on - today).days if stream and stream.eol_on else None

        if not is_eol:
            status = "green"
        else:
            months = -eol_in_days / 30 if eol_in_days is not None else None
            status = "orange" if months is not None and months < _ORANGE_MONTHS else "red"

        chromium = electron_index.chromium_for(str(raw)) if current_chromium else None
        chromium_major = (_parse_ver(chromium) or [None])[0] if chromium else None
        chromium_days_behind = None
        if chromium_major is not None:
            since = electron_index.superseded_on(chromium_major)
            chromium_days_behind = max((now - since).days, 0) if since else 0

        dt = dates.get(str(raw))
        latest_on = stream.latest_on if stream else None
        stream_days_behind = (
            max((latest_on - dt.date()).days, 0) if latest_on and dt else None
        )
        emudhra_status, emudhra_how = emudhra.verdict(app) or (None, None)
        out[app["id"]] = {
            "electron": str(raw),
            "major": major,
            "age_label": _relative_age(dt) if dt else None,
            "age_days": (now - dt).days if dt else None,
            "eol": is_eol,
            "eol_on": eol_on,
            "eol_in_days": eol_in_days,
            "majors_behind": max(current_major - major, 0),
            "latest_in_major": latest_in_major,
            "latest_in_major_on": latest_on.isoformat() if latest_on else None,
            "patches_behind": patches_behind,
            "stream_days_behind": stream_days_behind,
            "status": status,
            "chromium": chromium,
            "chromium_major": chromium_major,
            "chromium_majors_behind": (
                max(current_chromium - chromium_major, 0) if chromium_major is not None else None
            ),
            "chromium_days_behind": chromium_days_behind,
            "cves_critical": (cve_by_chromium.get(chromium) or {}).get("critical") if chromium else None,
            "cves_high": (cve_by_chromium.get(chromium) or {}).get("high") if chromium else None,
            "cves_total": (cve_by_chromium.get(chromium) or {}).get("total") if chromium else None,
            "emudhra": emudhra_status,
            "emudhra_how": emudhra_how,
        }

    path = DATA_DIR / "freshness.yml"

    if wanted:
        # Splice the recomputed row(s) into the existing file, preserving order
        # and every other app's row verbatim (so a single-app update doesn't
        # re-date the whole corpus). Keys already present keep their position.
        existing: dict[str, dict] = yaml.safe_load(path.read_text()) if path.exists() else {}
        for app_id, row in out.items():
            existing[app_id] = row
        for app_id in retired:
            existing.pop(app_id, None)
        path.write_text(yaml.dump(existing, default_flow_style=False, allow_unicode=True, sort_keys=False))
        missing = sorted(wanted - out.keys() - retired)
        if retired:
            click.echo(f"dropped {len(retired)} row(s) for dead app(s): {', '.join(sorted(retired))}")
        if missing:
            click.echo(f"warning: no electron version to compute for {', '.join(missing)}; left unchanged", err=True)
        updated = ", ".join(f"{a}={out[a]['electron']} ({out[a]['status']})" for a in sorted(out))
        click.echo(f"Updated {len(out)}/{len(wanted)} app(s) in {path}: {updated or '(none)'}")
        return

    path.write_text(yaml.dump(out, default_flow_style=False, allow_unicode=True, sort_keys=False))
    c = collections.Counter(v["status"] for v in out.values())
    lags = sorted(v["chromium_days_behind"] for v in out.values() if v["chromium_days_behind"] is not None)
    median = lags[len(lags) // 2] if lags else 0
    latest = current_stream.latest if current_stream else "?"
    click.echo(f"Wrote {path}: {len(out)} apps  "
               f"green={c['green']} orange={c['orange']} red={c['red']}  "
               f"(current Electron {latest} / Chromium {current_chromium}, "
               f"median {median}d behind)")
