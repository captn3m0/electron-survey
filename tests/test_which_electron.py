"""Tests for which-electron candidate selection and the we_tried marker."""

import pytest

from tests.steploader import load_step

we = load_step("which-electron.py")


def test_ext_of_handles_multipart_and_query():
    assert we._ext_of("https://x/app.tar.gz?token=1") == ".tar.gz"
    assert we._ext_of("https://x/App.DMG") == ".dmg"
    assert we._ext_of("https://x/App.AppImage") == ".appimage"


def test_candidate_urls_filters_and_orders():
    entry = {
        "downloads": [
            {"url": "https://x/App-setup.exe"},       # skipped (installer)
            {"url": "https://x/App.dmg.blockmap"},     # skipped (blockmap)
            {"url": "https://x/App.dmg"},              # kept, priority 4
            {"url": "https://x/App.deb"},              # kept, priority 0
            {"url": "https://x/latest-mac.yml"},       # skipped (yml)
            {"url": "https://x/notes.txt"},            # skipped (bad ext)
        ]
    }
    urls = we._candidate_urls(entry)
    assert urls == [(we._TIER_OTHER, "https://x/App.deb"), (we._TIER_OTHER, "https://x/App.dmg")]


@pytest.mark.parametrize("name,skipped", [
    ("code-insiders_1.131.0_amd64.deb", True),
    ("VSCodium-darwin-arm64-1.126.04518-insider.zip", True),
    ("affine-2026.7.15-canary.937-linux-x64.deb", True),
    ("ElectroCRUD-v3.1.0-develop.1-linux-x64.rpm", True),
    ("App-2.0.0-rc1.AppImage", True),
    ("kube-dev-dashboard-0.14.3-linux.zip", False),
    ("Next-AI-Draw.io-0.5.0-arm64.dmg", False),
    ("Canaryapp-1.0.dmg", False),
])
def test_candidate_urls_skip_prerelease_channels(name, skipped):
    urls = we._candidate_urls({"downloads": [{"url": f"https://x/{name}"}]})
    assert (urls == []) is skipped


def test_candidate_urls_dedupes():
    entry = {
        "downloads": [{"url": "https://x/App.AppImage"}],
        "packages": [{"url": "https://x/App.AppImage"}],
    }
    assert we._candidate_urls(entry) == [(we._TIER_OTHER, "https://x/App.AppImage")]


def test_candidate_urls_ranks_cask_and_aur_bin_above_generic(monkeypatch):
    monkeypatch.setattr(we, "_casks", lambda: {"app": ("https://x/App.dmg", "1.0")})
    entry = {
        "homebrew": "app",
        "downloads": [{"url": "https://x/Other.deb"}],
        "aur_downloads": [{"url": "https://x/App-bin.tar.gz"}],
    }
    tiers = [t for t, _ in we._candidate_urls(entry)]
    assert tiers == [we._TIER_HOMEBREW, we._TIER_AUR_BIN, we._TIER_OTHER]


def test_candidate_urls_use_the_live_cask_not_a_stored_one(monkeypatch):
    monkeypatch.setattr(we, "_casks", lambda: {"app": ("https://x/App-2.0.dmg", "2.0")})
    entry = {"homebrew": "app", "downloads": [{"url": "https://x/App-1.0.dmg", "source": "homebrew"}]}
    assert we._candidate_urls(entry) == [(we._TIER_HOMEBREW, "https://x/App-2.0.dmg")]
    assert we._candidate_urls({"homebrew": False}) == []


def test_signature_includes_epoch_and_latest():
    sig = we._signature({"id": "x", "latest": "v5.0.0"})
    assert sig == f"{we._EPOCH}:v5.0.0"


def test_signature_falls_back_to_url_hash():
    sig = we._signature({"id": "x", "downloads": [{"url": "https://x/App.deb"}]})
    assert sig.startswith(f"{we._EPOCH}:urls:")


