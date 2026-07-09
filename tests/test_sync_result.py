"""Tests für SyncResult-Tracking + _format_reminder_body."""
from datetime import datetime

from moodle_sync.sync import (
    ASSIGNMENT_NO_CHANGE_MESSAGE,
    ASSIGNMENT_TITLE,
    AssignmentInfo,
    FileInfo,
    NO_CHANGE_DETAIL,
    NO_CHANGE_MESSAGE,
    SyncResult,
    WORKSHEET_NO_CHANGE_MESSAGE,
    WORKSHEET_TITLE,
    _format_assignment_notification,
    _format_due,
    _format_notification,
    _format_reminder_body,
    _format_worksheet_notification,
    _process_file,
    _record_open_assignments,
    run_sync,
)
from moodle_sync.config import (
    Config,
    CourseConfig,
    GoodnotesImportConfig,
    MoodleConfig,
    NotificationsConfig,
    SyncConfig,
)
from moodle_sync.goodnotes import load_queue
from moodle_sync.moodle import MoodleFile
from moodle_sync.paths import UNASSIGNED_DIR_NAME
from moodle_sync.state import State, load as load_state
from moodle_sync.filters import Filter

RUN_TS = int(datetime(2026, 5, 6, 22, 0).timestamp())
RUN_STAMP = "06.05.26 - 22:00"


def dated(title: str) -> str:
    return f"{title} - {RUN_STAMP}"


def assert_dated_title(title: str, base: str) -> None:
    assert title.startswith(f"{base} - ")


def test_new_files_per_course_initialized_empty():
    r = SyncResult()
    assert r.new_files_per_course == {}
    assert r.updated_per_course == {}


def test_new_filenames_per_course_property_compat():
    """Backwards-compat-property liefert nur Filenames."""
    r = SyncResult()
    r.new_files_per_course["X"] = [FileInfo(filename="a.pdf"), FileInfo(filename="b.pdf")]
    assert r.new_filenames_per_course == {"X": ["a.pdf", "b.pdf"]}


def test_format_reminder_body_empty():
    assert _format_reminder_body(SyncResult()) == ""


def test_format_reminder_body_single_regular_file():
    r = SyncResult()
    r.new_files_per_course["AuD"] = [FileInfo(filename="blatt01.pdf")]
    assert _format_reminder_body(r) == "AuD:\n  📄 blatt01.pdf"


def test_format_reminder_body_assignment_with_duedate():
    r = SyncResult()
    # 17.12.2025 12:00 lokal → unix timestamp
    due = int(datetime(2025, 12, 17, 12, 0).timestamp())
    r.new_files_per_course["DBS 1"] = [FileInfo(
        filename="Abgabeblatt 7.pdf",
        is_assignment=True,
        duedate=due,
        assignment_name="Abgabeblatt 7",
    )]
    body = _format_reminder_body(r)
    assert "📅 Abgabeblatt 7.pdf" in body
    assert "fällig 17.12.2025 12:00" in body


def test_format_reminder_body_assignment_without_duedate():
    r = SyncResult()
    r.new_files_per_course["X"] = [FileInfo(filename="a.pdf", is_assignment=True, duedate=None)]
    body = _format_reminder_body(r)
    assert body == "X:\n  📅 a.pdf"


def test_format_reminder_body_mixed_courses_sorted():
    r = SyncResult()
    due = int(datetime(2026, 6, 7, 23, 59).timestamp())
    r.new_files_per_course["Rechnernetze SoSe26"] = [
        FileInfo(filename="u14.pdf"),
    ]
    r.new_files_per_course["DBS 1"] = [
        FileInfo(filename="vorlesung01.pdf"),
        FileInfo(filename="Abgabeblatt 7.pdf", is_assignment=True, duedate=due),
    ]
    body = _format_reminder_body(r)
    # DBS 1 vor Rechnernetze (alphabetisch)
    dbs_idx = body.index("DBS 1:")
    rn_idx = body.index("Rechnernetze SoSe26:")
    assert dbs_idx < rn_idx
    # Innerhalb DBS 1: alphabetisch (Abgabeblatt 7 vor vorlesung01)
    abg_idx = body.index("Abgabeblatt 7.pdf")
    vor_idx = body.index("vorlesung01.pdf")
    assert abg_idx < vor_idx


def test_format_due_returns_none_for_zero():
    assert _format_due(0) is None
    assert _format_due(None) is None


def test_format_due_formats_german_style():
    ts = int(datetime(2025, 12, 17, 12, 0).timestamp())
    assert _format_due(ts) == "17.12.2025 12:00"


