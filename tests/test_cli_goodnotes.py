from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from moodle_sync.cli import main


def write_config(tmp_path: Path) -> Path:
    p = tmp_path / "config.toml"
    p.write_text(
        textwrap.dedent(f"""
            [moodle]
            base_url = "https://moodle.example.com"

            [sync]
            inbox_dir = "{tmp_path / "inbox"}"
            state_path = "{tmp_path / "state.json"}"
            log_path = "{tmp_path / "sync.log"}"

            [notifications]
            enabled = false

            [goodnotes_import]
            enabled = true
            queue_dir = "{tmp_path / "inbox" / ".goodnotes-import"}"
            mode = "ipad_shortcut"
            destination_policy = "mirror_course_folders"
            include_updates = "versioned_copy"
        """),
        encoding="utf-8",
    )
    return p


def test_top_level_help_lists_goodnotes(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "goodnotes" in out


def test_goodnotes_help_has_heading_and_subcommands(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["goodnotes", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "Goodnotes" in out
    assert "queue" in out
    assert "clear" in out
    assert "mark-imported" in out
    assert "doctor" in out


def test_goodnotes_queue_dry_run(capsys, tmp_path: Path):
    rc = main(["--config", str(write_config(tmp_path)), "goodnotes", "queue", "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Goodnotes" in out
    assert "Dry run" in out


def test_goodnotes_clear_mark_imported_and_doctor(capsys, tmp_path: Path):
    config = str(write_config(tmp_path))

    assert main(["--config", config, "goodnotes", "clear"]) == 0
    assert main(["--config", config, "goodnotes", "mark-imported"]) == 0
    assert main(["--config", config, "goodnotes", "doctor"]) == 0

    out = capsys.readouterr().out
    assert "Cleared 0 Goodnotes queue item(s)." in out
    assert "Marked 0 Goodnotes queue item(s) as imported." in out
    assert "Goodnotes" in out
