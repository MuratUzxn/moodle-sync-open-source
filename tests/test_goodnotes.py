from __future__ import annotations

import json
from pathlib import Path

import pytest

from moodle_sync.config import Config, GoodnotesImportConfig, MoodleConfig, SyncConfig
from moodle_sync.goodnotes import (
    MARKER_FILE_NAME,
    GoodnotesQueueError,
    clear_queue,
    enqueue_pdf,
    files_dir,
    goodnotes_folder,
    load_queue,
    mark_imported,
    mark_imported_from_results,
    queue_file,
    stable_item_id,
)


def make_config(tmp_path: Path, *, include_updates: str = "versioned_copy") -> Config:
    inbox = tmp_path / "inbox"
    return Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(inbox_dir=inbox),
        goodnotes_import=GoodnotesImportConfig(
            enabled=True,
            queue_dir=inbox / ".goodnotes-import",
            include_updates=include_updates,
        ),
    )


def test_goodnotes_folder_mirrors_semester_and_course():
    assert goodnotes_folder("Analysis I", "SoSe26") == "SoSe26/Analysis I"
    assert goodnotes_folder("Analysis I", None) == "Keine Zuordnung/Analysis I"


def test_stable_item_id_uses_fileurl_and_timemodified():
    one = stable_item_id("https://m/file.pdf", 1)
    two = stable_item_id("https://m/file.pdf", 2)
    assert one == stable_item_id("https://m/file.pdf", 1)
    assert one != two


def test_enqueue_pdf_writes_queue_and_staging_copy(tmp_path: Path):
    cfg = make_config(tmp_path)
    source = tmp_path / "blatt.pdf"
    source.write_bytes(b"pdf")

    item = enqueue_pdf(
        cfg,
        local_path=source,
        course_label="Analysis",
        course_semester="SoSe26",
        filename="blatt.pdf",
        fileurl="https://m/file.pdf",
        timemodified=1,
        kind="new",
    )

    assert item is not None
    assert item.status == "pending"
    assert item.goodnotes_folder == "SoSe26/Analysis"
    assert item.kind == "new"
    assert Path(item.mac_path).read_bytes() == b"pdf"

    raw = json.loads(queue_file(cfg.goodnotes_import.queue_dir).read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert raw["items"][0]["id"] == item.id
    assert raw["items"][0]["staging_path"].endswith("blatt.pdf")


def test_enqueue_pdf_deduplicates_same_moodle_file(tmp_path: Path):
    cfg = make_config(tmp_path)
    source = tmp_path / "blatt.pdf"
    source.write_bytes(b"pdf")
    kwargs = dict(
        config=cfg,
        local_path=source,
        course_label="Analysis",
        course_semester="SoSe26",
        filename="blatt.pdf",
        fileurl="https://m/file.pdf",
        timemodified=1,
        kind="new",
    )

    first = enqueue_pdf(**kwargs)
    second = enqueue_pdf(**kwargs)

    queue = load_queue(cfg.goodnotes_import.queue_dir)
    assert first is not None
    assert second is not None
    assert first.id == second.id
    assert len(queue.items) == 1


def test_enqueue_updated_pdf_can_be_skipped(tmp_path: Path):
    cfg = make_config(tmp_path, include_updates="skip")
    source = tmp_path / "blatt.pdf"
    source.write_bytes(b"pdf")

    item = enqueue_pdf(
        cfg,
        local_path=source,
        course_label="Analysis",
        course_semester="SoSe26",
        filename="blatt.pdf",
        fileurl="https://m/file.pdf",
        timemodified=2,
        kind="updated",
    )

    assert item is None
    assert not queue_file(cfg.goodnotes_import.queue_dir).exists()


def test_mark_imported_and_clear_queue(tmp_path: Path):
    cfg = make_config(tmp_path)
    source = tmp_path / "blatt.pdf"
    source.write_bytes(b"pdf")
    item = enqueue_pdf(
        cfg,
        local_path=source,
        course_label="Analysis",
        course_semester=None,
        filename="blatt.pdf",
        fileurl="https://m/file.pdf",
        timemodified=1,
        kind="new",
    )
    assert item is not None

    assert mark_imported(cfg.goodnotes_import.queue_dir, {item.id}) == 1
    queue = load_queue(cfg.goodnotes_import.queue_dir)
    assert queue.items[0].status == "imported"
    assert queue.items[0].imported_at is not None

    assert clear_queue(cfg.goodnotes_import.queue_dir) == 1
    assert load_queue(cfg.goodnotes_import.queue_dir).items == []


def test_clear_queue_refuses_files_dir_without_marker(tmp_path: Path):
    cfg = make_config(tmp_path)
    qdir = cfg.goodnotes_import.queue_dir
    fdir = files_dir(qdir)
    fdir.mkdir(parents=True)
    (fdir / "important.txt").write_text("not ours", encoding="utf-8")

    with pytest.raises(GoodnotesQueueError):
        clear_queue(qdir)

    assert (fdir / "important.txt").exists()


def test_enqueue_writes_marker_and_clear_queue_succeeds(tmp_path: Path):
    cfg = make_config(tmp_path)
    source = tmp_path / "blatt.pdf"
    source.write_bytes(b"pdf")
    enqueue_pdf(
        cfg,
        local_path=source,
        course_label="Analysis",
        course_semester=None,
        filename="blatt.pdf",
        fileurl="https://m/file.pdf",
        timemodified=1,
        kind="new",
    )

    qdir = cfg.goodnotes_import.queue_dir
    assert (files_dir(qdir) / MARKER_FILE_NAME).exists()
    clear_queue(qdir)
    assert not files_dir(qdir).exists()


def test_mark_imported_from_results(tmp_path: Path):
    cfg = make_config(tmp_path)
    source = tmp_path / "blatt.pdf"
    source.write_bytes(b"pdf")
    item = enqueue_pdf(
        cfg,
        local_path=source,
        course_label="Analysis",
        course_semester=None,
        filename="blatt.pdf",
        fileurl="https://m/file.pdf",
        timemodified=1,
        kind="new",
    )
    assert item is not None

    results = cfg.goodnotes_import.queue_dir / "import-results.json"
    results.write_text(json.dumps({"imported": [item.id]}), encoding="utf-8")

    assert mark_imported_from_results(cfg.goodnotes_import.queue_dir) == 1
    assert load_queue(cfg.goodnotes_import.queue_dir).items[0].status == "imported"
