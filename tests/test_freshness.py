"""Tests for the freshness rollup: dead-app exclusion and per-stream lag."""

import json
from datetime import date, datetime, timezone

import pytest
import yaml
from click.testing import CliRunner

from commands import cli, eol, freshness as freshness_mod

_EOL = {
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
                "name": "30",
                "releaseDate": "2024-05-14",
                "eolFrom": "2024-10-15",
                "isEol": True,
                "latest": {"name": "30.5.1", "date": "2024-10-15"},
                "custom": {"chromeVersion": "M124"},
            },
        ]
    }
}

_APPS = [
    {"id": "live", "electron": "30.0.0"},
    {"id": "gone", "electron": "30.0.0", "dead": True},
    {"id": "current", "electron": "44.0.0"},
]


@pytest.fixture
def survey(tmp_path, monkeypatch):
    """A miniature corpus with its own data/ and meta/ under tmp_path."""
    (tmp_path / "meta").mkdir()
    (tmp_path / "meta" / "eol-electron.json").write_text(json.dumps(_EOL))
    data = tmp_path / "data"
    (data / "apps").mkdir(parents=True)
    for app in _APPS:
        (data / "apps" / f"{app['id']}.yml").write_text(yaml.dump(app))
    (data / "versions.txt").write_text(
        "30.0.0\t2024-05-14\n30.5.1\t2024-10-15\n44.0.0\t2026-08-25\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(eol, "_FILE", tmp_path / "meta" / "eol-electron.json")
    eol.streams.cache_clear()
    eol.by_major.cache_clear()
    monkeypatch.setattr(
        freshness_mod.electron_index, "current_chromium_major", lambda: 152
    )
    monkeypatch.setattr(
        freshness_mod.electron_index,
        "chromium_for",
        lambda v: "124.0.0.0" if v.startswith("30.") else "152.0.0.0",
    )
    monkeypatch.setattr(
        freshness_mod.electron_index, "superseded_on", lambda m: datetime(2024, 6, 11, tzinfo=timezone.utc)
    )
    monkeypatch.setattr(freshness_mod.cve_data, "load_by_chromium", lambda: {})
    yield tmp_path
    eol.streams.cache_clear()
    eol.by_major.cache_clear()


def _run(tmp_path):
    result = CliRunner().invoke(cli, ["freshness"])
    assert result.exit_code == 0, result.output
    return yaml.safe_load((tmp_path / "data" / "freshness.yml").read_text())


def test_dead_apps_get_no_freshness_row(survey):
    rows = _run(survey)
    assert set(rows) == {"live", "current"}


def test_stream_lag_measures_distance_to_the_newest_patch(survey):
    row = _run(survey)["live"]
    assert row["latest_in_major"] == "30.5.1"
    assert row["latest_in_major_on"] == "2024-10-15"
    assert row["patches_behind"] == 1
    assert row["stream_days_behind"] == (date(2024, 10, 15) - date(2024, 5, 14)).days


def test_eol_dates_are_carried_through(survey):
    rows = _run(survey)
    assert rows["live"]["eol"] is True
    assert rows["live"]["eol_on"] == "2024-10-15"
    assert rows["live"]["eol_in_days"] < 0
    assert rows["current"]["eol"] is False
    assert rows["current"]["eol_in_days"] > 0


def test_single_app_mode_drops_a_row_that_just_went_dead(survey):
    _run(survey)
    apps = survey / "data" / "apps"
    apps.joinpath("live.yml").write_text(
        yaml.dump({"id": "live", "electron": "30.0.0", "dead": True})
    )
    result = CliRunner().invoke(cli, ["freshness", "--app", "live"])
    assert result.exit_code == 0, result.output
    rows = yaml.safe_load((survey / "data" / "freshness.yml").read_text())
    assert "live" not in rows
    assert "current" in rows


def test_an_app_on_the_newest_release_is_not_behind_its_own_stream(survey):
    row = _run(survey)["current"]
    assert row["patches_behind"] == 0
    assert row["stream_days_behind"] == 0
    assert row["majors_behind"] == 0


def test_a_major_with_no_stream_data_is_eol_not_supported(survey):
    (survey / "data" / "apps" / "ancient.yml").write_text(yaml.dump({"id": "ancient", "electron": "1.8.7"}))
    row = _run(survey)["ancient"]
    assert row["eol"] is True
    assert row["status"] == "red"