def test_format_notification_unchanged_with_assignment_files():
    """_format_notification nutzt new_per_course (Counts) und ignoriert FileInfo."""
    r = SyncResult()
    r.new_files = 2
    r.new_per_course = {"AuD": 2}
    r.new_files_per_course["AuD"] = [FileInfo(filename="a.pdf"), FileInfo(filename="b.pdf")]
    msg, _ = _format_notification(r)
    assert msg == "2 neue Dateien: AuD (2)"


def test_format_notification_update_only():
    r = SyncResult()
    r.updated_files = 1
    r.updated_per_course = {"AuD": 1}
    msg, _ = _format_notification(r)
    assert msg == "1 aktualisierte Datei in AuD"


def test_format_notification_mixed_new_and_updated():
    r = SyncResult()
    r.new_files = 2
    r.updated_files = 1
    r.new_per_course = {"AuD": 2}
    r.updated_per_course = {"DBS 1": 1}
    msg, _ = _format_notification(r)
    assert msg == "2 neue Dateien und 1 aktualisierte Datei: neu AuD (2); aktualisiert DBS 1 (1)"


def test_format_notification_no_change_default_silent():
    assert _format_notification(SyncResult()) == ("", None)


def test_format_notification_no_change_enabled():
    msg, subtitle = _format_notification(SyncResult(), notify_when_no_changes=True)
    assert msg == NO_CHANGE_MESSAGE
    assert subtitle == NO_CHANGE_DETAIL


def test_format_worksheet_notification_with_changed_files():
    r = SyncResult()
    r.changed_files_per_course["RA SoSe26"] = [FileInfo(filename="uebung02.pdf")]

    payload = _format_worksheet_notification(r, run_ts=RUN_TS)

    assert payload.title == dated(WORKSHEET_TITLE)
    assert payload.body == "RA SoSe26:\n  uebung02.pdf"


def test_format_worksheet_notification_no_change():
    payload = _format_worksheet_notification(SyncResult(), run_ts=RUN_TS)

    assert payload.title == dated(WORKSHEET_NO_CHANGE_MESSAGE)
    assert payload.body is None


def test_format_assignment_notification_with_open_assignments():
    r = SyncResult()
    due = int(datetime(2026, 5, 17, 23, 59).timestamp())
    r.open_assignments_per_course["RA SoSe26"] = [
        AssignmentInfo(name="Übung-2 Abgabe", duedate=due),
    ]

    payload = _format_assignment_notification(r, run_ts=RUN_TS)

    assert payload.title == dated(ASSIGNMENT_TITLE)
    assert payload.body == "RA SoSe26: Übung-2 Abgabe, fällig 17.05.2026 23:59"


def test_format_assignment_notification_sorts_multiple_assignments_by_due_date():
    r = SyncResult()
    first_due = int(datetime(2026, 5, 17, 23, 59).timestamp())
    second_due = int(datetime(2026, 6, 7, 23, 59).timestamp())
    r.open_assignments_per_course["RA SoSe26"] = [
        AssignmentInfo(name="Übung-3 Abgabe", duedate=second_due),
        AssignmentInfo(name="Übung-2 Abgabe", duedate=first_due),
    ]

    payload = _format_assignment_notification(r, run_ts=RUN_TS)

    assert payload.body == (
        "RA SoSe26: Übung-2 Abgabe, fällig 17.05.2026 23:59\n"
        "RA SoSe26: Übung-3 Abgabe, fällig 07.06.2026 23:59"
    )


def test_format_assignment_notification_no_assignments():
    payload = _format_assignment_notification(SyncResult(), run_ts=RUN_TS)

    assert payload.title == dated(ASSIGNMENT_NO_CHANGE_MESSAGE)
    assert payload.body is None


def test_record_open_assignments_keeps_only_due_dates_within_next_30_days():
    r = SyncResult()
    _record_open_assignments(
        r,
        course_label="RA SoSe26",
        now_ts=100,
        assignments=[
            {"name": "Vergangen", "duedate": 50},
            {"name": "Offen", "duedate": 150},
            {"name": "Ohne Datum", "duedate": 0},
            {"name": "Ohne Datum", "duedate": 0},
            {"name": "Zu weit weg", "duedate": 100 + 31 * 24 * 60 * 60},
        ],
    )

    assert r.open_assignments_per_course["RA SoSe26"] == [
        AssignmentInfo(name="Offen", duedate=150),
    ]