def test_matches_skips_resolved_and_already_tried():
    base = {"id": "x", "latest": "v5.0.0", "downloads": [{"url": "https://x/App.deb"}]}
    assert we.matches(base) is True
    assert we.matches({**base, "electron": "5.0.0"}) is False
    assert we.matches({**base, "dead": True}) is False
    assert we.matches({**base, "we_tried": we._signature(base)}) is False
    # a new release changes the signature, so the app is re-opened
    assert we.matches({**base, "we_tried": f"{we._EPOCH}:v4.0.0"}) is True


def test_matches_needs_a_candidate():
    assert we.matches({"id": "x", "downloads": [{"url": "https://x/readme.txt"}]}) is False


def test_matches_overrides_low_confidence_methods():
    base = {"id": "x", "latest": "v5.0.0", "electron": "39.8.3",
            "downloads": [{"url": "https://x/App.deb"}]}
    # approximate methods are re-checked (binary fingerprint is authoritative)
    assert we.matches({**base, "method": "aur-depends"}) is True
    assert we.matches({**base, "method": "src-range-guess"}) is True
    # exact / already-authoritative methods are left alone
    assert we.matches({**base, "method": "src-package-lock"}) is False
    assert we.matches({**base, "method": "which-electron-rg",
                       "we_checked": we._release_signature(base)}) is False
    # but not re-checked once tried at this release
    assert we.matches({**base, "method": "aur-depends",
                       "we_tried": we._signature(base)}) is False


class _FakeDownloads:
    """Stub _download/_run_which_electron so process() can be driven offline.

    ``results`` maps a URL to what which-electron would report, or None to
    simulate a download that never landed.
    """

    def __init__(self, monkeypatch, results):
        self.results = results
        self.inspected = []
        monkeypatch.setattr(we, "_download", self._download)
        monkeypatch.setattr(we, "_run_which_electron", self._run)

    def _download(self, url):
        import pathlib
        if self.results[url] is None:
            return None
        self._current = url
        # Never created on disk; process() unlinks it with missing_ok=True.
        return pathlib.Path("/nonexistent/fake-artefact")

    def _run(self, path):
        self.inspected.append(self._current)
        return self.results[self._current]


def test_process_returns_the_first_version_found(monkeypatch):
    entry = {"id": "x", "packages": [{"url": "https://x/App.deb"}, {"url": "https://x/App.dmg"}]}
    _FakeDownloads(monkeypatch, {
        "https://x/App.deb": {"version": "v35.6.0", "method": "rg"},
        "https://x/App.dmg": {"signals": []},
    })
    assert we.process(entry) == {
        "electron": "35.6.0",
        "method": "which-electron-rg",
        "evidence": {
            "kind": "binary",
            "source": "https://x/App.deb",
            "found_in": "App.deb",
            "signal": "which-electron rg signal",
        },
        "we_checked": we._release_signature(entry),
    }


def test_process_records_which_artefact_answered(monkeypatch):
    """The first candidate is unreadable, so the evidence must name the second."""
    entry = {"id": "x", "packages": [{"url": "https://x/App.deb"}, {"url": "https://x/App.dmg"}]}
    _FakeDownloads(monkeypatch, {
        "https://x/App.deb": {"signals": []},
        "https://x/App.dmg": {"version": "v20.0.0", "method": "fingerprint"},
    })
    evidence = we.process(entry)["evidence"]
    assert evidence["found_in"] == "App.dmg"
    assert evidence["source"] == "https://x/App.dmg"


def test_process_marks_checked_only_when_every_artefact_was_read(monkeypatch):
    entry = {"id": "x", "packages": [{"url": "https://x/App.deb"}, {"url": "https://x/App.dmg"}]}
    _FakeDownloads(monkeypatch, {
        "https://x/App.deb": {"signals": []},
        "https://x/App.dmg": {"signals": []},
    })
    assert we.process(entry) == {"we_tried": we._signature(entry)}


