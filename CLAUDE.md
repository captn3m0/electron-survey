# CLAUDE.md

Measures how far behind Chromium's security fixes the users of Electron apps
are. Each Electron release pins a Chromium; maintainers upgrade by hand.

## Run things

Always `uv run main.py <command>`; never bare Python. Python >= 3.14.

    extract-apps            repos/electron-apps -> data/apps/
    fetch-versions          npm -> data/versions.txt
    process github.com      releases + asset URLs
    process source          src archives, detect from lockfiles
    process which-electron  binary fingerprint (opt-in); --aur likewise
    popularity              popularity signals -> data/apps/*.yml
    cves                    NVD Chrome CVEs -> data/cves.yml
    freshness               staleness + CVEs -> data/freshness.yml
    summary                 site headline figures -> data/summary.yml
    support                 Electron support table + corpus distance
    emudhra                 eMudhra G3 audit; --scan greps binaries for the block
    stats / report

The last five are order-dependent: `freshness` reads `cves.yml`; `summary` and
`support` read `freshness.yml` plus each app's popularity fields. `--app <id>`
(repeatable) restricts `process`/`freshness`; `freshness --app` splices rows in,
so re-run `summary` after. `GITHUB_TOKEN`/`GH_TOKEN` feeds the github.com
processor. `make all` builds `meta/`; `cves` reuses its own NVD cache unless
passed `--refresh`.

## Layout

- `commands/` — one Click subcommand per file, registered in `__init__.py`,
  which also holds `load_apps`, `write_app`, `DATA_DIR`, `APPS_DATA_DIR`.
- `commands/electron_index.py` — not a command: Electron version -> release date
  + bundled Chromium, live-fetch fallback.
- `commands/eol.py` — not a command: endoflife.date support streams (per major:
  EOL date, newest patch, Chromium major). Sole reader of that API — don't
  re-fetch it anywhere else.
- `steps/` — auto-discovered processors; the filename is the `repository` netloc
  it matches (`github.com.py`) unless the module exports `matches(entry)`.
  `AUTO = False` opts out of default runs.
- `meta/`, `zips/`, `src/` — caches, not committed.

## Data

One YAML file per app in `data/apps/<id>.yml`, via `load_apps()`/`write_app()`.
Two download lists coexist: `downloads` (`{url, name, version?, checksum?}`,
written by `github.com`/`static-downloads`, read by `source`) and `packages`
(`{url, format, os, arch?}`, hand-curated). A `packages` URL on github.com earns
the entry a top-level `repository:`.

Committed: `data/versions.txt` (`<version>\t<ISO date>`), `data/cves.yml`
(unpatched Chromium CVE counts keyed by `by_chromium`, `by_chromium_major`,
`by_electron`), `REPORT.md`. Gitignored, regenerated at every publish:
`data/freshness.yml`, `data/summary.yml`.

### Liveness

- `dead: true` — out of scope: discontinued, or not built on Electron. Skipped
  by `process` and `freshness`, excluded from every rollup. Carries `dead_kind`
  (`discontinued` | `not-electron`), `dead_reason`, `dead_source`, `dead_checked`.
- `unmaintained: true` — still shipping, upstream stopped (repo archived, or no
  commit *and* no release in 24 months, or Homebrew disabled it as unmaintained).
  Stays fully tracked and measured; only labelled. Carries `unmaintained_reason`,
  `unmaintained_source`, `unmaintained_checked`.

Both are audit-set with a source URL. An app still cutting releases is never
unmaintained, however old its Electron.

## Conventions

- Per-app YAML: `default_flow_style=False`, `sort_keys=False`, unicode kept;
  always through `write_app()` so writes stay atomic.
- Processors return a partial dict (or `None`); the runner merges it. Never
  mutate `entry`. `repository:` is the canonical "lives on host X" key — adding
  one pulls an entry into the release/source pipeline.
- `we_tried` means which-electron read *every* candidate artefact and still
  found nothing, never "we had a go". Only written when no download failed, so a
  network error re-queues instead of retiring. `stats` shows it as
  `we-exhausted`; a jump means artefacts stopped being fetchable.
- Any processor setting `electron` must return `evidence: {kind, source,
  found_in, signal}` (`kind`: `binary`/`lockfile`/`manifest`/`aur-depends`); the
  site renders it as "How we know", and a version without it looks unsupported.
  `evidence.reconstructed: true` marks records rebuilt by `evidence-backfill`.
  which-electron results are re-read when `we_checked` (latest + cask version +
  artefact URLs) changes; a re-read never lowers `electron`.
- `source` detection order: `package-lock.json` > `yarn.lock` > `pnpm-lock.yaml`
  > `package.json` (range resolved against `versions.txt`).
- `electron` precedence, most confident first: which-electron on a Homebrew cask
  binary (tier 0) > on an AUR `-bin` binary (tier 1) > github `source`
  lockfile/manifest and other tier-2 assets > the `aur-depends` major guess.
  Tiers 0–1 override a version merely inferred, never another fingerprint.
  Per-app `prefer: homebrew|aur|github|source` (+ `prefer_reason`) reorders that;
  `source` stops binaries overriding a lockfile version (an app with no
  version yet still reads binaries first).

## Site

`docs/` is Jekyll + Sakura CSS, published by `.github/workflows/pages.yml` (data
workflows call it via `workflow_call` because their commits carry `[skip ci]`).
`docs/_data` symlinks to `../data`. Per-app pages come from the
**`jekyll-datapage_gen` gem** (`page_gen` in `_config.yml`), which passes the
record in as `page.app` — don't hand-roll a generator plugin. Liquid silently
passes unregistered filters through, so the publish workflow greps a built page
to assert `_plugins/pretty_json.rb` ran. Listings live in
`_includes/applist.html`; `assets/js/table.js` sorts on `data-sort` cells.

## Don't

- Don't run Python directly — always `uv run`.
- Don't hand-edit processor-owned fields (`downloads`, `electron`, `method`,
  `latest`, `src`, `last_commit`, `electron_src_commit`, `emudhra`). Safe by hand:
  `repository`, `repository_path`, `pinned` (keys `extract-apps` must not overwrite), `prefer` (+ `prefer_reason`), `website`, `name`, the liveness fields, the opt-outs (`aur:
  false`, `homebrew: false`) and `homepage_pin: true`.
- Don't commit `zips/` or `src/`; don't compute site-wide aggregates in Liquid —
  add them to `summary.py`.
