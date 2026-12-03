"""Processor for GitHub repositories.

Calls the GitHub Releases API to discover the latest stable release,
its tag, a zip archive URL, and any attached release assets (with
checksums resolved where available).
"""

import datetime
import logging
import os
import re
import time
from typing import Any
from urllib.parse import quote, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)

# Runs first: sets repository-derived src / downloads / latest that later
# processors depend on.
ORDER = 10

# Longest we'll pause for a rate-limit reset before giving up on the call.
_MAX_RATELIMIT_WAIT = int(os.environ.get("GITHUB_MAX_WAIT", "120"))


class RateLimited(RuntimeError):
    """Raised when the GitHub rate limit can't clear within _MAX_RATELIMIT_WAIT."""


_SESSION = requests.Session()
_SESSION.headers.update(
    {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
)
if token := os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
    _SESSION.headers["Authorization"] = f"Bearer {token}"

# Retry transient network / server errors with exponential backoff, honouring
# any Retry-After header the API sends.
_SESSION.mount(
    "https://",
    HTTPAdapter(
        max_retries=Retry(
            total=4,
            backoff_factor=1.0,
            status_forcelist=(500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
            respect_retry_after_header=True,
        )
    ),
)


def _get(url: str, timeout: int = 15) -> requests.Response:
    """GET *url*, transparently waiting out primary/secondary rate limits.

    On a 403/429 whose headers indicate a rate limit, sleep until the reset
    (capped at _MAX_RATELIMIT_WAIT) and retry once; raise RateLimited if the
    wait would be longer than the cap.
    """
    for attempt in range(2):
        resp = _SESSION.get(url, timeout=timeout)
        if resp.status_code not in (403, 429):
            return resp
        remaining = resp.headers.get("X-RateLimit-Remaining")
        retry_after = resp.headers.get("Retry-After")
        if retry_after is not None:
            wait = int(retry_after)
        elif remaining == "0" and resp.headers.get("X-RateLimit-Reset"):
            wait = int(resp.headers["X-RateLimit-Reset"]) - int(time.time())
        else:
            return resp  # a genuine 403 (e.g. private repo), not a rate limit
        if attempt == 0 and 0 < wait <= _MAX_RATELIMIT_WAIT:
            log.warning("GitHub rate limited on %s; sleeping %ds", url, wait)
            time.sleep(wait + 1)
            continue
        raise RateLimited(f"GitHub rate limit; resets in {wait}s")
    return resp


def _parse_owner_repo(url: str) -> tuple[str, str] | None:
    """Return (owner, repo) from a GitHub URL, or None if not a GitHub URL."""
    parsed = urlparse(url.rstrip("/"))
    if parsed.netloc.removeprefix("www.") != "github.com":
        return None
    parts = parsed.path.strip("/").split("/")
    if len(parts) < 2:
        return None
    owner = parts[0]
    repo = parts[1].removesuffix(".git")
    return owner, repo


def _parse_checksums(text: str) -> dict[str, str]:
    """Parse a checksum file into {filename: hash}.

    Handles the common ``<hash>  <filename>`` and ``<hash>  *<filename>``
    formats produced by sha256sum / md5sum.
    """
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2:
            checksum, filename = parts
            result[filename.lstrip("*")] = checksum
    return result


ARCHIVED_REASON = "repository archived upstream"


def _archive_status(entry: dict[str, Any], repo_meta: dict[str, Any], repo_url: str) -> dict[str, Any]:
    """Label an archived repo unmaintained, keeping any hand-set liveness fields."""
    if repo_meta.get("archived") and not entry.get("unmaintained"):
        return {
            "unmaintained": True,
            "unmaintained_reason": ARCHIVED_REASON,
            "unmaintained_source": repo_url,
            "unmaintained_checked": datetime.date.today().isoformat(),
        }
    return {}


def process(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Fetch repo metadata and the latest stable GitHub release for *entry*.

    Returns a dict with:
      last_commit – ISO date the repo was last pushed to (from repo metadata)
      latest    – the tag name of the latest stable release
      src  – zip archive URL for that tag (or, absent any stable release, for
              the current default branch — see below)
      downloads – list of release assets, each with name, url, and optionally
                  checksum

    Returns None if the entry has no GitHub repository or the repo itself
    can't be found (renamed/deleted). A repo with zero stable releases still
    yields ``last_commit`` and a ``src`` pointed at its default branch, so the
    source processor has something to search even without a tagged release.
    """
    repo_url: str = entry.get("repository", "")
    parsed = _parse_owner_repo(repo_url)
    if parsed is None:
        return None

    owner, repo = parsed

    try:
        meta_resp = _get(f"https://api.github.com/repos/{owner}/{repo}")
    except RateLimited as exc:
        log.warning("[%s] %s — skipping this run", entry["id"], exc)
        return None
    if meta_resp.status_code == 404:
        return None
    meta_resp.raise_for_status()
    repo_meta: dict[str, Any] = meta_resp.json()

    result: dict[str, Any] = _archive_status(entry, repo_meta, repo_url)
    if pushed_at := repo_meta.get("pushed_at"):
        result["last_commit"] = pushed_at[:10]
    default_branch: str = repo_meta.get("default_branch") or "main"
    if subdir := entry.get("repository_path"):
        # Monorepo: date the app by the last commit touching its own directory.
        try:
            cr = _get(f"https://api.github.com/repos/{owner}/{repo}/commits?path={quote(subdir)}&per_page=1")
        except RateLimited as exc:
            log.warning("[%s] %s — skipping this run", entry["id"], exc)
            return result or None
        if cr.ok and cr.json():
            result["last_commit"] = cr.json()[0]["commit"]["committer"]["date"][:10]
    release: dict[str, Any] | None = None
    if subdir:
        # Monorepo: /releases/latest may belong to another app, so scan recent
        # releases for the newest stable tag naming this app's directory.
        try:
            lr = _get(f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=50")
        except RateLimited as exc:
            log.warning("[%s] %s — skipping release lookup this run", entry["id"], exc)
            return result or None
        base = subdir.rsplit("/", 1)[-1]
        if lr.ok:
            release = next(
                (r for r in lr.json() if not r["draft"] and not r["prerelease"] and base in r["tag_name"]),
                None,
            )
        if release is None:
            # No release of its own; track the branch.
            result["src"] = f"https://github.com/{owner}/{repo}/archive/refs/heads/{default_branch}.zip"
            return result
    else:
        try:
            resp = _get(f"https://api.github.com/repos/{owner}/{repo}/releases/latest")
        except RateLimited as exc:
            # Skip the release lookup for now rather than erroring the whole run;
            # the next scheduled run picks it up once the limit resets. Still
            # return what repo metadata we already have.
            log.warning("[%s] %s — skipping release lookup this run", entry["id"], exc)
            return result or None
        if resp.status_code == 404:
            # No stable release published: fall back to the default branch's
            # current source so the source processor still has a lockfile to
            # search (e.g. Cider, whose electron fork pin only lives on `main`,
            # not in any tagged release — it has none).
            result["src"] = f"https://github.com/{owner}/{repo}/archive/refs/heads/{default_branch}.zip"
            return result
        resp.raise_for_status()
        release = resp.json()
    tag: str = release["tag_name"]

    # Build the asset list before resolving checksums
    assets: list[dict[str, Any]] = release.get("assets", [])
    downloads: list[dict[str, Any]] = [
        {"name": a["name"], "url": a["browser_download_url"]} for a in assets
    ]

    # Find and parse any checksum files attached to the release. Checksums are a
    # nice-to-have, so a rate limit here just skips them — the release data above
    # is still returned.
    checksum_map: dict[str, str] = {}
    for asset in assets:
        if re.search(r"sha(256|512|1|sums)|checksum|md5", asset["name"], re.IGNORECASE):
            try:
                cr = _get(asset["browser_download_url"])
            except RateLimited:
                break
            if cr.ok:
                checksum_map.update(_parse_checksums(cr.text))

    # Attach resolved checksums to matching download entries
    if checksum_map:
        for dl in downloads:
            if dl["name"] in checksum_map:
                dl["checksum"] = checksum_map[dl["name"]]

    result["latest"] = tag
    result["src"] = f"https://github.com/{owner}/{repo}/archive/refs/tags/{tag}.zip"
    if downloads:
        result["downloads"] = downloads

    return result
