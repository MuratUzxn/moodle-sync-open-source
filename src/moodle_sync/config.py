from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from moodle_sync.filters import Filter
from moodle_sync.paths import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_INBOX_DIR,
    DEFAULT_LOG_PATH,
    DEFAULT_STATE_PATH,
    expand,
    sanitize_path_component,
)

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_SEMESTER_RE = re.compile(r"^[\wÄÖÜäöüß][\wÄÖÜäöüß ._-]{0,79}$")


class ConfigError(ValueError):
    pass


def _parse_bool(raw: object, field_name: str) -> bool:
    if isinstance(raw, bool):
        return raw
    raise ConfigError(f"{field_name} must be true or false")


def _parse_nonnegative_int(raw: object, field_name: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ConfigError(f"{field_name} must be an integer >= 0")
    if raw < 0:
        raise ConfigError(f"{field_name} must be an integer >= 0")
    return raw


def parse_semester(raw: object, field_name: str = "semester") -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ConfigError(f"{field_name} must be a string")
    value = raw.strip()
    if not value:
        raise ConfigError(f"{field_name} must be non-empty when set")
    if not _SEMESTER_RE.match(value) or sanitize_path_component(value) != value:
        raise ConfigError(
            f"{field_name} must be a safe folder name like 'SoSe26' or 'WS25-26'"
        )
    return value


@dataclass
class CourseConfig:
    course_id: int
    label: str
    filter: Filter
    semester: str | None = None


@dataclass
class MoodleConfig:
    base_url: str
    keychain_service: str = "moodle-sync"
    keychain_account: str = ""


@dataclass
class ScheduleConfig:
    times: list[tuple[int, int]] = field(default_factory=lambda: [(7, 0), (19, 0)])

    def as_strings(self) -> list[str]:
        return [f"{h:02d}:{m:02d}" for h, m in self.times]


@dataclass
class SyncConfig:
    inbox_dir: Path = DEFAULT_INBOX_DIR
    state_path: Path = DEFAULT_STATE_PATH
    log_path: Path = DEFAULT_LOG_PATH
    download_timeout_sec: int = 120
    max_retries: int = 3
    retry_backoff_sec: int = 30
    on_update: str = "archive"  # "archive" | "overwrite"
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)


@dataclass
class NotificationsConfig:
    enabled: bool = True
    sound: str | None = "Glass"
    title: str = "Moodle-Sync"
    notify_when_no_changes: bool = False
    # Apple-Reminder anlegen (synct via iCloud auf iPhone + iPad).
    reminders_enabled: bool = False
    reminders_list: str = "Moodle Sync"
    reminders_cleanup_days: int = 7


@dataclass
class GoodnotesImportConfig:
    enabled: bool = False
    queue_dir: Path = DEFAULT_INBOX_DIR / ".goodnotes-import"
    mode: str = "ipad_shortcut"
    destination_policy: str = "mirror_course_folders"
    include_updates: str = "versioned_copy"


@dataclass
class Config:
    moodle: MoodleConfig
    sync: SyncConfig = field(default_factory=SyncConfig)
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)
    goodnotes_import: GoodnotesImportConfig = field(default_factory=GoodnotesImportConfig)
    courses: list[CourseConfig] = field(default_factory=list)
    config_path: Path = DEFAULT_CONFIG_PATH


def _parse_filter(raw: object) -> Filter:
    if isinstance(raw, str):
        if raw == "all_pdfs":
            return Filter()
        raise ConfigError(f"Unknown filter shorthand: {raw!r}")
    if not isinstance(raw, dict):
        raise ConfigError(f"filter must be a string or table, got {type(raw).__name__}")

    fname = raw.get("filename_patterns")
    sect = raw.get("section_patterns")
    if fname is not None and not (isinstance(fname, list) and all(isinstance(p, str) for p in fname)):
        raise ConfigError("filename_patterns must be a list of strings")
    if sect is not None and not (isinstance(sect, list) and all(isinstance(p, str) for p in sect)):
        raise ConfigError("section_patterns must be a list of strings")
    combine = raw.get("combine", "and")
    if combine not in ("and", "or"):
        raise ConfigError("courses.filter.combine must be 'and' or 'or'")

    return Filter(
        require_pdf=_parse_bool(raw.get("require_pdf", True), "courses.filter.require_pdf"),
        filename_patterns=tuple(fname) if fname else None,
        section_patterns=tuple(sect) if sect else None,
        case_insensitive=_parse_bool(raw.get("case_insensitive", True), "courses.filter.case_insensitive"),
        combine=combine,
    )


def _parse_schedule(raw: object) -> ScheduleConfig:
    if raw is None:
        return ScheduleConfig()
    if not isinstance(raw, dict):
        raise ConfigError("[sync.schedule] must be a table")
    times_raw = raw.get("times")
    if times_raw is None:
        return ScheduleConfig()
    if not isinstance(times_raw, list) or not times_raw:
        raise ConfigError("sync.schedule.times must be a non-empty list of 'HH:MM' strings")
    parsed: list[tuple[int, int]] = []
    for t in times_raw:
        if not isinstance(t, str):
            raise ConfigError(f"sync.schedule.times entries must be strings, got {type(t).__name__}")
        m = _TIME_RE.match(t.strip())
        if not m:
            raise ConfigError(f"sync.schedule.times: invalid time {t!r} (expected 'HH:MM')")
        hour = int(m.group(1))
        minute = int(m.group(2))
        if not (0 <= hour <= 23):
            raise ConfigError(f"sync.schedule.times: hour out of range in {t!r}")
        if not (0 <= minute <= 59):
            raise ConfigError(f"sync.schedule.times: minute out of range in {t!r}")
        parsed.append((hour, minute))
    return ScheduleConfig(times=parsed)


