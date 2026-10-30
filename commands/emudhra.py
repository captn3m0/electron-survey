"""eMudhra G3 audit: does an app still trust the compromised eMudhra intermediates?

Eight eMudhra intermediates (and their Sectigo cross-signs) had recoverable
private keys (https://emudhra.we-have-a-problem.com/). Chrome blocks them via
CRLSet, which Electron does not consume, so Electron compiled their SPKI hashes
into both Chromium's and Node's verifiers in 42.11.16, 43.8.1, 44.9.1 and 45
(GHSA-jr5w-w6x2-84p9). Older majors got no fix.

Two verdicts, the first preferred:

  * ``binary``  — which-electron found 8/8 blocked hashes in the shipped
                  framework binary (or none), stored per app as ``emudhra:``;
                  trusted until the app's ``electron`` or ``latest`` moves.
  * ``version`` — the app's ``electron`` against the fixed releases above.

    uv run main.py emudhra                       # report only
    uv run main.py emudhra --scan --limit 20     # native-check stale apps first
"""

import collections
import importlib.util
import pathlib
from datetime import datetime, timezone
from typing import Any

import click

from commands import cli, load_apps, write_app
from commands.electron_index import parse_version

ADVISORY = "https://github.com/electron/electron/security/advisories/GHSA-jr5w-w6x2-84p9"
FIXED = {42: (42, 11, 16), 43: (43, 8, 1), 44: (44, 9, 1)}
FIRST_FIXED_MAJOR = 45
LIST = "emudhra-g3"

_STEP = pathlib.Path("steps/which-electron.py")


def version_patched(electron: str) -> bool | None:
    t = parse_version(str(electron).lstrip("v"))
    if not t:
        return None
    if t[0] >= FIRST_FIXED_MAJOR:
        return True
    return t >= FIXED[t[0]] if t[0] in FIXED else False


def native_block(result: dict[str, Any], url: str, app: dict[str, Any]) -> dict[str, Any] | None:
    """The ``emudhra:`` record for one which-electron result, or None if inconclusive."""
    hit = (result.get("blocklists") or {}).get(LIST)
    if not hit:
        return None
    found, of = hit.get("found", 0), hit.get("of", 0)
    if not found and not result.get("version"):
        return None
    status = "blocked" if found == of else "missing" if not found else "partial"
    return {
        "status": status,
        "found": found,
        "of": of,
        "electron": str(result.get("version") or "").lstrip("v") or None,
        "source": url,
        "found_in": url.rsplit("/", 1)[-1],
        "checked": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "checked_for": _checked_for(app),
    }


def verdict(app: dict[str, Any]) -> tuple[str, str] | None:
    """(``patched``|``exposed``, ``binary``|``version``) for an app, or None."""
    electron = app.get("electron")
    if not electron:
        return None
    native = app.get("emudhra") or {}
    if native.get("checked_for") == _checked_for(app) and native.get("status") in ("blocked", "missing"):
        return ("patched" if native["status"] == "blocked" else "exposed", "binary")
    ok = version_patched(electron)
    if ok is None:
        return None
    return ("patched" if ok else "exposed", "version")


def _checked_for(app: dict[str, Any]) -> str:
    return f"{str(app.get('electron', '')).lstrip('v')}@{app.get('latest') or ''}"


def _load_step() -> Any:
    spec = importlib.util.spec_from_file_location("step_which_electron", _STEP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scan(step: Any, app: dict[str, Any]) -> dict[str, Any] | None:
    for _tier, url in step._candidate_urls(app):
        try:
            path = step._download(url)
        except step.NotAnArtefact:
            continue
        if path is None:
            continue
        try:
            result = step._run_which_electron(path)
        finally:
            path.unlink(missing_ok=True)
        block = native_block(result or {}, url, app)
        if block:
            return block
    return None


@cli.command("emudhra")
@click.option("--scan", is_flag=True, help="Native-check apps whose binary wasn't scanned at their current version.")
@click.option("--app", "app_ids", multiple=True, help="Restrict to these app id(s).")
@click.option("--featured", is_flag=True, help="Limit to apps flagged homepage: true.")
@click.option("--limit", default=0, help="Scan at most this many apps (0 = no limit).")
@click.option("--force", is_flag=True, help="Re-scan even when the stored result is current.")
def emudhra(scan: bool, app_ids: tuple[str, ...], featured: bool, limit: int, force: bool) -> None:
    """Audit apps for the compromised eMudhra G3 intermediates."""
    apps = [a for a in load_apps() if not a.get("dead") and a.get("electron")]
    if app_ids:
        apps = [a for a in apps if a["id"] in set(app_ids)]
    if featured:
        apps = [a for a in apps if a.get("homepage")]

    if scan:
        step = _load_step()
        queue = [
            a for a in apps
            if step._candidate_urls(a)
            and (force or (a.get("emudhra") or {}).get("checked_for") != _checked_for(a))
        ]
        queue.sort(key=lambda a: max(a.get("brew_installs") or 0, a.get("aur_votes") or 0), reverse=True)
        for app in queue[:limit] if limit else queue:
            if step._past_deadline():
                click.echo("deadline reached; leaving the rest for the next run")
                break
            block = _scan(step, app)
            if not block:
                click.echo(f"{app['id']}: inconclusive")
                continue
            app["emudhra"] = block
            write_app(app)
            click.echo(f"{app['id']}: {block['status']} ({block['found']}/{block['of']}) "
                       f"in Electron {block['electron']} from {block['found_in']}")

    counts: collections.Counter[tuple[str, str]] = collections.Counter()
    exposed: list[tuple[int, str, str, str]] = []
    for app in apps:
        v = verdict(app)
        if not v:
            continue
        counts[v] += 1
        if v[0] == "exposed":
            reach = max(app.get("brew_installs") or 0, app.get("aur_votes") or 0)
            exposed.append((reach, app["id"], str(app["electron"]), v[1]))

    total = sum(counts.values())
    bad = sum(n for (s, _), n in counts.items() if s == "exposed")
    click.echo(f"\neMudhra G3 ({ADVISORY})")
    click.echo(f"  exposed: {bad}/{total}  "
               f"(binary {counts['exposed', 'binary']}, version {counts['exposed', 'version']})")
    click.echo(f"  patched: {total - bad}/{total}  "
               f"(binary {counts['patched', 'binary']}, version {counts['patched', 'version']})")
    for _reach, app_id, electron, how in sorted(exposed, reverse=True)[:15]:
        click.echo(f"    {app_id:<32} {electron:<10} {how}")