def test_process_file_writes_state_path_under_semester(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(inbox_dir=tmp_path),
    )
    state = State()
    result = SyncResult()
    mf = MoodleFile(
        fileurl="https://moodle.example.com/file.pdf",
        filename="blatt.pdf",
        filesize=3,
        timemodified=1,
        mimetype="application/pdf",
        section_name="Übung",
        section_id=1,
        module_name="Material",
        module_type="resource",
    )

    def fake_download(url, target, **_kwargs):
        target.write_bytes(b"pdf")

    monkeypatch.setattr("moodle_sync.sync.download_with_retries", fake_download)

    _process_file(
        client_token="token",
        config=cfg,
        course_label="Analysis",
        course_semester="SoSe26",
        course_id=1,
        mf=mf,
        state=state,
        path_owners={},
        result=result,
        dry_run=False,
    )

    expected = tmp_path / "SoSe26" / "Analysis" / "blatt.pdf"
    assert expected.exists()
    assert state.files[mf.fileurl].local_path == str(expected)


def test_process_file_writes_state_path_under_unassigned_folder(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(inbox_dir=tmp_path),
    )
    state = State()
    result = SyncResult()
    mf = MoodleFile(
        fileurl="https://moodle.example.com/file.pdf",
        filename="blatt.pdf",
        filesize=3,
        timemodified=1,
        mimetype="application/pdf",
        section_name="Übung",
        section_id=1,
        module_name="Material",
        module_type="resource",
    )

    def fake_download(url, target, **_kwargs):
        target.write_bytes(b"pdf")

    monkeypatch.setattr("moodle_sync.sync.download_with_retries", fake_download)

    _process_file(
        client_token="token",
        config=cfg,
        course_label="Analysis",
        course_semester=None,
        course_id=1,
        mf=mf,
        state=state,
        path_owners={},
        result=result,
        dry_run=False,
    )

    expected = tmp_path / UNASSIGNED_DIR_NAME / "Analysis" / "blatt.pdf"
    assert expected.exists()
    assert state.files[mf.fileurl].local_path == str(expected)


def test_process_file_queues_goodnotes_import_when_enabled(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(inbox_dir=tmp_path / "inbox"),
        goodnotes_import=GoodnotesImportConfig(
            enabled=True,
            queue_dir=tmp_path / "inbox" / ".goodnotes-import",
        ),
    )
    state = State()
    result = SyncResult()
    mf = MoodleFile(
        fileurl="https://moodle.example.com/file.pdf",
        filename="blatt.pdf",
        filesize=3,
        timemodified=1,
        mimetype="application/pdf",
        section_name="Übung",
        section_id=1,
        module_name="Material",
        module_type="resource",
    )

    def fake_download(url, target, **_kwargs):
        target.write_bytes(b"pdf")

    monkeypatch.setattr("moodle_sync.sync.download_with_retries", fake_download)

    _process_file(
        client_token="token",
        config=cfg,
        course_label="Analysis",
        course_semester="SoSe26",
        course_id=1,
        mf=mf,
        state=state,
        path_owners={},
        result=result,
        dry_run=False,
    )

    queue = load_queue(cfg.goodnotes_import.queue_dir)
    assert len(queue.items) == 1
    assert queue.items[0].status == "pending"
    assert queue.items[0].goodnotes_folder == "SoSe26/Analysis"
    assert queue.items[0].kind == "new"


