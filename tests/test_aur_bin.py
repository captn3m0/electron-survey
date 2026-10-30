"""Tests for aur-bin: re-resolving -bin URLs once a package ships a new pkgver."""

from tests.steploader import load_step

ab = load_step("aur-bin.py")

SRCINFO = """pkgbase = app-bin
\tpkgver = 2.0.0
\tsource_x86_64 = https://x/App-${pkgver}.deb
pkgname = app-bin
"""


def _meta(monkeypatch, versions):
    monkeypatch.setattr(ab, "_meta_versions", lambda: versions)


def test_matches_refires_only_on_a_new_pkgver(monkeypatch):
    _meta(monkeypatch, {"app-bin": "2.0.0-1"})
    entry = {"id": "a", "aur": ["app-bin"], "aur_downloads": [{"url": "u"}]}
    assert ab.matches(entry)
    assert not ab.matches({**entry, "aur_bin_versions": {"app-bin": "2.0.0-1"}})
    assert ab.matches({**entry, "aur_bin_versions": {"app-bin": "1.0.0-1"}})


def test_matches_stays_quiet_without_meta(monkeypatch):
    _meta(monkeypatch, {})
    assert not ab.matches({"id": "a", "aur": ["app-bin"], "aur_downloads": [{"url": "u"}]})


def test_process_records_versions_and_keys_cache_by_pkgver(monkeypatch, tmp_path):
    _meta(monkeypatch, {"app-bin": "2.0.0-1"})
    monkeypatch.setattr(ab, "CACHE_DIR", tmp_path)
    (tmp_path / "app-bin-2.0.0-1.SRCINFO").write_text(SRCINFO)
    out = ab.process({"id": "a", "aur": ["app-bin"]})
    assert out["aur_bin_versions"] == {"app-bin": "2.0.0-1"}
    assert [d["url"] for d in out["aur_downloads"]] == ["https://x/App-2.0.0.deb"]


def test_process_clears_stale_urls_when_nothing_resolves(monkeypatch, tmp_path):
    _meta(monkeypatch, {"app-bin": "3.0.0-1"})
    monkeypatch.setattr(ab, "CACHE_DIR", tmp_path)
    (tmp_path / "app-bin-3.0.0-1.SRCINFO").write_text("pkgbase = app-bin\n")
    out = ab.process({"id": "a", "aur": ["app-bin"], "aur_downloads": [{"url": "old"}]})
    assert out == {"aur_downloads": [], "aur_bin_versions": {"app-bin": "3.0.0-1"}}


def test_prerelease_channel_packages_are_skipped():
    entry = {"aur": ["code-insiders-bin", "visual-studio-code-insiders-bin", "affine-canary-bin",
                     "visual-studio-code-bin", "tangent-dev-bin"]}
    assert ab._bin_packages(entry) == ["visual-studio-code-bin", "tangent-dev-bin"]
