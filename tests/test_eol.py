"""Tests for the endoflife.date support-stream accessor."""

import json
from datetime import date

import pytest

from commands import eol

_FAKE = {
    "result": {
        "releases": [
            {
                "name": "44",
                "releaseDate": "2026-08-25",
                "eolFrom": "2027-03-02",
                "isEol": False,
                "latest": {"name": "44.0.0", "date": "2026-08-25"},
                "custom": {"chromeVersion": "M152"},
            },
            {
                "name": "42",
                "releaseDate": "2026-05-05",
                "eolFrom": "2026-10-20",
                "isEol": False,
                "latest": {"name": "42.10.1", "date": "2026-08-25"},
                "custom": {"chromeVersion": "M148"},
            },
            {
                "name": "41",
                "releaseDate": "2026-03-10",
                "eolFrom": "2026-08-25",
                "isEol": True,
                "latest": {"name": "41.10.7", "date": "2026-08-25"},
                "custom": {"chromeVersion": "M146"},
            },
            {"name": "not-a-major", "isEol": False, "latest": {}},
        ]
    }
}


@pytest.fixture
def fake_eol(tmp_path, monkeypatch):
    path = tmp_path / "eol.json"
    path.write_text(json.dumps(_FAKE))
    monkeypatch.setattr(eol, "_FILE", path)
    eol.streams.cache_clear()
    eol.by_major.cache_clear()
    yield
    eol.streams.cache_clear()
    eol.by_major.cache_clear()


def test_streams_are_newest_first_and_skip_unparseable(fake_eol):
    assert [s.major for s in eol.streams()] == [44, 42, 41]


def test_stream_fields_are_typed(fake_eol):
    s = eol.by_major()[44]
    assert s.latest == "44.0.0"
    assert s.latest_on == date(2026, 8, 25)
    assert s.eol_on == date(2027, 3, 2)
    assert s.chromium_major == 152
    assert s.is_eol is False


def test_supported_excludes_eol_majors(fake_eol):
    assert [s.major for s in eol.supported()] == [44, 42]
    assert eol.supported_versions() == {"44.0.0", "42.10.1"}


def test_current_is_the_newest_supported_stream(fake_eol):
    assert eol.current().major == 44
    assert eol.latest_version() == "44.0.0"


def test_days_until_eol_goes_negative_after_the_date(fake_eol):
    assert eol.days_until_eol(44, date(2027, 2, 28)) == 2
    assert eol.days_until_eol(41, date(2026, 8, 28)) == -3
    assert eol.days_until_eol(99, date(2026, 8, 28)) is None