def test_run_sync_no_change_notification_when_enabled(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=True,
            reminders_enabled=True,
            reminders_list="Moodle Sync",
            notify_when_no_changes=True,
            reminders_cleanup_days=0,
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    notifications: list[tuple[str, str, str | None]] = []
    reminders: list[tuple[str, str, str | None]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return []

        def list_course_files(self, _course_id, *, assignments=None):
            return []

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr("moodle_sync.sync.notify", lambda title, message, subtitle=None, **_kwargs: notifications.append((title, message, subtitle)))
    monkeypatch.setattr("moodle_sync.sync.create_reminder", lambda title, list_name, body=None: reminders.append((title, list_name, body)))

    result = run_sync(cfg, dry_run=False, lock_path=tmp_path / ".lock")

    assert result.errors == []
    assert result.new_files == 0
    assert result.updated_files == 0
    assert len(notifications) == 2
    assert_dated_title(notifications[0][0], WORKSHEET_NO_CHANGE_MESSAGE)
    assert notifications[0] == (notifications[0][0], notifications[0][0], None)
    assert_dated_title(notifications[1][0], ASSIGNMENT_NO_CHANGE_MESSAGE)
    assert notifications[1] == (notifications[1][0], notifications[1][0], None)
    assert len(reminders) == 2
    assert_dated_title(reminders[0][0], WORKSHEET_NO_CHANGE_MESSAGE)
    assert reminders[0] == (reminders[0][0], "Moodle Sync", None)
    assert_dated_title(reminders[1][0], ASSIGNMENT_NO_CHANGE_MESSAGE)
    assert reminders[1] == (reminders[1][0], "Moodle Sync", None)


def test_run_sync_new_file_and_open_assignment_send_two_notifications(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=True,
            reminders_enabled=True,
            reminders_list="Moodle Sync",
            reminders_cleanup_days=0,
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    future_due = int(datetime.now().timestamp()) + 86400
    mf = MoodleFile(
        fileurl="https://moodle.example.com/file.pdf",
        filename="blatt.pdf",
        filesize=3,
        timemodified=1,
        mimetype="application/pdf",
        section_name="Übung",
        section_id=1,
        module_name="Material",
        module_type="resource",
    )
    notifications: list[tuple[str, str, str | None]] = []
    reminders: list[tuple[str, str, str | None]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return [{"name": "Übung-2 Abgabe", "duedate": future_due}]

        def list_course_files(self, _course_id, *, assignments=None):
            assert assignments == [{"name": "Übung-2 Abgabe", "duedate": future_due}]
            return [mf]

    def fake_download(_url, target, **_kwargs):
        target.write_bytes(b"pdf")

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr("moodle_sync.sync.download_with_retries", fake_download)
    monkeypatch.setattr("moodle_sync.sync.notify", lambda title, message, subtitle=None, **_kwargs: notifications.append((title, message, subtitle)))
    monkeypatch.setattr("moodle_sync.sync.create_reminder", lambda title, list_name, body=None: reminders.append((title, list_name, body)))

    result = run_sync(cfg, dry_run=False, lock_path=tmp_path / ".lock")
    assignment_body = f"Analysis: Übung-2 Abgabe, fällig {_format_due(future_due)}"

    assert result.errors == []
    assert result.new_files == 1
    assert result.open_assignments_per_course["Analysis"] == [
        AssignmentInfo(name="Übung-2 Abgabe", duedate=future_due),
    ]
    assert len(notifications) == 2
    assert_dated_title(notifications[0][0], WORKSHEET_TITLE)
    assert notifications[0] == (notifications[0][0], "Analysis:\n  blatt.pdf", None)
    assert_dated_title(notifications[1][0], ASSIGNMENT_TITLE)
    assert notifications[1] == (notifications[1][0], assignment_body, None)
    assert len(reminders) == 2
    assert_dated_title(reminders[0][0], WORKSHEET_TITLE)
    assert reminders[0] == (reminders[0][0], "Moodle Sync", "Analysis:\n  blatt.pdf")
    assert_dated_title(reminders[1][0], ASSIGNMENT_TITLE)
    assert reminders[1] == (reminders[1][0], "Moodle Sync", assignment_body)


def test_run_sync_persists_last_run_with_current_state(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(enabled=False),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    mf = MoodleFile(
        fileurl="https://moodle.example.com/file.pdf",
        filename="blatt.pdf",
        filesize=3,
        timemodified=1,
        mimetype="application/pdf",
        section_name="Übung",
        section_id=1,
        module_name="Material",
        module_type="resource",
    )

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return []

        def list_course_files(self, _course_id, *, assignments=None):
            return [mf]

    def fake_download(_url, target, **_kwargs):
        target.write_bytes(b"pdf")

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr("moodle_sync.sync.download_with_retries", fake_download)

    result = run_sync(cfg, dry_run=False, lock_path=tmp_path / ".lock")
    saved = load_state(cfg.sync.state_path)

    assert result.new_files == 1
    assert len(saved.files) == 1
    assert saved.last_run is not None
    assert saved.last_run.result == "ok"
    assert saved.last_run.new_files == 1


def test_run_sync_no_change_stays_silent_when_no_change_flag_disabled(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=True,
            reminders_enabled=True,
            notify_when_no_changes=False,
            reminders_cleanup_days=0,
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    notifications: list[tuple[str, str, str | None]] = []
    reminders: list[tuple[str, str, str | None]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return []

        def list_course_files(self, _course_id, *, assignments=None):
            return []

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr("moodle_sync.sync.notify", lambda title, message, subtitle=None, **_kwargs: notifications.append((title, message, subtitle)))
    monkeypatch.setattr("moodle_sync.sync.create_reminder", lambda title, list_name, body=None: reminders.append((title, list_name, body)))

    run_sync(cfg, dry_run=False, lock_path=tmp_path / ".lock")

    assert notifications == []
    assert reminders == []


def test_run_sync_open_assignment_without_new_files_still_notifies(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=True,
            reminders_enabled=True,
            reminders_list="Moodle Sync",
            reminders_cleanup_days=0,
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    future_due = int(datetime.now().timestamp()) + 86400
    notifications: list[tuple[str, str, str | None]] = []
    reminders: list[tuple[str, str, str | None]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return [{"name": "Übung-2 Abgabe", "duedate": future_due}]

        def list_course_files(self, _course_id, *, assignments=None):
            return []

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr("moodle_sync.sync.notify", lambda title, message, subtitle=None, **_kwargs: notifications.append((title, message, subtitle)))
    monkeypatch.setattr("moodle_sync.sync.create_reminder", lambda title, list_name, body=None: reminders.append((title, list_name, body)))

    run_sync(cfg, dry_run=False, lock_path=tmp_path / ".lock")
    assignment_body = f"Analysis: Übung-2 Abgabe, fällig {_format_due(future_due)}"

    assert len(notifications) == 1
    assert_dated_title(notifications[0][0], ASSIGNMENT_TITLE)
    assert notifications[0] == (notifications[0][0], assignment_body, None)
    assert len(reminders) == 1
    assert_dated_title(reminders[0][0], ASSIGNMENT_TITLE)
    assert reminders[0] == (reminders[0][0], "Moodle Sync", assignment_body)


def test_run_sync_dry_run_no_change_stays_silent_when_enabled(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=True,
            reminders_enabled=True,
            notify_when_no_changes=True,
            reminders_cleanup_days=0,
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    notifications: list[tuple[str, str, str | None]] = []
    reminders: list[tuple[str, str, str | None]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return [{"name": "Übung-2 Abgabe", "duedate": int(datetime.now().timestamp()) + 86400}]

        def list_course_files(self, _course_id, *, assignments=None):
            return []

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr("moodle_sync.sync.notify", lambda title, message, subtitle=None, **_kwargs: notifications.append((title, message, subtitle)))
    monkeypatch.setattr("moodle_sync.sync.create_reminder", lambda title, list_name, body=None: reminders.append((title, list_name, body)))

    run_sync(cfg, dry_run=True, lock_path=tmp_path / ".lock")

    assert notifications == []
    assert reminders == []


def test_run_sync_cleans_up_old_reminders_after_real_sync(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=False,
            reminders_enabled=True,
            reminders_list="Moodle Sync",
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    cleanup_calls: list[tuple[str, int]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return []

        def list_course_files(self, _course_id, *, assignments=None):
            return []

    def fake_cleanup(list_name: str, *, older_than_days: int) -> int:
        cleanup_calls.append((list_name, older_than_days))
        return 2

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr("moodle_sync.sync.delete_old_reminders", fake_cleanup)

    run_sync(cfg, dry_run=False, lock_path=tmp_path / ".lock")

    assert cleanup_calls == [("Moodle Sync", 7)]


def test_run_sync_dry_run_does_not_clean_up_old_reminders(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=False,
            reminders_enabled=True,
            reminders_list="Moodle Sync",
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    cleanup_calls: list[tuple[str, int]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return []

        def list_course_files(self, _course_id, *, assignments=None):
            return []

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr(
        "moodle_sync.sync.delete_old_reminders",
        lambda list_name, *, older_than_days: cleanup_calls.append((list_name, older_than_days)),
    )

    run_sync(cfg, dry_run=True, lock_path=tmp_path / ".lock")

    assert cleanup_calls == []


def test_run_sync_cleanup_days_zero_disables_old_reminder_cleanup(tmp_path, monkeypatch):
    cfg = Config(
        moodle=MoodleConfig(base_url="https://moodle.example.com"),
        sync=SyncConfig(
            inbox_dir=tmp_path / "inbox",
            state_path=tmp_path / "state.json",
            log_path=tmp_path / "sync.log",
        ),
        notifications=NotificationsConfig(
            enabled=False,
            reminders_enabled=True,
            reminders_list="Moodle Sync",
            reminders_cleanup_days=0,
        ),
        courses=[CourseConfig(course_id=1, label="Analysis", filter=Filter())],
    )
    cleanup_calls: list[tuple[str, int]] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def assignments_for_course(self, _course_id):
            return []

        def list_course_files(self, _course_id, *, assignments=None):
            return []

    monkeypatch.setattr("moodle_sync.sync.get_password", lambda *_args: "token")
    monkeypatch.setattr("moodle_sync.sync.MoodleClient", FakeClient)
    monkeypatch.setattr(
        "moodle_sync.sync.delete_old_reminders",
        lambda list_name, *, older_than_days: cleanup_calls.append((list_name, older_than_days)),
    )

    run_sync(cfg, dry_run=False, lock_path=tmp_path / ".lock")

    assert cleanup_calls == []
