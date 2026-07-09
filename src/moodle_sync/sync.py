from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from moodle_sync.config import Config
from moodle_sync.downloader import (
    DownloadError,
    add_token,
    archive_existing,
    download_with_retries,
    resolve_target_path,
)
from moodle_sync.filters import matches
from moodle_sync.goodnotes import GoodnotesQueueError, enqueue_pdf
from moodle_sync.keychain import KeychainError, get_password
from moodle_sync.lockfile import LockFile
from moodle_sync.migration import migrate_unassigned_course_dirs
from moodle_sync.moodle import (
    InvalidTokenError,
    MoodleClient,
    MoodleError,
    MoodleFile,
)
from moodle_sync.notify import create_reminder, delete_old_reminders, notify
from moodle_sync.paths import DEFAULT_LOCK_PATH
from moodle_sync.state import FileEntry, LastRun, State, load as load_state, now_iso, save as save_state

log = logging.getLogger(__name__)

NO_CHANGE_MESSAGE = "Moodle geprüft: keine neuen Arbeitsblätter"
NO_CHANGE_DETAIL = "Alle konfigurierten Kurse wurden geprüft."
WORKSHEET_TITLE = "📚 Neue Arbeitsblätter"
WORKSHEET_NO_CHANGE_MESSAGE = "📚 Es sind keine neuen Arbeitsblätter vorhanden."
ASSIGNMENT_TITLE = "⚠️ Achtung, du hast in folgenden Kursen eine Abgabe"
ASSIGNMENT_NO_CHANGE_MESSAGE = "⚠️ Es sind keine neuen Abgaben vorhanden."
ASSIGNMENT_LOOKAHEAD_DAYS = 30
SECONDS_PER_DAY = 24 * 60 * 60


@dataclass
class FileInfo:
    """Detail-Info pro neu heruntergeladener Datei (für Reminder-Body)."""
    filename: str
    is_assignment: bool = False
    duedate: int | None = None  # unix timestamp
    assignment_name: str | None = None


@dataclass
class AssignmentInfo:
    name: str
    duedate: int | None = None  # unix timestamp


@dataclass(frozen=True)
class NotificationPayload:
    title: str
    body: str | None = None


@dataclass
class SyncResult:
    new_files: int = 0
    updated_files: int = 0
    skipped_files: int = 0
    errors: list[str] = field(default_factory=list)
    new_per_course: dict[str, int] = field(default_factory=dict)
    updated_per_course: dict[str, int] = field(default_factory=dict)
    # Detail-Tracking pro Kurs (ersetzt das alte new_filenames_per_course).
    new_files_per_course: dict[str, list[FileInfo]] = field(default_factory=dict)
    changed_files_per_course: dict[str, list[FileInfo]] = field(default_factory=dict)
    open_assignments_per_course: dict[str, list[AssignmentInfo]] = field(default_factory=dict)

    @property
    def new_filenames_per_course(self) -> dict[str, list[str]]:
        """Backwards-compat: gibt nur Filenames zurück, ohne Metadaten."""
        return {k: [fi.filename for fi in v] for k, v in self.new_files_per_course.items()}


def _format_notification(
    result: SyncResult,
    *,
    notify_when_no_changes: bool = False,
) -> tuple[str, str | None]:
    new_total = result.new_files
    updated_total = result.updated_files
    total = new_total + updated_total
    if total == 0:
        if notify_when_no_changes:
            return NO_CHANGE_MESSAGE, NO_CHANGE_DETAIL
        return "", None

    if new_total and not updated_total:
        course = next(iter(result.new_per_course))
        if new_total == 1:
            return f"1 neue Datei in {course}", None
        parts = ", ".join(f"{c} ({n})" for c, n in result.new_per_course.items())
        return f"{new_total} neue Dateien: {parts}", None

    if updated_total and not new_total:
        course = next(iter(result.updated_per_course))
        if updated_total == 1:
            return f"1 aktualisierte Datei in {course}", None
        parts = ", ".join(f"{c} ({n})" for c, n in result.updated_per_course.items())
        return f"{updated_total} aktualisierte Dateien: {parts}", None

    new_parts = ", ".join(f"{c} ({n})" for c, n in result.new_per_course.items())
    updated_parts = ", ".join(f"{c} ({n})" for c, n in result.updated_per_course.items())
    new_label = "Datei" if new_total == 1 else "Dateien"
    updated_label = "Datei" if updated_total == 1 else "Dateien"
    return (
        f"{new_total} neue {new_label} und {updated_total} aktualisierte {updated_label}: "
        f"neu {new_parts}; aktualisiert {updated_parts}",
        None,
    )


