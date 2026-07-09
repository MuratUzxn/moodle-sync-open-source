from pathlib import Path

from moodle_sync.state import FileEntry, LastRun, State, load, save, now_iso


def make_state():
    s = State()
    s.files["https://moodle/x/blatt03.pdf"] = FileEntry(
        course_id=12345,
        course_label="Analysis I",
        section_name="Übungen",
        filename="blatt03.pdf",
        local_path="/tmp/blatt03.pdf",
        filesize=12345,
        timemodified=1700000000,
        downloaded_at=now_iso(),
        fileurl="https://moodle/x/blatt03.pdf",
    )
    s.last_run = LastRun(
        started_at=now_iso(),
        finished_at=now_iso(),
        result="ok",
        new_files=1,
    )
    return s


def test_save_and_load_roundtrip(tmp_path: Path):
    p = tmp_path / "state.json"
    state = make_state()
    save(p, state)
    loaded = load(p)
    assert loaded.version == state.version
    assert "https://moodle/x/blatt03.pdf" in loaded.files
    e = loaded.files["https://moodle/x/blatt03.pdf"]
    assert e.course_label == "Analysis I"
    assert e.timemodified == 1700000000
    assert loaded.last_run is not None
    assert loaded.last_run.new_files == 1


def test_load_nonexistent_returns_empty(tmp_path: Path):
    p = tmp_path / "missing.json"
    state = load(p)
    assert state.version == 1
    assert state.files == {}
    assert state.last_run is None


def test_load_invalid_json_returns_empty(tmp_path: Path):
    p = tmp_path / "bad.json"
    p.write_text("this is not json {")
    state = load(p)
    assert state.files == {}


def test_load_invalid_json_preserves_corrupt_backup(tmp_path: Path):
    p = tmp_path / "bad.json"
    p.write_text("this is not json {", encoding="utf-8")

    state = load(p)

    assert state.files == {}
    assert not p.exists()
    backups = list(tmp_path.glob("bad.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "this is not json {"


def test_atomic_write_no_partial(tmp_path: Path, monkeypatch):
    p = tmp_path / "state.json"
    save(p, make_state())
    assert p.exists()
    assert not (tmp_path / "state.json.tmp").exists()


def test_save_handles_unicode(tmp_path: Path):
    p = tmp_path / "state.json"
    s = make_state()
    s.files["https://moodle/y"] = FileEntry(
        course_id=2,
        course_label="Übung mit ß",
        section_name="Aufgabenblätter",
        filename="übung.pdf",
        local_path="/tmp/ü.pdf",
        filesize=1,
        timemodified=1,
        downloaded_at=now_iso(),
        fileurl="https://moodle/y",
    )
    save(p, s)
    loaded = load(p)
    assert loaded.files["https://moodle/y"].course_label == "Übung mit ß"
