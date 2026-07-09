from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from moodle_sync.paths import ensure_dir, expand

STATE_VERSION = 1


@dataclass
class FileEntry:
    course_id: int
    course_label: str
    section_name: str
    filename: str
    local_path: str
    filesize: int
    timemodified: int
    downloaded_at: str
    fileurl: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LastRun:
    started_at: str
    finished_at: str
    result: str
    new_files: int = 0
    updated_files: int = 0
    skipped_files: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class State:
    version: int = STATE_VERSION
    files: dict[str, FileEntry] = field(default_factory=dict)
    last_run: LastRun | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "files": {k: v.to_dict() for k, v in self.files.items()},
            "last_run": asdict(self.last_run) if self.last_run else None,
        }


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _corrupt_backup_path(path: Path) -> Path:
    timestamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.corrupt-{timestamp}")
    counter = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.corrupt-{timestamp}.{counter}")
        counter += 1
    return candidate


def _backup_corrupt_state(path: Path) -> Path | None:
    try:
        backup = _corrupt_backup_path(path)
        path.replace(backup)
        return backup
    except OSError:
        return None


def load(path: str | Path) -> State:
    p = expand(path)
    if not p.exists():
        return State()
    try:
        with p.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        _backup_corrupt_state(p)
        return State()
    if not isinstance(data, dict):
        return State()

    files_raw = data.get("files") or {}
    files: dict[str, FileEntry] = {}
    for k, v in files_raw.items():
        try:
            files[k] = FileEntry(
                course_id=int(v["course_id"]),
                course_label=str(v["course_label"]),
                section_name=str(v.get("section_name", "")),
                filename=str(v["filename"]),
                local_path=str(v["local_path"]),
                filesize=int(v.get("filesize", 0)),
                timemodified=int(v.get("timemodified", 0)),
                downloaded_at=str(v.get("downloaded_at", "")),
                fileurl=str(v.get("fileurl", k)),
            )
        except (KeyError, ValueError, TypeError):
            continue

    last_run_raw = data.get("last_run")
    last_run = None
    if isinstance(last_run_raw, dict):
        try:
            last_run = LastRun(
                started_at=str(last_run_raw.get("started_at", "")),
                finished_at=str(last_run_raw.get("finished_at", "")),
                result=str(last_run_raw.get("result", "")),
                new_files=int(last_run_raw.get("new_files", 0)),
                updated_files=int(last_run_raw.get("updated_files", 0)),
                skipped_files=int(last_run_raw.get("skipped_files", 0)),
                errors=list(last_run_raw.get("errors", []) or []),
            )
        except (ValueError, TypeError):
            last_run = None

    return State(
        version=int(data.get("version", STATE_VERSION)),
        files=files,
        last_run=last_run,
    )


def save(path: str | Path, state: State) -> None:
    p = expand(path)
    ensure_dir(p.parent)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(state.to_dict(), f, indent=2, ensure_ascii=False)
    os.replace(tmp, p)