def _format_due(unix_ts: int | None) -> str | None:
    if not unix_ts or unix_ts <= 0:
        return None
    try:
        return datetime.fromtimestamp(unix_ts).strftime("%d.%m.%Y %H:%M")
    except (OSError, ValueError, OverflowError):
        return None


def _format_title_timestamp(unix_ts: int) -> str:
    return datetime.fromtimestamp(unix_ts).strftime("%d.%m.%y - %H:%M")


def _dated_title(title: str, run_ts: int) -> str:
    return f"{title} - {_format_title_timestamp(run_ts)}"


def _format_reminder_body(result: SyncResult) -> str:
    """Mehrzeilige Liste der neuen Dateinamen, gruppiert nach Kurs (alphabetisch).

    📅 markiert Abgabe-Files (mod_assign-Anhang oder Sektion mit mod_assign).
    📄 markiert reguläres Lehr-/Übungsmaterial.

    Beispiel-Output:
      DBS 1:
        📅 Abgabeblatt 7.pdf  (fällig 17.12.2025 12:00)
        📄 vorlesung01.pdf
      Rechnernetze SoSe26:
        📄 u14.pdf
    """
    lines: list[str] = []
    for course in sorted(result.new_files_per_course.keys()):
        lines.append(f"{course}:")
        infos = sorted(result.new_files_per_course[course], key=lambda fi: fi.filename)
        for fi in infos:
            if fi.is_assignment:
                due = _format_due(fi.duedate)
                if due:
                    lines.append(f"  📅 {fi.filename}  (fällig {due})")
                else:
                    lines.append(f"  📅 {fi.filename}")
            else:
                lines.append(f"  📄 {fi.filename}")
    return "\n".join(lines)


def _format_worksheet_body(result: SyncResult) -> str:
    lines: list[str] = []
    for course in sorted(result.changed_files_per_course.keys()):
        infos = sorted(result.changed_files_per_course[course], key=lambda fi: fi.filename)
        if not infos:
            continue
        lines.append(f"{course}:")
        for fi in infos:
            lines.append(f"  {fi.filename}")
    return "\n".join(lines)


def _format_worksheet_notification(result: SyncResult, *, run_ts: int) -> NotificationPayload:
    body = _format_worksheet_body(result)
    if not body:
        return NotificationPayload(_dated_title(WORKSHEET_NO_CHANGE_MESSAGE, run_ts))
    return NotificationPayload(_dated_title(WORKSHEET_TITLE, run_ts), body)


def _format_assignment_body(result: SyncResult) -> str:
    lines: list[str] = []
    items: list[tuple[int, str, AssignmentInfo]] = []
    for course, infos in result.open_assignments_per_course.items():
        for ai in infos:
            if ai.duedate is None:
                continue
            items.append((ai.duedate, course, ai))
    for _due_ts, course, ai in sorted(items, key=lambda item: (item[0], item[1], item[2].name)):
        due = _format_due(ai.duedate)
        if due:
            lines.append(f"{course}: {ai.name}, fällig {due}")
    return "\n".join(lines)


def _format_assignment_notification(result: SyncResult, *, run_ts: int) -> NotificationPayload:
    body = _format_assignment_body(result)
    if not body:
        return NotificationPayload(_dated_title(ASSIGNMENT_NO_CHANGE_MESSAGE, run_ts))
    return NotificationPayload(_dated_title(ASSIGNMENT_TITLE, run_ts), body)


def _assignment_name(raw: dict[str, Any]) -> str:
    name = str(raw.get("name") or "").strip()
    return name or "Unbenannte Abgabe"


def _assignment_duedate(raw: dict[str, Any]) -> int | None:
    try:
        due = int(raw.get("duedate", 0) or 0)
    except (TypeError, ValueError):
        return None
    return due if due > 0 else None


def _record_open_assignments(
    result: SyncResult,
    *,
    course_label: str,
    assignments: list[dict[str, Any]],
    now_ts: int,
) -> None:
    latest_due_ts = now_ts + ASSIGNMENT_LOOKAHEAD_DAYS * SECONDS_PER_DAY
    seen: set[tuple[str, int]] = set()
    for raw in assignments:
        if not isinstance(raw, dict):
            continue
        due = _assignment_duedate(raw)
        if due is None or due < now_ts or due > latest_due_ts:
            continue
        info = AssignmentInfo(name=_assignment_name(raw), duedate=due)
        key = (info.name, due)
        if key in seen:
            continue
        seen.add(key)
        result.open_assignments_per_course.setdefault(course_label, []).append(info)


def _send_payload(config: Config, payload: NotificationPayload) -> None:
    message = payload.body or payload.title
    if config.notifications.enabled:
        notify(payload.title, message, sound=config.notifications.sound)
    if config.notifications.reminders_enabled:
        create_reminder(
            payload.title,
            list_name=config.notifications.reminders_list,
            body=payload.body,
        )


