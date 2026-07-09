from __future__ import annotations

import textwrap
from pathlib import Path
from unittest.mock import patch

from moodle_sync import config as config_mod
from moodle_sync.config import CourseConfig
from moodle_sync.filters import Filter
from moodle_sync.manage import (
    KNOWN_SEMESTERS,
    MENU,
    _rewrite_config,
    _serialize_course,
    _split_at_courses,
    add_course,
    change_semester,
    list_courses,
    manage_semesters,
    remove_course,
    rename_course,
)
from moodle_sync.paths import UNASSIGNED_DIR_NAME
from moodle_sync.state import FileEntry, State, load as load_state, now_iso, save as save_state


def write_config(tmp_path: Path, courses_block: str = "") -> Path:
    text = textwrap.dedent(f"""
        [moodle]
        base_url = "https://moodle.example.com"
        keychain_service = "moodle-sync"
        keychain_account = "tester"

        [sync]
        inbox_dir = "{tmp_path / "inbox"}"
        state_path = "{tmp_path / "state.json"}"
        log_path = "{tmp_path / "sync.log"}"

        [notifications]
        enabled = false
    """) + courses_block
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_serialize_course_all_pdfs():
    c = CourseConfig(course_id=42, label="Mathe", filter=Filter())
    out = _serialize_course(c)
    assert "[[courses]]" in out
    assert "course_id = 42" in out
    assert 'label = "Mathe"' in out
    assert 'filter = "all_pdfs"' in out


def test_serialize_course_with_semester():
    c = CourseConfig(course_id=42, label="Mathe", filter=Filter(), semester="SoSe26")
    out = _serialize_course(c)
    assert 'semester = "SoSe26"' in out
    assert 'filter = "all_pdfs"' in out


def test_serialize_course_with_filename_filter():
    flt = Filter(filename_patterns=("blatt", "übung"), case_insensitive=True, require_pdf=True)
    c = CourseConfig(course_id=1, label="X", filter=flt)
    out = _serialize_course(c)
    assert "[courses.filter]" in out
    assert 'filename_patterns = ["blatt", "übung"]' in out
    assert "case_insensitive = true" in out


def test_serialize_course_escapes_quotes_in_label():
    c = CourseConfig(course_id=1, label='Mit "Anführungszeichen"', filter=Filter())
    out = _serialize_course(c)
    # Quotes inside label must be escaped
    assert 'label = "Mit \\"Anführungszeichen\\""' in out


def test_split_at_courses_with_courses():
    text = '[moodle]\nbase_url = "x"\n\n[[courses]]\ncourse_id = 1\n'
    pre, courses = _split_at_courses(text)
    assert pre == '[moodle]\nbase_url = "x"\n\n'
    assert courses.startswith("[[courses]]")


def test_split_at_courses_without_courses():
    text = '[moodle]\nbase_url = "x"\n'
    pre, courses = _split_at_courses(text)
    assert pre == text
    assert courses == ""


def test_rewrite_config_creates_backup_and_atomic_write(tmp_path: Path):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Old"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)

    new_courses = [
        CourseConfig(course_id=2, label="New", filter=Filter()),
    ]
    _rewrite_config(p, new_courses)

    # Backup should exist
    assert (tmp_path / "config.toml.bak").exists()
    # Tmp file should be cleaned up (not present after atomic replace)
    assert not (tmp_path / "config.toml.tmp").exists()
    # New content
    parsed = config_mod.load(p)
    assert len(parsed.courses) == 1
    assert parsed.courses[0].course_id == 2
    assert parsed.courses[0].label == "New"


def test_rewrite_preserves_preamble(tmp_path: Path):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "A"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    original_preamble = p.read_text(encoding="utf-8").split("[[courses]]")[0]

    _rewrite_config(p, [CourseConfig(course_id=99, label="Z", filter=Filter())])
    new_preamble = p.read_text(encoding="utf-8").split("[[courses]]")[0]
    # Preamble (everything before first [[courses]]) should be preserved
    assert original_preamble.rstrip() == new_preamble.rstrip()


