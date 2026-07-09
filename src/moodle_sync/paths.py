from __future__ import annotations

import os
import re
from pathlib import Path

HOME = Path.home()

DEFAULT_CONFIG_PATH = HOME / ".config" / "moodle-sync" / "config.toml"
DEFAULT_STATE_PATH = HOME / "Library" / "Application Support" / "moodle-sync" / "state.json"
DEFAULT_LOCK_PATH = HOME / "Library" / "Application Support" / "moodle-sync" / ".lock"
DEFAULT_LOG_DIR = HOME / "Library" / "Logs" / "moodle-sync"
DEFAULT_LOG_PATH = DEFAULT_LOG_DIR / "sync.log"
DEFAULT_LAUNCHD_OUT = DEFAULT_LOG_DIR / "launchd.out.log"
DEFAULT_LAUNCHD_ERR = DEFAULT_LOG_DIR / "launchd.err.log"
ICLOUD_DRIVE_DIR = HOME / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
OLD_DEFAULT_INBOX_DIR = HOME / "Documents" / "Moodle-Inbox"
DEFAULT_INBOX_DIR = ICLOUD_DRIVE_DIR / "Moodle Arbeitsblätter"
DEFAULT_INBOX_DIR_CONFIG = "~/Library/Mobile Documents/com~apple~CloudDocs/Moodle Arbeitsblätter"
DEFAULT_LAUNCH_AGENT = HOME / "Library" / "LaunchAgents" / "moodle-sync.plist"
UNASSIGNED_DIR_NAME = "Keine Zuordnung"

LAUNCHD_LABEL = "moodle-sync"

_INVALID_CHARS = re.compile(r'[\x00/\\:\*\?"<>\|]')
_LEADING_DOTS = re.compile(r"^\.+")
MAX_COMPONENT_LEN = 200


def expand(path: str | os.PathLike[str]) -> Path:
    return Path(os.path.expanduser(os.fspath(path))).resolve(strict=False)


def sanitize_path_component(name: str) -> str:
    """Make a string safe to use as a single path component on macOS.

    Removes path separators, control chars, leading dots, and trims length.
    Preserves Unicode (Umlaute) — APFS handles UTF-8 natively.
    """
    s = name.strip()
    s = _INVALID_CHARS.sub("-", s)
    s = _LEADING_DOTS.sub("", s)
    s = s.strip(" .")
    if not s:
        s = "_"
    if len(s) > MAX_COMPONENT_LEN:
        # preserve extension if present
        stem, dot, ext = s.rpartition(".")
        if dot and len(ext) <= 10:
            keep = MAX_COMPONENT_LEN - len(ext) - 1
            s = stem[:keep] + "." + ext
        else:
            s = s[:MAX_COMPONENT_LEN]
    return s


def course_dir(
    inbox_dir: Path,
    course_label: str,
    semester: str | None = None,
) -> Path:
    base = expand(inbox_dir)
    course_part = sanitize_path_component(course_label)
    if semester:
        return base / sanitize_path_component(semester) / course_part
    return base / sanitize_path_component(UNASSIGNED_DIR_NAME) / course_part


def legacy_unassigned_course_dir(inbox_dir: Path, course_label: str) -> Path:
    """Return the pre-`Keine Zuordnung` folder for an unassigned course."""
    return expand(inbox_dir) / sanitize_path_component(course_label)


def ensure_dir(path: Path) -> Path:
    path = expand(path)
    path.mkdir(parents=True, exist_ok=True)
    return path