def _send_sync_notifications(config: Config, result: SyncResult, *, run_ts: int) -> None:
    send_no_change = config.notifications.notify_when_no_changes and not result.errors

    worksheet_payload = _format_worksheet_notification(result, run_ts=run_ts)
    if worksheet_payload.body or send_no_change:
        _send_payload(config, worksheet_payload)

    assignment_payload = _format_assignment_notification(result, run_ts=run_ts)
    if assignment_payload.body or send_no_change:
        _send_payload(config, assignment_payload)


def _cleanup_old_reminders(config: Config) -> None:
    if not config.notifications.reminders_enabled:
        return
    if config.notifications.reminders_cleanup_days <= 0:
        return
    deleted = delete_old_reminders(
        config.notifications.reminders_list,
        older_than_days=config.notifications.reminders_cleanup_days,
    )
    if deleted:
        log.info("Deleted %d old reminder(s)", deleted)


def run_sync(
    config: Config,
    *,
    dry_run: bool = False,
    lock_path: Path | None = None,
) -> SyncResult:
    run_started = datetime.now().astimezone()
    started_at = run_started.isoformat(timespec="seconds")
    now_ts = int(run_started.timestamp())
    lock_path = lock_path or DEFAULT_LOCK_PATH
    result = SyncResult()

    with LockFile(lock_path):
        try:
            token = get_password(config.moodle.keychain_service, config.moodle.keychain_account)
        except KeychainError as exc:
            msg = f"Keychain access failed: {exc}"
            log.error(msg)
            result.errors.append(msg)
            _persist_run(config, started_at, result, "error")
            if config.notifications.enabled:
                notify(config.notifications.title, "Token aus Keychain konnte nicht gelesen werden",
                       subtitle="Fehler", sound=config.notifications.sound)
            return result

        client = MoodleClient(
            config.moodle.base_url,
            token,
            timeout=config.sync.download_timeout_sec,
            max_retries=config.sync.max_retries,
            backoff_sec=config.sync.retry_backoff_sec,
        )

        if not dry_run:
            migration = migrate_unassigned_course_dirs(config)
            for blocker in migration.blockers:
                log.warning("Unassigned course migration skipped: %s", blocker)
                result.errors.append(blocker)

        state = load_state(config.sync.state_path)

        # Path collision tracking — Path → fileurl
        path_owners: dict[Path, str] = {}
        for url, entry in state.files.items():
            try:
                path_owners[Path(entry.local_path)] = url
            except (TypeError, ValueError):
                continue

        for course in config.courses:
            log.info("Syncing course %s (id=%d)", course.label, course.course_id)
            try:
                assignments = client.assignments_for_course(course.course_id)
                _record_open_assignments(
                    result,
                    course_label=course.label,
                    assignments=assignments,
                    now_ts=now_ts,
                )
                files = client.list_course_files(course.course_id, assignments=assignments)
            except InvalidTokenError as exc:
                msg = f"Invalid token: {exc}"
                log.error(msg)
                result.errors.append(msg)
                _persist_run(config, started_at, result, "error")
                if config.notifications.enabled:
                    notify(config.notifications.title,
                           "Token ungültig — `moodle-sync doctor` ausführen",
                           subtitle="Fehler", sound=config.notifications.sound)
                return result
            except MoodleError as exc:
                msg = f"Course {course.label}: {exc}"
                log.error(msg)
                result.errors.append(msg)
                continue

            for mf in files:
                try:
                    if not matches(
                        filename=mf.filename,
                        section_name=mf.section_name,
                        mimetype=mf.mimetype,
                        flt=course.filter,
                    ):
                        continue
                    _process_file(
                        client_token=token,
                        config=config,
                        course_label=course.label,
                        course_semester=course.semester,
                        course_id=course.course_id,
                        mf=mf,
                        state=state,
                        path_owners=path_owners,
                        result=result,
                        dry_run=dry_run,
                    )
                except DownloadError as exc:
                    msg = f"{course.label}/{mf.filename}: {exc}"
                    log.error(msg)
                    result.errors.append(msg)

        if not dry_run:
            _persist_run(
                config,
                started_at,
                result,
                "ok" if not result.errors else "partial",
                state=state,
                save=False,
            )
            save_state(config.sync.state_path, state)
        else:
            _persist_run(config, started_at, result, "dry-run", state=state, save=False)

        if not dry_run:
            _send_sync_notifications(config, result, run_ts=now_ts)
            _cleanup_old_reminders(config)

    return result


