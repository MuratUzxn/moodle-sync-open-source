from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from moodle_sync.config import Config
from moodle_sync.paths import (
    ICLOUD_DRIVE_DIR,
    UNASSIGNED_DIR_NAME,
    ensure_dir,
    expand,
    sanitize_path_component,
)
from moodle_sync.state import now_iso

QUEUE_VERSION = 1
QUEUE_FILE_NAME = "queue.json"
IMPORT_RESULTS_FILE_NAME = "import-results.json"
FILES_DIR_NAME = "files"
MARKER_FILE_NAME = ".moodle-sync-files"


class GoodnotesQueueError(RuntimeError):
    pass


@dataclass
class QueueItem:
    id: str
    status: str
    staging_path: str
    goodnotes_folder: str
    title: str
    kind: str
    source_path: str
    mac_path: str
    created_at: str
    imported_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Queue:
    version: int = QUEUE_VERSION
    updated_at: str = ""
    items: list[QueueItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "updated_at": self.updated_at,
            "items": [item.to_dict() for item in self.items],
        }


def queue_file(queue_dir: str | Path) -> Path:
    return expand(queue_dir) / QUEUE_FILE_NAME


def import_results_file(queue_dir: str | Path) -> Path:
    return expand(queue_dir) / IMPORT_RESULTS_FILE_NAME


def files_dir(queue_dir: str | Path) -> Path:
    return expand(queue_dir) / FILES_DIR_NAME


def _ensure_files_dir(queue_dir: str | Path) -> Path:
    """Create the staging dir and tag it with a marker so clear_queue() can verify ownership."""
    fdir = ensure_dir(files_dir(queue_dir))
    marker = fdir / MARKER_FILE_NAME
    if not marker.exists():
        try:
            marker.write_text("moodle-sync goodnotes staging\n", encoding="utf-8")
        except OSError as exc:
            raise GoodnotesQueueError(f"Cannot write Goodnotes marker: {exc}") from exc
    return fdir


def goodnotes_folder(course_label: str, course_semester: str | None) -> str:
    parts = [
        sanitize_path_component(course_semester or UNASSIGNED_DIR_NAME),
        sanitize_path_component(course_label),
    ]
    return "/".join(parts)


def stable_item_id(fileurl: str, timemodified: int) -> str:
    digest = hashlib.sha256(f"{fileurl}|{timemodified}".encode("utf-8")).hexdigest()
    return digest[:16]


def _path_for_shortcuts(path: Path) -> str:
    path = expand(path)
    try:
        return str(path.relative_to(ICLOUD_DRIVE_DIR))
    except ValueError:
        return str(path)


def _load_item(raw: object) -> QueueItem | None:
    if not isinstance(raw, dict):
        return None
    try:
        return QueueItem(
            id=str(raw["id"]),
            status=str(raw.get("status", "pending")),
            staging_path=str(raw["staging_path"]),
            goodnotes_folder=str(raw["goodnotes_folder"]),
            title=str(raw["title"]),
            kind=str(raw.get("kind", "new")),
            source_path=str(raw.get("source_path", "")),
            mac_path=str(raw.get("mac_path", "")),
            created_at=str(raw.get("created_at", "")),
            imported_at=(
                str(raw["imported_at"])
                if raw.get("imported_at") is not None
                else None
            ),
        )
    except (KeyError, TypeError, ValueError):
        return None


def load_queue(queue_dir: str | Path) -> Queue:
    p = queue_file(queue_dir)
    if not p.exists():
        return Queue(updated_at="")
    try:
        with p.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        raise GoodnotesQueueError(f"Goodnotes queue is not valid JSON: {p}")
    except OSError as exc:
        raise GoodnotesQueueError(f"Goodnotes queue cannot be read: {exc}") from exc

    raw_items = data.get("items", []) if isinstance(data, dict) else []
    items = [_load_item(item) for item in raw_items]
    return Queue(
        version=int(data.get("version", QUEUE_VERSION)) if isinstance(data, dict) else QUEUE_VERSION,
        updated_at=str(data.get("updated_at", "")) if isinstance(data, dict) else "",
        items=[item for item in items if item is not None],
    )


