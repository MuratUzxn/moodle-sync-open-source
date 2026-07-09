from pathlib import Path

from moodle_sync.downloader import _safe_url, add_token, archive_existing, resolve_target_path
from moodle_sync.paths import UNASSIGNED_DIR_NAME


def test_add_token_to_clean_url():
    assert add_token("https://x/file.pdf", "abc") == "https://x/file.pdf?token=abc"


def test_add_token_with_existing_query():
    out = add_token("https://x/file.pdf?forcedownload=1", "abc")
    assert "token=abc" in out
    assert "forcedownload=1" in out


def test_add_token_replaces_existing_token():
    out = add_token("https://x/file.pdf?token=old", "new")
    assert "token=new" in out
    assert "token=old" not in out


def test_safe_url_redacts_token():
    redacted = _safe_url("https://x.example.com/file.pdf?token=secret123&id=1")
    assert "secret123" not in redacted
    assert "token=REDACTED" in redacted
    assert "id=1" in redacted


def test_safe_url_passes_through_when_no_token():
    assert _safe_url("https://x.example.com/file.pdf") == "https://x.example.com/file.pdf"
    assert _safe_url("https://x.example.com/file.pdf?id=1") == "https://x.example.com/file.pdf?id=1"


def test_archive_existing_renames(tmp_path: Path):
    f = tmp_path / "blatt.pdf"
    f.write_bytes(b"old")
    archived = archive_existing(f, 1700000000)
    assert archived is not None
    assert archived.name == "blatt.v1700000000.pdf"
    assert not f.exists()
    assert archived.exists()


def test_archive_existing_handles_collision(tmp_path: Path):
    f = tmp_path / "blatt.pdf"
    f.write_bytes(b"old")
    (tmp_path / "blatt.v1.pdf").write_bytes(b"already-archived")
    archived = archive_existing(f, 1)
    assert archived is not None
    assert archived.name == "blatt.v1.1.pdf"


def test_archive_returns_none_when_target_missing(tmp_path: Path):
    assert archive_existing(tmp_path / "nope.pdf", 1) is None


def test_resolve_target_path_no_collision(tmp_path: Path):
    p = resolve_target_path(
        inbox_dir=tmp_path,
        course_label="Analysis I",
        filename="blatt.pdf",
        section_name="Übung 1",
        existing_paths={},
        own_url="https://x",
    )
    assert p == tmp_path / UNASSIGNED_DIR_NAME / "Analysis I" / "blatt.pdf"


def test_resolve_target_path_with_semester(tmp_path: Path):
    p = resolve_target_path(
        inbox_dir=tmp_path,
        course_label="Analysis I",
        filename="blatt.pdf",
        section_name="Übung 1",
        existing_paths={},
        own_url="https://x",
        course_semester="SoSe26",
    )
    assert p == tmp_path / "SoSe26" / "Analysis I" / "blatt.pdf"


def test_resolve_target_path_can_skip_directory_creation(tmp_path: Path):
    p = resolve_target_path(
        inbox_dir=tmp_path,
        course_label="Analysis I",
        filename="blatt.pdf",
        section_name="Übung 1",
        existing_paths={},
        own_url="https://x",
        create_dirs=False,
    )
    assert p == tmp_path / UNASSIGNED_DIR_NAME / "Analysis I" / "blatt.pdf"
    assert not (tmp_path / UNASSIGNED_DIR_NAME / "Analysis I").exists()


def test_resolve_target_path_collision_adds_section_suffix(tmp_path: Path):
    other = tmp_path / UNASSIGNED_DIR_NAME / "Analysis I" / "blatt.pdf"
    p = resolve_target_path(
        inbox_dir=tmp_path,
        course_label="Analysis I",
        filename="blatt.pdf",
        section_name="Übung 2",
        existing_paths={other: "https://other-url"},
        own_url="https://x",
    )
    assert p.name == "blatt__Übung 2.pdf"


def test_resolve_target_path_same_url_keeps_path(tmp_path: Path):
    other = tmp_path / UNASSIGNED_DIR_NAME / "Analysis I" / "blatt.pdf"
    p = resolve_target_path(
        inbox_dir=tmp_path,
        course_label="Analysis I",
        filename="blatt.pdf",
        section_name="Übung 2",
        existing_paths={other: "https://x"},
        own_url="https://x",
    )
    assert p == other
