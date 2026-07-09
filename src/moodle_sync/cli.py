from __future__ import annotations

import argparse
import getpass
import logging
import os
import plistlib
import subprocess
import sys

from moodle_sync import config as config_mod
from moodle_sync.config import Config, ConfigError, parse_semester
from moodle_sync.keychain import KeychainError, get_password, set_password
from moodle_sync.logging_setup import setup_logging
from moodle_sync.moodle import InvalidTokenError, MoodleClient, MoodleError
from moodle_sync.paths import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_INBOX_DIR,
    DEFAULT_INBOX_DIR_CONFIG,
    DEFAULT_LAUNCH_AGENT,
    DEFAULT_LOG_PATH,
    DEFAULT_STATE_PATH,
    LAUNCHD_LABEL,
    ensure_dir,
)
from moodle_sync.plist_template import detect_python_path, detect_repo_dir, render_plist
from moodle_sync.sync import run_sync


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="moodle-sync")
    parser.add_argument("--config", help="Path to config TOML (default: ~/.config/moodle-sync/config.toml)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="Interactive setup: URL, token, courses")

    p_disc = sub.add_parser("discover", help="List enrolled courses with their IDs")
    p_disc.add_argument("--toml", action="store_true", help="Print as a TOML skeleton")

    p_sync = sub.add_parser("sync", help="Run a single sync pass")
    p_sync.add_argument("--dry-run", action="store_true", help="List actions without downloading")

    sub.add_parser("doctor", help="Validate token, URL, paths, write permissions")
    sub.add_parser("install-agent", help="Install and bootstrap the launchd sync agent")
    sub.add_parser("uninstall-agent", help="Bootout and remove the sync agent")
    sub.add_parser("manage", help="Interactive menu to add/remove/rename courses and manage semesters")
    p_migrate = sub.add_parser("migrate-inbox", help="Move the old Moodle-Inbox to iCloud Drive")
    p_migrate.add_argument("--apply", action="store_true", help="Apply the migration; otherwise preview only")

    p_goodnotes = sub.add_parser(
        "goodnotes",
        help="Goodnotes import queue and iPad automation helpers",
        description="Goodnotes\n\nImport-Queue, iPad-Shortcut-Status und Diagnose.",
    )
    goodnotes_sub = p_goodnotes.add_subparsers(
        dest="goodnotes_cmd",
        required=True,
        title="Goodnotes",
    )
    p_gn_queue = goodnotes_sub.add_parser("queue", help="Show the Goodnotes import queue")
    p_gn_queue.add_argument("--dry-run", action="store_true", help="Preview only; do not change queue files")
    goodnotes_sub.add_parser("clear", help="Clear the Goodnotes import queue and staged files")
    p_gn_mark = goodnotes_sub.add_parser("mark-imported", help="Mark pending Goodnotes queue items as imported")
    p_gn_mark.add_argument("--id", dest="ids", action="append", help="Mark a specific queue item id")
    p_gn_mark.add_argument(
        "--from-results",
        action="store_true",
        help="Only apply ids from import-results.json",
    )
    goodnotes_sub.add_parser("doctor", help="Validate Goodnotes queue configuration")

    return parser.parse_args(argv)


def _load_config_or_die(path: str | None) -> Config:
    try:
        return config_mod.load(path)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _make_client(cfg: Config, *, validate: bool = True) -> MoodleClient:
    try:
        token = get_password(cfg.moodle.keychain_service, cfg.moodle.keychain_account)
    except KeychainError as exc:
        print(f"Keychain error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    client = MoodleClient(cfg.moodle.base_url, token)
    if validate:
        try:
            client.site_info()
        except InvalidTokenError as exc:
            print(f"Invalid token: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
    return client


def _cmd_init(_args: argparse.Namespace) -> int:
    print("=== moodle-sync setup ===\n")

    ensure_dir(DEFAULT_CONFIG_PATH.parent)
    ensure_dir(DEFAULT_INBOX_DIR)
    ensure_dir(DEFAULT_STATE_PATH.parent)
    ensure_dir(DEFAULT_LOG_PATH.parent)

    base_url = input("Moodle URL (e.g. https://moodle.uni-xy.de): ").strip().rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        print("URL must start with http:// or https://", file=sys.stderr)
        return 2

    account_default = os.environ.get("USER", "moodle-user")
    account = input(f"Keychain account label [{account_default}]: ").strip() or account_default

    token = getpass.getpass("Moodle Web Service token (input hidden): ").strip()
    if not token:
        print("Token cannot be empty", file=sys.stderr)
        return 2

    set_password("moodle-sync", account, token)
    print("Token stored in macOS Keychain.\n")

    print("Validating token...")
    client = MoodleClient(base_url, token)
    try:
        info = client.site_info()
    except (InvalidTokenError, MoodleError) as exc:
        print(f"Token validation failed: {exc}", file=sys.stderr)
        return 2
    sitename = info.get("sitename", "?")
    fullname = info.get("fullname", "?")
    userid = int(info.get("userid", 0))
    print(f"  OK — site={sitename}, user={fullname}\n")

    print("Listing enrolled courses...")
    try:
        courses = client.my_courses(userid)
    except MoodleError as exc:
        print(f"Failed to list courses: {exc}", file=sys.stderr)
        return 2

    if not courses:
        print("No courses found. You can edit the config later.")
        courses_block = ""
    else:
        for i, c in enumerate(courses, 1):
            print(f"  [{i}] id={c['id']}  {c.get('fullname', c.get('shortname', ''))}")

        sel = input("\nSelect course numbers to sync (comma-separated, or 'all'): ").strip()
        chosen: list[dict] = []
        if sel.lower() == "all":
            chosen = courses
        else:
            for part in sel.split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    idx = int(part)
                    if 1 <= idx <= len(courses):
                        chosen.append(courses[idx - 1])
                except ValueError:
                    pass

        courses_block = ""
        for c in chosen:
            label_default = c.get("shortname") or c.get("fullname") or f"course-{c['id']}"
            label = input(f"  Folder label for course id={c['id']} [{label_default}]: ").strip() or label_default
            print("    Filter options:")
            print("      1) all_pdfs (every PDF in the course)")
            print("      2) filename patterns (default: blatt/übung/aufgabe/sheet/exercise)")
            print("      3) section patterns (default: Übung/Aufgabe)")
            print("      4) skip (don't add this course now)")
            choice = input("    Choose [1]: ").strip() or "1"
            if choice == "4":
                continue
            courses_block += f'\n[[courses]]\ncourse_id = {c["id"]}\nlabel = "{label}"\n'
            semester_raw = input("  Semester-Kürzel (leer = keines, z.B. SoSe26 oder WS25-26): ").strip()
            if semester_raw:
                try:
                    semester = parse_semester(semester_raw)
                except ConfigError as exc:
                    print(f"Invalid semester: {exc}", file=sys.stderr)
                    return 2
                courses_block += f'semester = "{semester}"\n'
            if choice == "2":
                courses_block += '[courses.filter]\nfilename_patterns = ["blatt", "übung", "uebung", "aufgabe", "sheet", "exercise"]\ncase_insensitive = true\nrequire_pdf = true\n'
            elif choice == "3":
                courses_block += '[courses.filter]\nsection_patterns = ["Übung", "Aufgabe"]\nrequire_pdf = true\n'
            else:
                courses_block += 'filter = "all_pdfs"\n'

    cfg_text = f"""[moodle]
base_url = "{base_url}"
keychain_service = "moodle-sync"
keychain_account = "{account}"

[sync]
inbox_dir = "{DEFAULT_INBOX_DIR_CONFIG}"
state_path = "~/Library/Application Support/moodle-sync/state.json"
log_path   = "~/Library/Logs/moodle-sync/sync.log"
download_timeout_sec = 120
max_retries = 3
retry_backoff_sec = 30
on_update = "archive"

[sync.schedule]
times = ["06:00", "12:00", "19:00", "22:00"]

[notifications]
enabled = true
sound = "Glass"
title = "Moodle-Sync"

[goodnotes_import]
enabled = true
queue_dir = "{DEFAULT_INBOX_DIR_CONFIG}/.goodnotes-import"
mode = "ipad_shortcut"
destination_policy = "mirror_course_folders"
include_updates = "versioned_copy"
{courses_block}
"""
    DEFAULT_CONFIG_PATH.write_text(cfg_text, encoding="utf-8")
    print(f"\nConfig written to {DEFAULT_CONFIG_PATH}")
    print("\nNext steps:")
    print("  1. moodle-sync sync --dry-run   # preview")
    print("  2. moodle-sync sync             # first real run (Keychain dialog: Always Allow)")
    print("  3. moodle-sync install-agent    # install scheduled job")
    return 0


def _cmd_discover(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    client = _make_client(cfg)
    info = client.site_info()
    userid = int(info.get("userid", 0))
    courses = client.my_courses(userid)

    if args.toml:
        for c in courses:
            label = c.get("shortname") or c.get("fullname") or f"course-{c['id']}"
            print(f'[[courses]]\ncourse_id = {c["id"]}\nlabel = "{label}"\nfilter = "all_pdfs"\n')
        return 0

    print(f"{'ID':<8} {'Shortname':<30} Fullname")
    print("-" * 80)
    for c in courses:
        cid = c.get("id", "?")
        shortname = (c.get("shortname") or "")[:28]
        fullname = c.get("fullname", "")
        print(f"{cid:<8} {shortname:<30} {fullname}")
    return 0


def _cmd_sync(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    setup_logging(cfg.sync.log_path, console=True)
    log = logging.getLogger("moodle_sync.cli")
    log.info("Starting sync (dry_run=%s)", args.dry_run)

    result = run_sync(cfg, dry_run=args.dry_run)

    log.info("Sync finished: new=%d updated=%d skipped=%d errors=%d",
             result.new_files, result.updated_files,
             result.skipped_files, len(result.errors))
    if result.errors:
        for err in result.errors:
            log.error("  - %s", err)
        return 1
    return 0


def _print_local_diagnostics(cfg: Config) -> bool:
    from moodle_sync.goodnotes import queue_file
    from moodle_sync.state import load as load_state

    ok = True

    print("\nLocal:")
    print(f"Goodnotes queue dir: {cfg.goodnotes_import.queue_dir}")
    print(f"Goodnotes queue:     {queue_file(cfg.goodnotes_import.queue_dir)}")
    try:
        ensure_dir(cfg.goodnotes_import.queue_dir)
        test = cfg.goodnotes_import.queue_dir / ".moodle-sync-goodnotes-write-check"
        test.write_text("ok", encoding="utf-8")
        test.unlink()
        print(f"  ✓ Goodnotes queue writable: {cfg.goodnotes_import.queue_dir}")
    except OSError as exc:
        marker = "✗" if cfg.goodnotes_import.enabled else "!"
        stream = sys.stderr if cfg.goodnotes_import.enabled else sys.stdout
        print(f"  {marker} Goodnotes queue not writable: {exc}", file=stream)
        ok = ok and not cfg.goodnotes_import.enabled

    print(f"LaunchAgent: {DEFAULT_LAUNCH_AGENT}")
    if DEFAULT_LAUNCH_AGENT.exists():
        print("  ✓ LaunchAgent file exists")
        try:
            with DEFAULT_LAUNCH_AGENT.open("rb") as f:
                plist = plistlib.load(f)
            args = plist.get("ProgramArguments", [])
            python_path = str(args[0]) if args else ""
            if python_path and os.path.exists(python_path):
                print(f"  ✓ Plist Python exists: {python_path}")
            elif python_path:
                print(f"  ! Plist Python missing: {python_path}", file=sys.stderr)
            else:
                print("  ! Plist has no Python ProgramArguments entry", file=sys.stderr)
        except (OSError, plistlib.InvalidFileException, TypeError, ValueError) as exc:
            print(f"  ! LaunchAgent plist cannot be inspected: {exc}", file=sys.stderr)
    else:
        print("  ! LaunchAgent file is not installed")

    state = load_state(cfg.sync.state_path)
    if state.last_run is None:
        print("Last run:  none recorded")
    else:
        last = state.last_run
        print(
            f"Last run:  {last.result} at {last.finished_at} "
            f"(new={last.new_files}, updated={last.updated_files}, "
            f"skipped={last.skipped_files}, errors={len(last.errors)})"
        )
        for err in last.errors[-3:]:
            print(f"  ! {err}")

    return ok


def _cmd_doctor(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    print(f"Config:    {cfg.config_path}")
    print(f"Inbox:     {cfg.sync.inbox_dir}")
    print(f"State:     {cfg.sync.state_path}")
    print(f"Log:       {cfg.sync.log_path}")
    print(f"Moodle:    {cfg.moodle.base_url}")
    print(f"Courses:   {len(cfg.courses)} configured")
    print(f"Schedule:  {', '.join(cfg.sync.schedule.as_strings())}")

    for d in (cfg.sync.inbox_dir, cfg.sync.state_path.parent, cfg.sync.log_path.parent):
        try:
            ensure_dir(d)
            test = d / ".moodle-sync-write-check"
            test.write_text("ok")
            test.unlink()
            print(f"  ✓ writable: {d}")
        except OSError as exc:
            print(f"  ✗ not writable: {d} ({exc})", file=sys.stderr)
            return 2

    if not _print_local_diagnostics(cfg):
        return 2

    try:
        token = get_password(cfg.moodle.keychain_service, cfg.moodle.keychain_account)
        print(f"  ✓ Keychain entry found (service={cfg.moodle.keychain_service})")
    except KeychainError as exc:
        print(f"  ✗ Keychain: {exc}", file=sys.stderr)
        return 2

    client = MoodleClient(cfg.moodle.base_url, token)
    try:
        info = client.site_info()
        print(f"  ✓ Token valid — site={info.get('sitename')}, user={info.get('fullname')}")
        functions = info.get("functions", []) or []
        needed = {"core_webservice_get_site_info", "core_enrol_get_users_courses", "core_course_get_contents"}
        available = {f.get("name") for f in functions}
        missing = needed - available
        if missing:
            print(f"  ! Missing API functions: {', '.join(sorted(missing))}", file=sys.stderr)
    except (InvalidTokenError, MoodleError) as exc:
        print(f"  ✗ Token check failed: {exc}", file=sys.stderr)
        return 2

    print("\nAll checks passed.")
    return 0


def install_sync_agent(cfg: Config) -> tuple[int, str]:
    """Generate sync plist from config schedule and (re)load it."""
    plist_text = render_plist(
        python_path=detect_python_path(),
        repo_dir=detect_repo_dir(),
        schedule_times=cfg.sync.schedule.times,
    )
    ensure_dir(DEFAULT_LAUNCH_AGENT.parent)
    DEFAULT_LAUNCH_AGENT.write_text(plist_text, encoding="utf-8")

    uid = os.getuid()
    target = f"gui/{uid}"
    subprocess.run(
        ["launchctl", "bootout", f"{target}/{LAUNCHD_LABEL}"],
        capture_output=True, text=True,
    )
    proc = subprocess.run(
        ["launchctl", "bootstrap", target, str(DEFAULT_LAUNCH_AGENT)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        return proc.returncode, proc.stderr.strip() or "bootstrap failed"
    return 0, ""


def _cmd_install_agent(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    rc, err = install_sync_agent(cfg)
    if rc != 0:
        print(f"launchctl bootstrap failed: {err}", file=sys.stderr)
        return 1
    times_str = ", ".join(cfg.sync.schedule.as_strings())
    print(f"Plist written to {DEFAULT_LAUNCH_AGENT}")
    print(f"Sync agent loaded as {LAUNCHD_LABEL}, schedule: {times_str}")
    print("Trigger immediately with:")
    print(f"  launchctl kickstart -k gui/$(id -u)/{LAUNCHD_LABEL}")
    return 0


def _cmd_uninstall_agent(_args: argparse.Namespace) -> int:
    uid = os.getuid()
    target = f"gui/{uid}"
    subprocess.run(
        ["launchctl", "bootout", f"{target}/{LAUNCHD_LABEL}"],
        capture_output=True, text=True,
    )
    if DEFAULT_LAUNCH_AGENT.exists():
        DEFAULT_LAUNCH_AGENT.unlink()
        print(f"Removed {DEFAULT_LAUNCH_AGENT}")
    print("Agent uninstalled.")
    return 0


def _cmd_manage(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    from moodle_sync.manage import run_menu
    return run_menu(cfg)


def _cmd_migrate_inbox(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    from moodle_sync.migration import (
        MigrationError,
        build_inbox_migration_plan,
        format_migration_plan,
        migrate_inbox,
    )

    plan = build_inbox_migration_plan(
        config_path=cfg.config_path,
        state_path=cfg.sync.state_path,
        current_inbox_dir=cfg.sync.inbox_dir,
    )
    print(format_migration_plan(plan))
    if not args.apply:
        return 0

    try:
        result = migrate_inbox(
            config_path=cfg.config_path,
            state_path=cfg.sync.state_path,
            current_inbox_dir=cfg.sync.inbox_dir,
        )
    except MigrationError as exc:
        print(f"\nMigration failed: {exc}", file=sys.stderr)
        return 2

    if not result.plan.should_migrate:
        print("\nNo migration needed.")
        return 0

    print("\nMigration applied.")
    print(f"  Moved:  {result.plan.old_dir} -> {result.plan.new_dir}")
    print(f"  Config: {result.plan.config_path}")
    if result.config_backup:
        print(f"  Config backup: {result.config_backup}")
    if result.state_backup:
        print(f"  State backup:  {result.state_backup}")
    print(f"  State paths updated: {result.state_entries_updated}")
    return 0


def _cmd_goodnotes_queue(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    from moodle_sync.goodnotes import GoodnotesQueueError, load_queue, queue_counts, queue_file

    try:
        queue = load_queue(cfg.goodnotes_import.queue_dir)
    except GoodnotesQueueError as exc:
        print(f"Goodnotes queue error: {exc}", file=sys.stderr)
        return 2

    counts = queue_counts(queue)
    print("Goodnotes")
    print(f"Enabled:   {cfg.goodnotes_import.enabled}")
    print(f"Queue dir: {cfg.goodnotes_import.queue_dir}")
    print(f"Queue:     {queue_file(cfg.goodnotes_import.queue_dir)}")
    print(f"Items:     {counts['total']} total, {counts['pending']} pending, {counts['imported']} imported")
    if args.dry_run:
        print("Dry run:   no changes made")

    pending = [item for item in queue.items if item.status == "pending"]
    if not pending:
        print("\nNo pending Goodnotes imports.")
        return 0

    print("\nPending:")
    for item in pending:
        print(f"  {item.id}  {item.kind:<7}  {item.goodnotes_folder}  {item.title}")
    return 0


def _cmd_goodnotes_clear(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    from moodle_sync.goodnotes import GoodnotesQueueError, clear_queue

    try:
        count = clear_queue(cfg.goodnotes_import.queue_dir)
    except GoodnotesQueueError as exc:
        print(f"Goodnotes queue error: {exc}", file=sys.stderr)
        return 2
    print(f"Cleared {count} Goodnotes queue item(s).")
    return 0


def _cmd_goodnotes_mark_imported(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    from moodle_sync.goodnotes import (
        GoodnotesQueueError,
        mark_imported,
        mark_imported_from_results,
    )

    try:
        if args.ids:
            changed = mark_imported(cfg.goodnotes_import.queue_dir, set(args.ids))
        elif args.from_results:
            changed = mark_imported_from_results(cfg.goodnotes_import.queue_dir)
        else:
            changed = mark_imported_from_results(cfg.goodnotes_import.queue_dir)
            if changed == 0:
                changed = mark_imported(cfg.goodnotes_import.queue_dir)
    except GoodnotesQueueError as exc:
        print(f"Goodnotes queue error: {exc}", file=sys.stderr)
        return 2

    print(f"Marked {changed} Goodnotes queue item(s) as imported.")
    return 0


def _cmd_goodnotes_doctor(args: argparse.Namespace) -> int:
    cfg = _load_config_or_die(args.config)
    from moodle_sync.goodnotes import (
        GoodnotesQueueError,
        import_results_file,
        load_queue,
        queue_counts,
        queue_file,
    )

    print("Goodnotes")
    print(f"Enabled:             {cfg.goodnotes_import.enabled}")
    print(f"Mode:                {cfg.goodnotes_import.mode}")
    print(f"Destination policy:  {cfg.goodnotes_import.destination_policy}")
    print(f"Include updates:     {cfg.goodnotes_import.include_updates}")
    print(f"Queue dir:           {cfg.goodnotes_import.queue_dir}")

    try:
        ensure_dir(cfg.goodnotes_import.queue_dir)
        test = cfg.goodnotes_import.queue_dir / ".moodle-sync-goodnotes-write-check"
        test.write_text("ok", encoding="utf-8")
        test.unlink()
        print(f"  ✓ writable: {cfg.goodnotes_import.queue_dir}")
    except OSError as exc:
        print(f"  ✗ not writable: {cfg.goodnotes_import.queue_dir} ({exc})", file=sys.stderr)
        return 2

    try:
        queue = load_queue(cfg.goodnotes_import.queue_dir)
    except GoodnotesQueueError as exc:
        print(f"  ✗ queue invalid: {exc}", file=sys.stderr)
        return 2
    counts = queue_counts(queue)
    print(f"Queue:               {queue_file(cfg.goodnotes_import.queue_dir)}")
    print(f"Import results:      {import_results_file(cfg.goodnotes_import.queue_dir)}")
    print(f"Items:               {counts['total']} total, {counts['pending']} pending")
    if not cfg.goodnotes_import.enabled:
        print("  ! Goodnotes import queue is disabled in config.")
    return 0


def _cmd_goodnotes(args: argparse.Namespace) -> int:
    handlers = {
        "queue": _cmd_goodnotes_queue,
        "clear": _cmd_goodnotes_clear,
        "mark-imported": _cmd_goodnotes_mark_imported,
        "doctor": _cmd_goodnotes_doctor,
    }
    return handlers[args.goodnotes_cmd](args)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    handlers = {
        "init": _cmd_init,
        "discover": _cmd_discover,
        "sync": _cmd_sync,
        "doctor": _cmd_doctor,
        "install-agent": _cmd_install_agent,
        "uninstall-agent": _cmd_uninstall_agent,
        "manage": _cmd_manage,
        "migrate-inbox": _cmd_migrate_inbox,
        "goodnotes": _cmd_goodnotes,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