def save_queue(queue_dir: str | Path, queue: Queue) -> None:
    p = queue_file(queue_dir)
    ensure_dir(p.parent)
    queue.updated_at = now_iso()
    tmp = p.with_suffix(p.suffix + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(queue.to_dict(), f, indent=2, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError as exc:
        raise GoodnotesQueueError(f"Goodnotes queue cannot be written: {exc}") from exc


def _staging_path(queue_dir: Path, folder: str, item_id: str, title: str) -> Path:
    safe_title = sanitize_path_component(title)
    folder_parts = [sanitize_path_component(part) for part in folder.split("/") if part]
    return files_dir(queue_dir).joinpath(*folder_parts, f"{item_id}-{safe_title}")


def enqueue_pdf(
    config: Config,
    *,
    local_path: str | Path,
    course_label: str,
    course_semester: str | None,
    filename: str,
    fileurl: str,
    timemodified: int,
    kind: str,
) -> QueueItem | None:
    gn = config.goodnotes_import
    if not gn.enabled:
        return None
    if kind == "updated" and gn.include_updates == "skip":
        return None

    qdir = expand(gn.queue_dir)
    source = expand(local_path)
    if not source.exists():
        raise GoodnotesQueueError(f"Cannot stage missing file: {source}")

    queue = load_queue(qdir)
    item_id = stable_item_id(fileurl, timemodified)
    existing = next((item for item in queue.items if item.id == item_id), None)
    folder = goodnotes_folder(course_label, course_semester)
    staging = _staging_path(qdir, folder, item_id, filename)

    if existing is not None:
        if existing.status == "pending" and not staging.exists():
            _ensure_files_dir(qdir)
            ensure_dir(staging.parent)
            shutil.copy2(source, staging)
            existing.mac_path = str(staging)
            existing.staging_path = _path_for_shortcuts(staging)
            existing.source_path = str(source)
            save_queue(qdir, queue)
        return existing

    try:
        _ensure_files_dir(qdir)
        ensure_dir(staging.parent)
        shutil.copy2(source, staging)
    except OSError as exc:
        raise GoodnotesQueueError(f"Cannot stage Goodnotes import file: {exc}") from exc

    item = QueueItem(
        id=item_id,
        status="pending",
        staging_path=_path_for_shortcuts(staging),
        goodnotes_folder=folder,
        title=filename,
        kind=kind,
        source_path=str(source),
        mac_path=str(staging),
        created_at=now_iso(),
    )
    queue.items.append(item)
    save_queue(qdir, queue)
    return item


def clear_queue(queue_dir: str | Path) -> int:
    qdir = expand(queue_dir)
    queue = load_queue(qdir)
    count = len(queue.items)
    staged = files_dir(qdir)
    if staged.exists():
        # Refuse to rmtree a `files/` dir we did not create; this guards against config
        # mistakes where queue_dir points at a folder containing unrelated user data.
        if not (staged / MARKER_FILE_NAME).exists():
            raise GoodnotesQueueError(
                f"Refusing to delete {staged}: missing marker {MARKER_FILE_NAME}. "
                "This directory was not created by moodle-sync; remove it manually if intended."
            )
        shutil.rmtree(staged)
    save_queue(qdir, Queue())
    return count


def mark_imported(queue_dir: str | Path, item_ids: set[str] | None = None) -> int:
    queue = load_queue(queue_dir)
    changed = 0
    imported_at = now_iso()
    for item in queue.items:
        if item.status == "imported":
            continue
        if item_ids is None or item.id in item_ids:
            item.status = "imported"
            item.imported_at = imported_at
            changed += 1
    if changed:
        save_queue(queue_dir, queue)
    return changed


def _ids_from_import_results(raw: object) -> set[str]:
    ids: set[str] = set()
    if isinstance(raw, dict):
        imported = raw.get("imported")
        if isinstance(imported, list):
            ids.update(str(item_id) for item_id in imported)
        items = raw.get("items")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                status = str(item.get("status", "")).lower()
                if status in ("imported", "success", "succeeded"):
                    item_id = item.get("id")
                    if item_id:
                        ids.add(str(item_id))
    return ids


def mark_imported_from_results(queue_dir: str | Path) -> int:
    p = import_results_file(queue_dir)
    if not p.exists():
        return 0
    try:
        with p.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        raise GoodnotesQueueError(f"Goodnotes import results are not valid JSON: {p}")
    except OSError as exc:
        raise GoodnotesQueueError(f"Goodnotes import results cannot be read: {exc}") from exc
    ids = _ids_from_import_results(data)
    if not ids:
        return 0
    return mark_imported(queue_dir, ids)


def queue_counts(queue: Queue) -> dict[str, int]:
    counts = {"total": len(queue.items), "pending": 0, "imported": 0}
    for item in queue.items:
        if item.status == "pending":
            counts["pending"] += 1
        elif item.status == "imported":
            counts["imported"] += 1
    return counts
