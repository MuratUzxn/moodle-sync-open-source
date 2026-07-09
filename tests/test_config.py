from pathlib import Path
import textwrap

import pytest

from moodle_sync import config as config_mod
from moodle_sync.config import ConfigError


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "config.toml"
    p.write_text(textwrap.dedent(text), encoding="utf-8")
    return p


def test_minimal_config(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://moodle.example.com/"
    """)
    cfg = config_mod.load(p)
    assert cfg.moodle.base_url == "https://moodle.example.com"  # trailing slash trimmed
    assert cfg.moodle.keychain_service == "moodle-sync"
    assert cfg.courses == []


def test_filter_shorthand_all_pdfs(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        filter = "all_pdfs"
    """)
    cfg = config_mod.load(p)
    assert len(cfg.courses) == 1
    assert cfg.courses[0].filter.filename_patterns is None
    assert cfg.courses[0].filter.section_patterns is None


def test_filter_inline_table(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        [courses.filter]
        filename_patterns = ["blatt", "übung"]
        section_patterns = ["Übung"]
        combine = "or"
    """)
    cfg = config_mod.load(p)
    flt = cfg.courses[0].filter
    assert flt.filename_patterns == ("blatt", "übung")
    assert flt.section_patterns == ("Übung",)
    assert flt.combine == "or"


def test_course_semester_parsed(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        semester = "SoSe26"
        filter = "all_pdfs"
    """)
    cfg = config_mod.load(p)
    assert cfg.courses[0].semester == "SoSe26"


def test_course_semester_missing_is_none(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        filter = "all_pdfs"
    """)
    cfg = config_mod.load(p)
    assert cfg.courses[0].semester is None


def test_unknown_shorthand_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        filter = "everything"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_duplicate_course_id_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "A"

        [[courses]]
        course_id = 1
        label = "B"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_missing_base_url_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        keychain_service = "foo"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_invalid_on_update_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"
        [sync]
        on_update = "bogus"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_filter_string_bool_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        [courses.filter]
        filename_patterns = ["blatt"]
        require_pdf = "false"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_notification_string_bool_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [notifications]
        enabled = "false"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_notification_no_change_default_false(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"
    """)
    cfg = config_mod.load(p)
    assert cfg.notifications.notify_when_no_changes is False
    assert cfg.notifications.reminders_cleanup_days == 7


def test_notification_no_change_true_parsed(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [notifications]
        notify_when_no_changes = true
    """)
    cfg = config_mod.load(p)
    assert cfg.notifications.notify_when_no_changes is True


def test_notification_no_change_string_bool_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [notifications]
        notify_when_no_changes = "true"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_reminders_cleanup_days_zero_accepted(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [notifications]
        reminders_cleanup_days = 0
    """)
    cfg = config_mod.load(p)
    assert cfg.notifications.reminders_cleanup_days == 0


def test_reminders_cleanup_days_negative_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [notifications]
        reminders_cleanup_days = -1
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_reminders_cleanup_days_non_integer_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [notifications]
        reminders_cleanup_days = "7"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_goodnotes_import_config_parsed(tmp_path: Path):
    queue_dir = tmp_path / "queue"
    p = write(tmp_path, f"""
        [moodle]
        base_url = "https://m"

        [goodnotes_import]
        enabled = true
        queue_dir = "{queue_dir}"
        mode = "ipad_shortcut"
        destination_policy = "mirror_course_folders"
        include_updates = "versioned_copy"
    """)
    cfg = config_mod.load(p)
    assert cfg.goodnotes_import.enabled is True
    assert cfg.goodnotes_import.queue_dir == queue_dir
    assert cfg.goodnotes_import.mode == "ipad_shortcut"
    assert cfg.goodnotes_import.destination_policy == "mirror_course_folders"
    assert cfg.goodnotes_import.include_updates == "versioned_copy"


def test_goodnotes_import_defaults_disabled_under_inbox(tmp_path: Path):
    inbox = tmp_path / "inbox"
    p = write(tmp_path, f"""
        [moodle]
        base_url = "https://m"

        [sync]
        inbox_dir = "{inbox}"
    """)
    cfg = config_mod.load(p)
    assert cfg.goodnotes_import.enabled is False
    assert cfg.goodnotes_import.queue_dir == inbox / ".goodnotes-import"


def test_goodnotes_import_invalid_mode_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [goodnotes_import]
        mode = "direct_database"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_invalid_filter_combine_raises_config_error(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        [courses.filter]
        filename_patterns = ["blatt"]
        section_patterns = ["Übung"]
        combine = "xor"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_empty_course_semester_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        semester = "   "
        filter = "all_pdfs"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)


def test_unsafe_course_semester_rejected(tmp_path: Path):
    p = write(tmp_path, """
        [moodle]
        base_url = "https://m"

        [[courses]]
        course_id = 1
        label = "X"
        semester = "WS25/26"
        filter = "all_pdfs"
    """)
    with pytest.raises(ConfigError):
        config_mod.load(p)
