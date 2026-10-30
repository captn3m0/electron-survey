"""Tests for the eMudhra G3 audit: version table, native verdicts, step wiring."""

import pathlib

import pytest

from commands import emudhra
from tests.steploader import load_step

we = load_step("which-electron.py")


@pytest.mark.parametrize("electron,ok", [
    ("44.9.1", True), ("44.9.0", False), ("v43.8.1", True), ("43.7.9", False),
    ("42.11.16", True), ("42.11.15", False), ("45.0.0", True), ("41.9.9", False),
    ("garbage", None),
])
def test_version_patched(electron, ok):
    assert emudhra.version_patched(electron) is ok


def _result(found, version="v44.9.0"):
    return {"version": version, "blocklists": {"emudhra-g3": {"found": found, "of": 8}}}


def test_native_block_statuses():
    app = {"electron": "44.9.0", "latest": "v2"}
    assert emudhra.native_block(_result(8), "https://x/A.dmg", app)["status"] == "blocked"
    assert emudhra.native_block(_result(0), "https://x/A.dmg", app)["status"] == "missing"
    block = emudhra.native_block(_result(3), "https://x/A.dmg", app)
    assert block["status"] == "partial"
    assert block["found_in"] == "A.dmg" and block["checked_for"] == "44.9.0@v2"


def test_native_block_is_inconclusive_without_a_binary():
    assert emudhra.native_block(_result(0, version=None), "u", {}) is None
    assert emudhra.native_block({"version": "v1.0.0"}, "u", {}) is None


def test_verdict_prefers_a_matching_binary_scan():
    native = {"status": "blocked", "electron": "44.9.1", "checked_for": "41.0.0@v3"}
    assert emudhra.verdict({"electron": "41.0.0", "latest": "v3", "emudhra": native}) == ("patched", "binary")
    assert emudhra.verdict({"electron": "41.0.0", "latest": "v4", "emudhra": native}) == ("exposed", "version")
    partial = {"status": "partial", "checked_for": "44.9.1@"}
    assert emudhra.verdict({"electron": "44.9.1", "emudhra": partial}) == ("patched", "version")
    assert emudhra.verdict({}) is None


def test_step_records_the_native_result(monkeypatch):
    entry = {"id": "x", "packages": [{"url": "https://x/App.dmg"}]}
    monkeypatch.setattr(we, "_download", lambda url: pathlib.Path("/nonexistent/a"))
    monkeypatch.setattr(we, "_run_which_electron", lambda path: {**_result(8, "v44.9.1"), "method": "rg"})
    out = we.process(entry)
    assert out["electron"] == "44.9.1"
    assert out["emudhra"]["status"] == "blocked"
    assert out["emudhra"]["checked_for"] == "44.9.1@"


def test_scan_skips_inconclusive_artefacts(monkeypatch):
    entry = {"id": "x", "electron": "40.1.0", "packages": [{"url": "https://x/A.deb"}, {"url": "https://x/A.dmg"}]}
    results = {"https://x/A.deb": _result(0, None), "https://x/A.dmg": _result(0, "v40.1.0")}
    seen = []
    monkeypatch.setattr(we, "_download", lambda url: seen.append(url) or pathlib.Path("/nonexistent/a"))
    monkeypatch.setattr(we, "_run_which_electron", lambda path: results[seen[-1]])
    block = emudhra._scan(we, entry)
    assert block["status"] == "missing" and block["found_in"] == "A.dmg"


def test_scan_stops_at_the_deadline(monkeypatch):
    from click.testing import CliRunner
    from commands import cli
    monkeypatch.setattr(emudhra, "load_apps", lambda: [{"id": "a", "electron": "40.0.0", "packages": [{"url": "https://x/A.deb"}]}])
    monkeypatch.setattr(emudhra, "_load_step", lambda: we)
    monkeypatch.setattr(we, "_past_deadline", lambda: True)
    out = CliRunner().invoke(cli, ["emudhra", "--scan"]).output
    assert "deadline reached" in out