def _parse_courses(raw_list: object) -> list[CourseConfig]:
    if not isinstance(raw_list, list):
        raise ConfigError("[[courses]] section must be a list")
    out: list[CourseConfig] = []
    seen_ids: set[int] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, dict):
            raise ConfigError(f"courses[{idx}] must be a table")
        if "course_id" not in raw or "label" not in raw:
            raise ConfigError(f"courses[{idx}]: course_id and label are required")
        cid = raw["course_id"]
        if not isinstance(cid, int):
            raise ConfigError(f"courses[{idx}].course_id must be an integer")
        if cid in seen_ids:
            raise ConfigError(f"Duplicate course_id: {cid}")
        seen_ids.add(cid)
        label = str(raw["label"]).strip()
        if not label:
            raise ConfigError(f"courses[{idx}].label must be non-empty")
        flt_raw = raw.get("filter", "all_pdfs")
        semester = parse_semester(raw.get("semester"), f"courses[{idx}].semester")
        out.append(CourseConfig(
            course_id=cid,
            label=label,
            filter=_parse_filter(flt_raw),
            semester=semester,
        ))
    return out


def load(path: str | Path | None = None) -> Config:
    cfg_path = expand(path) if path else DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        raise ConfigError(
            f"Config file not found: {cfg_path}. Run `moodle-sync init` to create it."
        )
    with cfg_path.open("rb") as f:
        data = tomllib.load(f)

    moodle_raw = data.get("moodle")
    if not isinstance(moodle_raw, dict) or "base_url" not in moodle_raw:
        raise ConfigError("[moodle] section with base_url is required")
    base_url = str(moodle_raw["base_url"]).rstrip("/")
    moodle = MoodleConfig(
        base_url=base_url,
        keychain_service=str(moodle_raw.get("keychain_service", "moodle-sync")),
        keychain_account=str(moodle_raw.get("keychain_account", "")),
    )

    sync_raw = data.get("sync", {}) or {}
    schedule = _parse_schedule(sync_raw.get("schedule"))
    sync = SyncConfig(
        inbox_dir=expand(sync_raw.get("inbox_dir", DEFAULT_INBOX_DIR)),
        state_path=expand(sync_raw.get("state_path", DEFAULT_STATE_PATH)),
        log_path=expand(sync_raw.get("log_path", DEFAULT_LOG_PATH)),
        download_timeout_sec=int(sync_raw.get("download_timeout_sec", 120)),
        max_retries=int(sync_raw.get("max_retries", 3)),
        retry_backoff_sec=int(sync_raw.get("retry_backoff_sec", 30)),
        on_update=str(sync_raw.get("on_update", "archive")),
        schedule=schedule,
    )
    if sync.on_update not in ("archive", "overwrite"):
        raise ConfigError("sync.on_update must be 'archive' or 'overwrite'")

    notif_raw = data.get("notifications", {}) or {}
    notifications = NotificationsConfig(
        enabled=_parse_bool(notif_raw.get("enabled", True), "notifications.enabled"),
        sound=notif_raw.get("sound", "Glass"),
        title=str(notif_raw.get("title", "Moodle-Sync")),
        notify_when_no_changes=_parse_bool(
            notif_raw.get("notify_when_no_changes", False),
            "notifications.notify_when_no_changes",
        ),
        reminders_enabled=_parse_bool(
            notif_raw.get("reminders_enabled", False),
            "notifications.reminders_enabled",
        ),
        reminders_list=str(notif_raw.get("reminders_list", "Moodle Sync")),
        reminders_cleanup_days=_parse_nonnegative_int(
            notif_raw.get("reminders_cleanup_days", 7),
            "notifications.reminders_cleanup_days",
        ),
    )

    goodnotes_raw = data.get("goodnotes_import", {}) or {}
    if not isinstance(goodnotes_raw, dict):
        raise ConfigError("[goodnotes_import] must be a table")
    goodnotes_import = GoodnotesImportConfig(
        enabled=_parse_bool(
            goodnotes_raw.get("enabled", False),
            "goodnotes_import.enabled",
        ),
        queue_dir=expand(goodnotes_raw.get("queue_dir", sync.inbox_dir / ".goodnotes-import")),
        mode=str(goodnotes_raw.get("mode", "ipad_shortcut")),
        destination_policy=str(goodnotes_raw.get("destination_policy", "mirror_course_folders")),
        include_updates=str(goodnotes_raw.get("include_updates", "versioned_copy")),
    )
    if goodnotes_import.mode != "ipad_shortcut":
        raise ConfigError("goodnotes_import.mode must be 'ipad_shortcut'")
    if goodnotes_import.destination_policy != "mirror_course_folders":
        raise ConfigError("goodnotes_import.destination_policy must be 'mirror_course_folders'")
    if goodnotes_import.include_updates not in ("versioned_copy", "skip"):
        raise ConfigError("goodnotes_import.include_updates must be 'versioned_copy' or 'skip'")

    courses = _parse_courses(data.get("courses", []))

    return Config(
        moodle=moodle,
        sync=sync,
        notifications=notifications,
        goodnotes_import=goodnotes_import,
        courses=courses,
        config_path=cfg_path,
    )
