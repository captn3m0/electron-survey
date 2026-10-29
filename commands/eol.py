"""endoflife.date access for Electron: one support stream per major line.

The cache is ``meta/eol-electron.json`` (built by ``make all`` from
https://endoflife.date/api/v1/products/electron/), with a live fetch fallback
so callers outside CI still work. Where ``commands.electron_index`` answers
"what Chromium does this Electron carry", this answers "is this major still
getting fixes, and what is the newest release in its line".
"""

import functools
import json
import pathlib
from datetime import date, datetime, timezone
from typing import NamedTuple

_FILE = pathlib.Path("meta") / "eol-electron.json"
_URL = "https://endoflife.date/api/v1/products/electron/"


class Stream(NamedTuple):
    """One Electron major line and its support window."""

    major: int
    released: date | None
    eol_on: date | None
    is_eol: bool
    latest: str | None
    latest_on: date | None
    chromium_major: int | None


def _as_date(raw: object) -> date | None:
    try:
        return date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError):
        return None


def _chromium_major(custom: dict | None) -> int | None:
    raw = (custom or {}).get("chromeVersion")
    try:
        return int(str(raw).lstrip("Mm").split(".")[0])
    except (TypeError, ValueError):
        return None


def _load_raw() -> list[dict]:
    if _FILE.exists():
        data = json.loads(_FILE.read_text())
    else:
        import urllib.request

        with urllib.request.urlopen(_URL) as resp:
            data = json.loads(resp.read())
    return data["result"]["releases"]


@functools.cache
def streams() -> list[Stream]:
    """Every Electron major line endoflife.date knows about, newest first."""
    out: list[Stream] = []
    for rec in _load_raw():
        try:
            major = int(rec["name"])
        except (KeyError, ValueError):
            continue
        latest = rec.get("latest") or {}
        out.append(
            Stream(
                major=major,
                released=_as_date(rec.get("releaseDate")),
                eol_on=_as_date(rec.get("eolFrom")),
                is_eol=bool(rec.get("isEol")),
                latest=latest.get("name"),
                latest_on=_as_date(latest.get("date")),
                chromium_major=_chromium_major(rec.get("custom")),
            )
        )
    out.sort(key=lambda s: s.major, reverse=True)
    return out


@functools.cache
def by_major() -> dict[int, Stream]:
    return {s.major: s for s in streams()}


def supported() -> list[Stream]:
    """Streams still receiving fixes, newest first."""
    return [s for s in streams() if not s.is_eol]


def current() -> Stream | None:
    """Newest supported stream — the line a maintainer should be tracking."""
    live = supported()
    return live[0] if live else (streams()[0] if streams() else None)


def latest_version() -> str | None:
    """Newest Electron release on the newest supported stream."""
    stream = current()
    return stream.latest if stream else None


def supported_versions() -> set[str]:
    """The newest release of every non-EOL stream."""
    return {s.latest for s in supported() if s.latest}


def days_until_eol(major: int, today: date | None = None) -> int | None:
    """Days until this major goes end-of-life; negative once it has."""
    stream = by_major().get(major)
    if not stream or not stream.eol_on:
        return None
    return (stream.eol_on - (today or datetime.now(timezone.utc).date())).days