def test_process_leaves_app_queued_when_an_artefact_failed_to_download(monkeypatch):
    """A partial failure must not retire the app: the artefact that failed is
    often the only readable one (typora's .deb was)."""
    entry = {"id": "x", "packages": [{"url": "https://x/App.deb"}, {"url": "https://x/App.dmg"}]}
    _FakeDownloads(monkeypatch, {
        "https://x/App.deb": None,          # transient failure
        "https://x/App.dmg": {"signals": []},  # readable, but tells us nothing
    })
    assert we.process(entry) is None
    assert we.matches(entry) is True


def test_process_returns_none_when_nothing_downloaded(monkeypatch):
    entry = {"id": "x", "packages": [{"url": "https://x/App.deb"}]}
    _FakeDownloads(monkeypatch, {"https://x/App.deb": None})
    assert we.process(entry) is None


def test_session_sends_a_non_default_user_agent():
    """Vendor CDNs (exodus.com) 403 the default python-requests UA."""
    ua = we._SESSION.headers["User-Agent"]
    assert "python-requests" not in ua
    assert "electron-survey" in ua


def test_process_treats_a_tool_crash_as_unread_not_as_a_clean_miss(monkeypatch):
    """which-electron returning no JSON means it failed to look, which is not
    the same as looking and finding nothing (an empty signals list)."""
    entry = {"id": "x", "packages": [{"url": "https://x/App.AppImage"}]}
    _FakeDownloads(monkeypatch, {"https://x/App.AppImage": None})

    import pathlib
    monkeypatch.setattr(we, "_download", lambda url: pathlib.Path("/nonexistent/a"))
    monkeypatch.setattr(we, "_run_which_electron", lambda path: None)  # crashed

    assert we.process(entry) is None
    assert we.matches(entry) is True


def test_resolved_apps_are_reclaimed_only_on_a_new_release():
    entry = {"id": "x", "electron": "30.0.0", "method": "which-electron-rg", "latest": "v1",
             "packages": [{"url": "https://x/App.deb"}]}
    assert we.matches(entry) is True
    entry["we_checked"] = we._release_signature(entry)
    assert we.matches(entry) is False
    assert we.matches({**entry, "latest": "v2"}) is True
    assert we.matches({**entry, "packages": [{"url": "https://x/App-2.deb"}]}) is True


def test_release_signature_tracks_the_cask_version(monkeypatch):
    entry = {"id": "x", "homebrew": "app"}
    monkeypatch.setattr(we, "_casks", lambda: {"app": ("https://x/latest/mac", "1.0")})
    before = we._release_signature(entry)
    monkeypatch.setattr(we, "_casks", lambda: {"app": ("https://x/latest/mac", "1.1")})
    assert we._release_signature(entry) != before


def test_recheck_updates_a_newer_version(monkeypatch):
    entry = {"id": "x", "electron": "40.0.0", "method": "which-electron-rg",
             "packages": [{"url": "https://x/App.deb"}]}
    _FakeDownloads(monkeypatch, {"https://x/App.deb": {"version": "v43.8.3", "method": "rg"}})
    out = we.process(entry)
    assert out["electron"] == "43.8.3" and out["we_checked"] == we._release_signature(entry)


def test_recheck_never_moves_backwards(monkeypatch):
    entry = {"id": "x", "electron": "43.8.3", "method": "which-electron-rg",
             "packages": [{"url": "https://x/App.deb"}]}
    _FakeDownloads(monkeypatch, {"https://x/App.deb": {"version": "v40.0.0", "method": "rg"}})
    assert we.process(entry) == {"we_checked": we._release_signature(entry)}


def test_recheck_with_nothing_found_keeps_the_version_and_stops(monkeypatch):
    entry = {"id": "x", "electron": "43.8.3", "method": "which-electron-rg",
             "packages": [{"url": "https://x/App.deb"}]}
    _FakeDownloads(monkeypatch, {"https://x/App.deb": {"signals": []}})
    monkeypatch.setattr(we, "_electron_from_asar_in_zip", lambda path: None)
    assert we.process(entry) == {"we_checked": we._release_signature(entry)}


