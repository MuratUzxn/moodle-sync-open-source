import plistlib
import textwrap
from pathlib import Path

import pytest

from moodle_sync import config as config_mod
from moodle_sync.config import ConfigError
from moodle_sync.plist_template import render_plist


def test_render_plist_two_times_parses():
    text = render_plist(
        python_path="/x/python",
        repo_dir="/x/repo",
        schedule_times=[(7, 0), (19, 0)],
    )
    parsed = plistlib.loads(text.encode("utf-8"))
    assert parsed["Label"] == "moodle-sync"
    intervals = parsed["StartCalendarInterval"]
    assert isinstance(intervals, list)
    assert len(intervals) == 2
    assert intervals[0] == {"Hour": 7, "Minute": 0}
    assert intervals[1] == {"Hour": 19, "Minute": 0}
    assert "StartInterval" not in parsed


def test_render_plist_single_time():
    text = render_plist(python_path="/x", repo_dir="/r", schedule_times=[(12, 30)])
    parsed = plistlib.loads(text.encode("utf-8"))
    assert parsed["StartCalendarInterval"] == [{"Hour": 12, "Minute": 30}]


def test_render_plist_three_times():
    text = render_plist(python_path="/x", repo_dir="/r",
                        schedule_times=[(8, 0), (13, 30), (20, 15)])
    parsed = plistlib.loads(text.encode("utf-8"))
    assert len(parsed["StartCalendarInterval"]) == 3


def test_render_plist_empty_rejected():
    with pytest.raises(ValueError):
        render_plist(python_path="/x", repo_dir="/r", schedule_times=[])


def test_render_plist_includes_pythonpath():
    text = render_plist(python_path="/x", repo_dir="/r", schedule_times=[(7, 0)])
    parsed = plistlib.loads(text.encode("utf-8"))
    assert parsed["EnvironmentVariables"]["PYTHONPATH"] == "/r/src"


def write_cfg(tmp_path: Path, schedule_block: str = "") -> Path:
    text = textwrap.dedent("""
        [moodle]
        base_url = "https://m"
    """) + schedule_block
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_default_schedule_when_block_missing(tmp_path):
    cfg = config_mod.load(write_cfg(tmp_path))
    assert cfg.sync.schedule.times == [(7, 0), (19, 0)]
    assert cfg.sync.schedule.as_strings() == ["07:00", "19:00"]


def test_custom_schedule(tmp_path):
    cfg = config_mod.load(write_cfg(tmp_path, """
        [sync.schedule]
        times = ["08:30", "14:00", "21:45"]
    """))
    assert cfg.sync.schedule.times == [(8, 30), (14, 0), (21, 45)]


def test_schedule_single_digit_hour_accepted(tmp_path):
    cfg = config_mod.load(write_cfg(tmp_path, """
        [sync.schedule]
        times = ["7:00"]
    """))
    assert cfg.sync.schedule.times == [(7, 0)]


def test_schedule_invalid_format_rejected(tmp_path):
    with pytest.raises(ConfigError):
        config_mod.load(write_cfg(tmp_path, """
            [sync.schedule]
            times = ["7am"]
        """))


def test_schedule_hour_24_rejected(tmp_path):
    with pytest.raises(ConfigError):
        config_mod.load(write_cfg(tmp_path, """
            [sync.schedule]
            times = ["24:00"]
        """))


def test_schedule_minute_60_rejected(tmp_path):
    with pytest.raises(ConfigError):
        config_mod.load(write_cfg(tmp_path, """
            [sync.schedule]
            times = ["07:60"]
        """))


def test_schedule_empty_list_rejected(tmp_path):
    with pytest.raises(ConfigError):
        config_mod.load(write_cfg(tmp_path, """
            [sync.schedule]
            times = []
        """))


def test_schedule_non_string_rejected(tmp_path):
    with pytest.raises(ConfigError):
        config_mod.load(write_cfg(tmp_path, """
            [sync.schedule]
            times = [700]
        """))
