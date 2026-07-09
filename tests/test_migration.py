from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from moodle_sync import config as config_mod
from moodle_sync.migration import (
    MigrationError,
    build_inbox_migration_plan,
    migrate_inbox,
    migrate_unassigned_course_dirs,
)
from moodle_sync.paths import UNASSIGNED_DIR_NAME
from moodle_sync.state import FileEntry, State, load as load_state, now_iso, save as save_state


def write_config(
    tmp_path: Path,
    old_dir: Path,
    state_path: Path,
    courses_block: str = "",
) -> Path:
    path = tmp_path / "config.toml"
    text = textwrap.dedent(f"""
        [moodle]
        base_url = "https://moodle.example.com"

        [sync]
        inbox_dir = "{old_dir}"
        state_path = "{state_path}"
        log_path = "{tmp_path / "sync.log"}"
    """) + courses_block
    path.write_text(text, encoding="utf-8")
    return path


def write_state(state_path: Path, old_dir: Path) -> None:
    state = State()
    state.files["https://moodle/x/blatt.pdf"] = FileEntry(
        course_id=1,
        course_label="Analysis I",
        section_name="Übung",
        filename="blatt.pdf",
        local_path=str(old_dir / "Analysis I" / "blatt.pdf"),
        filesize=12,
        timemodified=1700000000,
        downloaded_at=now_iso(),
        fileurl="https://moodle/x/blatt.pdf",
    )
    save_state(state_path, state)


def test_migrate_inbox_moves_folder_config_and_state(tmp_path: Path):
    old_dir = tmp_path / "Documents" / "Moodle-Inbox"
    new_dir = tmp_path / "CloudDocs" / "Moodle Arbeitsblätter"
    state_path = tmp_path / "state.json"
    lock_path = tmp_path / ".lock"
    config_path = write_config(tmp_path, old_dir, state_path)
    (old_dir / "Analysis I").mkdir(parents=True)
    (old_dir / "Analysis I" / "blatt.pdf").write_bytes(b"pdf")
    write_state(state_path, old_dir)

    plan = build_inbox_migration_plan(
        config_path=config_path,
        state_path=state_path,
        current_inbox_dir=old_dir,
        old_dir=old_dir,
        new_dir=new_dir,
    )
    assert plan.state_entries_to_update == 1

    result = migrate_inbox(
        config_path=config_path,
        state_path=state_path,
        current_inbox_dir=old_dir,
        old_dir=old_dir,
        new_dir=new_dir,
        lock_path=lock_path,
    )

    assert result.moved_folder is True
    assert result.config_updated is True
    assert result.state_entries_updated == 1
    assert not old_dir.exists()
    assert (new_dir / "Analysis I" / "blatt.pdf").exists()
    assert result.config_backup is not None and result.config_backup.exists()
    assert result.state_backup is not None and result.state_backup.exists()
    assert config_mod.load(config_path).sync.inbox_dir == new_dir.resolve(strict=False)
    state = load_state(state_path)
    entry = state.files["https://moodle/x/blatt.pdf"]
    assert entry.local_path == str(new_dir / "Analysis I" / "blatt.pdf")


def test_migrate_inbox_aborts_when_target_exists(tmp_path: Path):
    old_dir = tmp_path / "Documents" / "Moodle-Inbox"
    new_dir = tmp_path / "CloudDocs" / "Moodle Arbeitsblätter"
    state_path = tmp_path / "state.json"
    config_path = write_config(tmp_path, old_dir, state_path)
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)

    with pytest.raises(MigrationError):
        migrate_inbox(
            config_path=config_path,
            state_path=state_path,
            current_inbox_dir=old_dir,
            old_dir=old_dir,
            new_dir=new_dir,
            lock_path=tmp_path / ".lock",
        )

    assert old_dir.exists()
    assert new_dir.exists()
    assert f'inbox_dir = "{old_dir}"' in config_path.read_text(encoding="utf-8")


def test_migrate_unassigned_course_dirs_moves_legacy_folder_and_state(tmp_path: Path):
    inbox = tmp_path / "Moodle Arbeitsblätter"
    state_path = tmp_path / "state.json"
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis I"
        filter = "all_pdfs"
    """)
    config_path = write_config(tmp_path, inbox, state_path, courses_block)
    old_dir = inbox / "Analysis I"
    old_dir.mkdir(parents=True)
    (old_dir / "blatt.pdf").write_bytes(b"pdf")
    write_state(state_path, inbox)
    cfg = config_mod.load(config_path)

    result = migrate_unassigned_course_dirs(cfg)

    new_dir = inbox / UNASSIGNED_DIR_NAME / "Analysis I"
    assert result.moved_folders == 1
    assert result.state_entries_updated == 1
    assert result.blockers == []
    assert not old_dir.exists()
    assert (new_dir / "blatt.pdf").exists()
    state = load_state(state_path)
    assert state.files["https://moodle/x/blatt.pdf"].local_path == str(
        new_dir / "blatt.pdf"
    )


def test_migrate_unassigned_course_dirs_does_not_create_empty_folder(tmp_path: Path):
    inbox = tmp_path / "Moodle Arbeitsblätter"
    state_path = tmp_path / "state.json"
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis I"
        filter = "all_pdfs"
    """)
    config_path = write_config(tmp_path, inbox, state_path, courses_block)
    cfg = config_mod.load(config_path)

    result = migrate_unassigned_course_dirs(cfg)

    assert result.changed is False
    assert not (inbox / UNASSIGNED_DIR_NAME).exists()
    assert not state_path.exists()


def test_migrate_unassigned_course_dirs_aborts_course_when_target_exists(tmp_path: Path):
    inbox = tmp_path / "Moodle Arbeitsblätter"
    state_path = tmp_path / "state.json"
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis I"
        filter = "all_pdfs"
    """)
    config_path = write_config(tmp_path, inbox, state_path, courses_block)
    old_dir = inbox / "Analysis I"
    new_dir = inbox / UNASSIGNED_DIR_NAME / "Analysis I"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    (old_dir / "old.pdf").write_bytes(b"old")
    (new_dir / "new.pdf").write_bytes(b"new")
    write_state(state_path, inbox)
    cfg = config_mod.load(config_path)

    result = migrate_unassigned_course_dirs(cfg)

    assert result.moved_folders == 0
    assert result.state_entries_updated == 0
    assert len(result.blockers) == 1
    assert (old_dir / "old.pdf").exists()
    assert (new_dir / "new.pdf").exists()
    state = load_state(state_path)
    assert state.files["https://moodle/x/blatt.pdf"].local_path == str(
        old_dir / "blatt.pdf"
    )
