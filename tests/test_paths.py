from pathlib import Path

from moodle_sync.paths import (
    UNASSIGNED_DIR_NAME,
    course_dir,
    legacy_unassigned_course_dir,
    sanitize_path_component,
)


def test_strips_slashes():
    assert sanitize_path_component("foo/bar") == "foo-bar"


def test_strips_colons():
    assert sanitize_path_component("a:b") == "a-b"


def test_keeps_umlauts():
    assert sanitize_path_component("Lineare Algebra II Übung") == "Lineare Algebra II Übung"


def test_strips_leading_dots():
    assert sanitize_path_component("...hidden") == "hidden"


def test_strips_dotdot():
    assert sanitize_path_component("..") == "_"


def test_strips_null():
    assert sanitize_path_component("a\x00b") == "a-b"


def test_truncates_long_names_preserving_extension():
    name = "a" * 250 + ".pdf"
    out = sanitize_path_component(name)
    assert out.endswith(".pdf")
    assert len(out) <= 200


def test_empty_becomes_underscore():
    assert sanitize_path_component("   ") == "_"


def test_strips_trailing_dots_and_spaces():
    assert sanitize_path_component("foo. ") == "foo"


def test_course_dir_without_semester(tmp_path: Path):
    assert course_dir(tmp_path, "Analysis I") == tmp_path / UNASSIGNED_DIR_NAME / "Analysis I"


def test_course_dir_with_semester(tmp_path: Path):
    assert course_dir(tmp_path, "Analysis I", "SoSe26") == tmp_path / "SoSe26" / "Analysis I"


def test_legacy_unassigned_course_dir(tmp_path: Path):
    assert legacy_unassigned_course_dir(tmp_path, "Analysis I") == tmp_path / "Analysis I"