def _process_file(
    *,
    client_token: str,
    config: Config,
    course_label: str,
    course_semester: str | None,
    course_id: int,
    mf: MoodleFile,
    state: State,
    path_owners: dict[Path, str],
    result: SyncResult,
    dry_run: bool,
) -> None:
    existing = state.files.get(mf.fileurl)

    if existing is not None and existing.timemodified == mf.timemodified:
        local = Path(existing.local_path)
        if local.exists():
            log.debug("[SKIP] %s/%s", course_label, mf.filename)
            result.skipped_files += 1
            return
        # local missing — re-download under existing path
        target = local
        action = "RE-DOWNLOAD"
    elif existing is not None and existing.timemodified < mf.timemodified:
        target = Path(existing.local_path)
        action = "UPDATE"
    else:
        target = resolve_target_path(
            inbox_dir=config.sync.inbox_dir,
            course_label=course_label,
            course_semester=course_semester,
            filename=mf.filename,
            section_name=mf.section_name,
            existing_paths=path_owners,
            own_url=mf.fileurl,
            create_dirs=not dry_run,
        )
        action = "NEW"

    log.info("[%s] %s -> %s", action, mf.filename, target)

    if dry_run:
        if action == "NEW":
            result.new_files += 1
            result.new_per_course[course_label] = result.new_per_course.get(course_label, 0) + 1
        elif action == "UPDATE":
            result.updated_files += 1
            result.updated_per_course[course_label] = result.updated_per_course.get(course_label, 0) + 1
        return

    if action == "UPDATE" and config.sync.on_update == "archive":
        archive_existing(target, existing.timemodified if existing else 0)

    download_url = add_token(mf.fileurl, client_token)
    download_with_retries(
        download_url,
        target,
        timeout=config.sync.download_timeout_sec,
        max_retries=config.sync.max_retries,
        backoff_sec=config.sync.retry_backoff_sec,
        expected_size=mf.filesize or None,
    )

    state.files[mf.fileurl] = FileEntry(
        course_id=course_id,
        course_label=course_label,
        section_name=mf.section_name,
        filename=mf.filename,
        local_path=str(target),
        filesize=mf.filesize,
        timemodified=mf.timemodified,
        downloaded_at=now_iso(),
        fileurl=mf.fileurl,
    )
    path_owners[target] = mf.fileurl

    if action == "NEW" or action == "RE-DOWNLOAD":
        result.new_files += 1
        result.new_per_course[course_label] = result.new_per_course.get(course_label, 0) + 1
        info = FileInfo(
            filename=mf.filename,
            is_assignment=mf.is_assignment,
            duedate=mf.duedate,
            assignment_name=mf.assignment_name,
        )
        result.new_files_per_course.setdefault(course_label, []).append(info)
        result.changed_files_per_course.setdefault(course_label, []).append(info)
        _enqueue_goodnotes_import(
            config=config,
            local_path=target,
            course_label=course_label,
            course_semester=course_semester,
            mf=mf,
            kind="new",
            result=result,
        )
    elif action == "UPDATE":
        result.updated_files += 1
        result.updated_per_course[course_label] = result.updated_per_course.get(course_label, 0) + 1
        result.changed_files_per_course.setdefault(course_label, []).append(FileInfo(
            filename=mf.filename,
            is_assignment=mf.is_assignment,
            duedate=mf.duedate,
            assignment_name=mf.assignment_name,
        ))
        _enqueue_goodnotes_import(
            config=config,
            local_path=target,
            course_label=course_label,
            course_semester=course_semester,
            mf=mf,
            kind="updated",
            result=result,
        )


def _enqueue_goodnotes_import(
    *,
    config: Config,
    local_path: Path,
    course_label: str,
    course_semester: str | None,
    mf: MoodleFile,
    kind: str,
    result: SyncResult,
) -> None:
    try:
        item = enqueue_pdf(
            config,
            local_path=local_path,
            course_label=course_label,
            course_semester=course_semester,
            filename=mf.filename,
            fileurl=mf.fileurl,
            timemodified=mf.timemodified,
            kind=kind,
        )
        if item is not None:
            log.info("[GOODNOTES] queued %s -> %s", mf.filename, item.goodnotes_folder)
    except GoodnotesQueueError as exc:
        msg = f"Goodnotes queue: {exc}"
        log.error(msg)
        result.errors.append(msg)


def _persist_run(
    config: Config,
    started_at: str,
    result: SyncResult,
    label: str,
    *,
    state: State | None = None,
    save: bool = True,
) -> None:
    if state is None:
        state = load_state(config.sync.state_path)
    state.last_run = LastRun(
        started_at=started_at,
        finished_at=now_iso(),
        result=label,
        new_files=result.new_files,
        updated_files=result.updated_files,
        skipped_files=result.skipped_files,
        errors=list(result.errors),
    )
    if save:
        save_state(config.sync.state_path, state)