def test_remove_course_via_input(tmp_path: Path, monkeypatch, capsys):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Keep"
        filter = "all_pdfs"

        [[courses]]
        course_id = 2
        label = "Drop"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    cfg = config_mod.load(p)

    # User picks #2 ("Drop") and confirms with j
    inputs = iter(["2", "j"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = remove_course(cfg)
    assert changed is True

    parsed = config_mod.load(p)
    assert len(parsed.courses) == 1
    assert parsed.courses[0].label == "Keep"


def test_remove_course_user_cancels(tmp_path: Path, monkeypatch):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Keep"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    cfg = config_mod.load(p)

    inputs = iter(["1", "n"])  # pick 1, then say no
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = remove_course(cfg)
    assert changed is False

    parsed = config_mod.load(p)
    assert len(parsed.courses) == 1


def test_rename_course_updates_label(tmp_path: Path, monkeypatch):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "OldName"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    # Make the old folder so the rename can move it
    inbox = tmp_path / "inbox"
    (inbox / UNASSIGNED_DIR_NAME / "OldName").mkdir(parents=True)
    cfg = config_mod.load(p)

    inputs = iter(["1", "NewName", "j"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = rename_course(cfg)
    assert changed is True

    parsed = config_mod.load(p)
    assert parsed.courses[0].label == "NewName"
    # Folder should have moved
    assert not (inbox / UNASSIGNED_DIR_NAME / "OldName").exists()
    assert (inbox / UNASSIGNED_DIR_NAME / "NewName").exists()


def test_rename_course_inside_semester_folder(tmp_path: Path, monkeypatch):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "OldName"
        semester = "SoSe26"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    inbox = tmp_path / "inbox"
    (inbox / "SoSe26" / "OldName").mkdir(parents=True)
    cfg = config_mod.load(p)

    inputs = iter(["1", "NewName", "j"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = rename_course(cfg)
    assert changed is True

    parsed = config_mod.load(p)
    assert parsed.courses[0].label == "NewName"
    assert parsed.courses[0].semester == "SoSe26"
    assert not (inbox / "SoSe26" / "OldName").exists()
    assert (inbox / "SoSe26" / "NewName").exists()


def test_list_courses_renders(tmp_path: Path, capsys):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 23169
        label = "AuD"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    cfg = config_mod.load(p)

    list_courses(cfg)
    out = capsys.readouterr().out
    assert "AuD" in out
    assert "Semester" in out
    assert "23169" in out
    assert "all_pdfs" in out


def test_known_semesters_cover_range_until_2030():
    assert KNOWN_SEMESTERS == (
        "WS25-26",
        "SoSe26",
        "WS26-27",
        "SoSe27",
        "WS27-28",
        "SoSe28",
        "WS28-29",
        "SoSe29",
        "WS29-30",
        "SoSe30",
    )


def test_menu_mentions_semester_pflegen():
    assert "[5] Semester pflegen" in MENU
    assert "Semester ändern" not in MENU


def test_manage_semesters_overview_renders(tmp_path: Path, monkeypatch, capsys):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    cfg = config_mod.load(p)

    inputs = iter(["q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = manage_semesters(cfg)

    assert changed is False
    out = capsys.readouterr().out
    for semester in KNOWN_SEMESTERS:
        assert semester in out
    assert "Nicht zugeordnet" in out


def test_add_course_appends(tmp_path: Path, monkeypatch):
    p = write_config(tmp_path)  # no courses
    cfg = config_mod.load(p)

    fake_courses = [
        {"id": 555, "shortname": "TestKurs", "fullname": "Testkurs Vollname"},
    ]
    fake_info = {"userid": 1, "sitename": "X", "fullname": "Tester"}

    inputs = iter([
        "1",          # pick the only available course
        "MeinTest",   # label
        "1",          # filter = all_pdfs
        "",           # no semester
    ])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    with patch("moodle_sync.manage.get_password", return_value="fake-token"):
        with patch("moodle_sync.manage.MoodleClient") as MC:
            inst = MC.return_value
            inst.site_info.return_value = fake_info
            inst.my_courses.return_value = fake_courses

            changed = add_course(cfg)

    assert changed is True
    parsed = config_mod.load(p)
    assert len(parsed.courses) == 1
    assert parsed.courses[0].course_id == 555
    assert parsed.courses[0].label == "MeinTest"
    assert parsed.courses[0].semester is None


def test_add_course_appends_with_semester(tmp_path: Path, monkeypatch):
    p = write_config(tmp_path)
    cfg = config_mod.load(p)

    fake_courses = [
        {"id": 555, "shortname": "TestKurs", "fullname": "Testkurs Vollname"},
    ]
    fake_info = {"userid": 1, "sitename": "X", "fullname": "Tester"}

    inputs = iter(["1", "MeinTest", "1", "SoSe26"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    with patch("moodle_sync.manage.get_password", return_value="fake-token"):
        with patch("moodle_sync.manage.MoodleClient") as MC:
            inst = MC.return_value
            inst.site_info.return_value = fake_info
            inst.my_courses.return_value = fake_courses

            changed = add_course(cfg)

    assert changed is True
    parsed = config_mod.load(p)
    assert parsed.courses[0].semester == "SoSe26"


def test_change_semester_moves_folder_and_state(tmp_path: Path, monkeypatch):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    inbox = tmp_path / "inbox"
    old_dir = inbox / "Analysis"
    old_dir.mkdir(parents=True)
    (old_dir / "blatt.pdf").write_bytes(b"pdf")
    state = State()
    state.files["https://moodle/x"] = FileEntry(
        course_id=1,
        course_label="Analysis",
        section_name="Übung",
        filename="blatt.pdf",
        local_path=str(old_dir / "blatt.pdf"),
        filesize=1,
        timemodified=1,
        downloaded_at=now_iso(),
        fileurl="https://moodle/x",
    )
    save_state(tmp_path / "state.json", state)
    cfg = config_mod.load(p)

    inputs = iter(["1", "SoSe26", "j"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = change_semester(cfg)

    assert changed is True
    parsed = config_mod.load(p)
    assert parsed.courses[0].semester == "SoSe26"
    assert not old_dir.exists()
    assert (inbox / "SoSe26" / "Analysis" / "blatt.pdf").exists()
    loaded = load_state(tmp_path / "state.json")
    assert loaded.files["https://moodle/x"].local_path == str(
        inbox / "SoSe26" / "Analysis" / "blatt.pdf"
    )


def test_change_semester_aborts_when_target_exists(tmp_path: Path, monkeypatch):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    inbox = tmp_path / "inbox"
    (inbox / UNASSIGNED_DIR_NAME / "Analysis").mkdir(parents=True)
    (inbox / "SoSe26" / "Analysis").mkdir(parents=True)
    cfg = config_mod.load(p)

    inputs = iter(["1", "SoSe26"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = change_semester(cfg)

    assert changed is False
    parsed = config_mod.load(p)
    assert parsed.courses[0].semester is None
    assert (inbox / UNASSIGNED_DIR_NAME / "Analysis").exists()


def test_manage_semesters_toggle_course_into_semester_moves_folder_and_state(
    tmp_path: Path,
    monkeypatch,
):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    inbox = tmp_path / "inbox"
    old_dir = inbox / "Analysis"
    old_dir.mkdir(parents=True)
    (old_dir / "blatt.pdf").write_bytes(b"pdf")
    state = State()
    state.files["https://moodle/x"] = FileEntry(
        course_id=1,
        course_label="Analysis",
        section_name="Übung",
        filename="blatt.pdf",
        local_path=str(old_dir / "blatt.pdf"),
        filesize=1,
        timemodified=1,
        downloaded_at=now_iso(),
        fileurl="https://moodle/x",
    )
    save_state(tmp_path / "state.json", state)
    cfg = config_mod.load(p)

    inputs = iter(["2", "1", "q", "q"])  # SoSe26, toggle course, back, back
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = manage_semesters(cfg)

    assert changed is True
    parsed = config_mod.load(p)
    assert parsed.courses[0].semester == "SoSe26"
    assert not old_dir.exists()
    assert not (inbox / UNASSIGNED_DIR_NAME).exists()
    assert (inbox / "SoSe26" / "Analysis" / "blatt.pdf").exists()
    loaded = load_state(tmp_path / "state.json")
    assert loaded.files["https://moodle/x"].local_path == str(
        inbox / "SoSe26" / "Analysis" / "blatt.pdf"
    )


def test_manage_semesters_toggle_course_out_removes_empty_semester_folder(
    tmp_path: Path,
    monkeypatch,
):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        semester = "SoSe26"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    inbox = tmp_path / "inbox"
    old_dir = inbox / "SoSe26" / "Analysis"
    old_dir.mkdir(parents=True)
    (old_dir / "blatt.pdf").write_bytes(b"pdf")
    state = State()
    state.files["https://moodle/x"] = FileEntry(
        course_id=1,
        course_label="Analysis",
        section_name="Übung",
        filename="blatt.pdf",
        local_path=str(old_dir / "blatt.pdf"),
        filesize=1,
        timemodified=1,
        downloaded_at=now_iso(),
        fileurl="https://moodle/x",
    )
    save_state(tmp_path / "state.json", state)
    cfg = config_mod.load(p)

    inputs = iter(["2", "1", "q", "q"])  # SoSe26, toggle off, back, back
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = manage_semesters(cfg)

    assert changed is True
    parsed = config_mod.load(p)
    assert parsed.courses[0].semester is None
    assert not (inbox / "SoSe26").exists()
    assert (inbox / UNASSIGNED_DIR_NAME / "Analysis" / "blatt.pdf").exists()
    loaded = load_state(tmp_path / "state.json")
    assert loaded.files["https://moodle/x"].local_path == str(
        inbox / UNASSIGNED_DIR_NAME / "Analysis" / "blatt.pdf"
    )


def test_manage_semesters_no_empty_semester_folder_when_course_folder_missing(
    tmp_path: Path,
    monkeypatch,
):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    cfg = config_mod.load(p)

    inputs = iter(["2", "1", "q", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = manage_semesters(cfg)

    assert changed is True
    parsed = config_mod.load(p)
    assert parsed.courses[0].semester == "SoSe26"
    assert not (tmp_path / "inbox" / "SoSe26").exists()
    assert not (tmp_path / "inbox" / UNASSIGNED_DIR_NAME).exists()


def test_manage_semesters_target_collision_aborts_without_changes(
    tmp_path: Path,
    monkeypatch,
):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    inbox = tmp_path / "inbox"
    (inbox / UNASSIGNED_DIR_NAME / "Analysis").mkdir(parents=True)
    (inbox / "SoSe26" / "Analysis").mkdir(parents=True)
    cfg = config_mod.load(p)

    inputs = iter(["2", "1", "q", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = manage_semesters(cfg)

    assert changed is False
    parsed = config_mod.load(p)
    assert parsed.courses[0].semester is None
    assert (inbox / UNASSIGNED_DIR_NAME / "Analysis").exists()
    assert (inbox / "SoSe26" / "Analysis").exists()


def test_manage_semesters_can_toggle_multiple_courses_in_one_semester(
    tmp_path: Path,
    monkeypatch,
):
    courses_block = textwrap.dedent("""

        [[courses]]
        course_id = 1
        label = "Analysis"
        filter = "all_pdfs"

        [[courses]]
        course_id = 2
        label = "Datenbanken"
        filter = "all_pdfs"
    """)
    p = write_config(tmp_path, courses_block)
    cfg = config_mod.load(p)

    inputs = iter(["2", "1", "2", "q", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    changed = manage_semesters(cfg)

    assert changed is True
    parsed = config_mod.load(p)
    assert [course.semester for course in parsed.courses] == ["SoSe26", "SoSe26"]
    assert not (tmp_path / "inbox" / "SoSe26").exists()
    assert not (tmp_path / "inbox" / UNASSIGNED_DIR_NAME).exists()