def test_backfill_flag_reclaims_only_binary_results_missing_evidence(monkeypatch):
    monkeypatch.setattr(we, "_BACKFILL_EVIDENCE", True)
    binary_no_evidence = {"id": "x", "electron": "30.0.0", "method": "which-electron-rg",
                          "packages": [{"url": "https://x/App.deb"}]}
    binary_no_evidence["we_checked"] = we._release_signature(binary_no_evidence)
    binary_with_evidence = {**binary_no_evidence, "evidence": {"kind": "binary"}}
    lockfile_result = {"id": "y", "electron": "30.0.0", "method": "src-package-lock",
                       "packages": [{"url": "https://y/App.deb"}]}

    assert we.matches(binary_no_evidence) is True
    assert we.matches(binary_with_evidence) is False
    # A lockfile reading is not this processor's to re-derive.
    assert we.matches(lockfile_result) is False


@pytest.mark.parametrize("url,yes", [
    ("https://update.code.visualstudio.com/latest/linux-deb-x64/stable", True),
    ("https://x/download?os=linux", True),
    ("https://x/App-1.0.deb", False),
    ("https://x/app/1.2.3", False),
    ("https://raw.githubusercontent.com/o/r/v1/LICENSE", False),
    ("https://github.com/o/r/releases/download/v1/RELEASES-windows-x64", False),
    ("https://github.com/amd/gaia/releases/download/v0.25.1/gaia-linux-amd64", False),
])
def test_extensionless(url, yes):
    assert we._extensionless(url) is yes


def test_candidate_urls_keep_extensionless_redirects_last():
    entry = {"downloads": [{"url": "https://x/latest/linux/stable"}, {"url": "https://x/App.dmg"}]}
    assert [u for _, u in we._candidate_urls(entry)] == ["https://x/App.dmg", "https://x/latest/linux/stable"]


class _Resp:
    def __init__(self, url, headers=None, body=b"data"):
        self.url, self.headers, self.body = url, headers or {}, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield self.body


def test_served_name_prefers_content_disposition():
    r = _Resp("https://cdn/x/blob", {"content-disposition": 'attachment; filename="code_1.143.1_amd64.deb"'})
    assert we._served_name(r) == "code_1.143.1_amd64.deb"
    assert we._served_name(_Resp("https://cdn/x/code_1.143.1_amd64.deb?sig=1")) == "code_1.143.1_amd64.deb"


def test_download_names_an_extensionless_url_by_what_it_serves(monkeypatch, tmp_path):
    monkeypatch.setattr(we, "TMP_DIR", tmp_path)
    monkeypatch.setattr(we, "_too_big", lambda url: False)
    monkeypatch.setattr(we._SESSION, "get", lambda url, **kw: _Resp("https://cdn/code_1.143.1_amd64.deb"))
    path = we._download("https://x/latest/linux-deb-x64/stable")
    assert path.suffix == ".deb" and path.read_bytes() == b"data"


@pytest.mark.parametrize("served", ["https://x/download.html", "https://x/code-insiders_1.0_amd64.deb"])
def test_download_rejects_what_isnt_a_stable_package(monkeypatch, tmp_path, served):
    monkeypatch.setattr(we, "TMP_DIR", tmp_path)
    monkeypatch.setattr(we, "_too_big", lambda url: False)
    monkeypatch.setattr(we._SESSION, "get", lambda url, **kw: _Resp(served))
    with pytest.raises(we.NotAnArtefact):
        we._download("https://x/latest")
    assert list(tmp_path.iterdir()) == []


def test_process_retires_an_app_whose_only_link_is_a_web_page(monkeypatch):
    def raise_(url):
        raise we.NotAnArtefact("index.html")
    monkeypatch.setattr(we, "_download", raise_)
    out = we.process({"id": "x", "downloads": [{"url": "https://x/download"}]})
    assert out == {"we_tried": we._signature({"id": "x", "downloads": [{"url": "https://x/download"}]})}
