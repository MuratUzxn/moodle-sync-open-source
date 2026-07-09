"""Interactive course management menu (`moodle-sync manage`).

Lets the user list, add, remove and rename courses without editing the TOML
config by hand. Designed to be launched from the Desktop `.command` file.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path
from typing import Iterable

from moodle_sync import config as config_mod
from moodle_sync.config import Config, ConfigError, CourseConfig, parse_semester
from moodle_sync.filters import Filter
from moodle_sync.keychain import KeychainError, get_password
from moodle_sync.migration import migrate_unassigned_course_dirs
from moodle_sync.moodle import InvalidTokenError, MoodleClient, MoodleError
from moodle_sync.paths import UNASSIGNED_DIR_NAME, course_dir, expand
from moodle_sync.state import load as load_state, save as save_state

log = logging.getLogger(__name__)

KNOWN_SEMESTERS = (
    "WS25-26",
    "SoSe26",
    "WS26-27",
    "SoSe27",
    "WS27-28",
    "SoSe28",
    "WS28-29",
    "SoSe29",
    "WS29-30",
    "SoSe30",
)
UNASSIGNED_LABEL = "Nicht zugeordnet"


# ---------- TOML serialization helpers (no extra deps) ----------

def _escape_toml_str(s: str) -> str:
    """Escape a string for use inside a TOML basic string \"...\"."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _serialize_str_list(items: Iterable[str]) -> str:
    parts = ", ".join(f'"{_escape_toml_str(s)}"' for s in items)
    return f"[{parts}]"


def _serialize_course(c: CourseConfig) -> str:
    out = "[[courses]]\n"
    out += f"course_id = {c.course_id}\n"
    out += f'label = "{_escape_toml_str(c.label)}"\n'
    if c.semester:
        out += f'semester = "{_escape_toml_str(c.semester)}"\n'

    flt = c.filter
    has_filename = bool(flt.filename_patterns)
    has_section = bool(flt.section_patterns)

    if not has_filename and not has_section and flt.require_pdf and flt.case_insensitive:
        out += 'filter = "all_pdfs"\n'
        return out

    out += "[courses.filter]\n"
    if has_filename:
        out += f"filename_patterns = {_serialize_str_list(flt.filename_patterns or ())}\n"
    if has_section:
        out += f"section_patterns = {_serialize_str_list(flt.section_patterns or ())}\n"
    if has_filename and has_section and flt.combine != "and":
        out += f'combine = "{flt.combine}"\n'
    out += f"case_insensitive = {'true' if flt.case_insensitive else 'false'}\n"
    out += f"require_pdf = {'true' if flt.require_pdf else 'false'}\n"
    return out


def _split_at_courses(text: str) -> tuple[str, str]:
    """Split TOML text into (preamble, courses_section) at first [[courses]] line."""
    match = re.search(r"^\[\[courses\]\]\s*$", text, re.MULTILINE)
    if match is None:
        return text, ""
    return text[:match.start()], text[match.start():]


def _rewrite_config(cfg_path: Path, courses: list[CourseConfig]) -> None:
    """Rewrite config.toml: keep preamble verbatim, replace courses section.

    Backs up the previous file to <path>.bak. Writes atomically via tmp+replace.
    """
    cfg_path = expand(cfg_path)
    text = cfg_path.read_text(encoding="utf-8")
    preamble, _old_courses = _split_at_courses(text)

    # Ensure preamble ends with a blank line for readability
    if preamble and not preamble.endswith("\n\n"):
        preamble = preamble.rstrip("\n") + "\n\n"

    new_courses = "\n".join(_serialize_course(c) for c in courses)

    new_text = preamble + new_courses
    if not new_text.endswith("\n"):
        new_text += "\n"

    # Backup
    backup = cfg_path.with_suffix(cfg_path.suffix + ".bak")
    shutil.copy2(cfg_path, backup)

    # Atomic write
    tmp = cfg_path.with_suffix(cfg_path.suffix + ".tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, cfg_path)


# ---------- UI helpers ----------

def _prompt(prompt: str, default: str | None = None) -> str:
    if default is not None:
        prompt = f"{prompt} [{default}]: "
    else:
        prompt = f"{prompt}: "
    val = input(prompt).strip()
    if not val and default is not None:
        return default
    return val


def _yes_no(prompt: str, default: bool = False) -> bool:
    suffix = "[J/n]" if default else "[j/N]"
    while True:
        ans = input(f"{prompt} {suffix}: ").strip().lower()
        if not ans:
            return default
        if ans in ("j", "y", "ja", "yes"):
            return True
        if ans in ("n", "nein", "no"):
            return False
        print("Bitte mit j oder n antworten.")


def _course_folder(cfg: Config, course: CourseConfig) -> Path:
    return course_dir(cfg.sync.inbox_dir, course.label, course.semester)


def _pdf_count(course: CourseConfig, inbox_dir: Path) -> int:
    folder = course_dir(inbox_dir, course.label, course.semester)
    if not folder.exists():
        return 0
    return sum(1 for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")


def _state_path_startswith(local_path: str, old_dir: Path) -> Path | None:
    local = Path(local_path)
    try:
        return local.relative_to(old_dir)
    except ValueError:
        return None


def _patch_course_state(
    cfg: Config,
    course_id: int,
    *,
    old_dir: Path | None = None,
    new_dir: Path | None = None,
    new_label: str | None = None,
) -> int:
    state = load_state(cfg.sync.state_path)
    moved = 0
    for entry in state.files.values():
        if entry.course_id != course_id:
            continue
        if old_dir is not None and new_dir is not None:
            rel = _state_path_startswith(entry.local_path, old_dir)
            if rel is not None:
                entry.local_path = str(new_dir / rel)
                moved += 1
        if new_label is not None:
            entry.course_label = new_label
    save_state(cfg.sync.state_path, state)
    return moved


def _move_course_folder(old_dir: Path, new_dir: Path) -> bool:
    if old_dir == new_dir:
        return False
    if new_dir.exists():
        raise FileExistsError(new_dir)
    if old_dir.exists():
        new_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_dir), str(new_dir))
        return True
    return False


def _remove_empty_semester_dir(inbox_dir: Path, semester: str | None) -> bool:
    semester_dir = expand(inbox_dir) / (semester or UNASSIGNED_DIR_NAME)
    try:
        semester_dir.rmdir()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _set_course_semester(cfg: Config, idx: int, new_semester: str | None) -> bool:
    target = cfg.courses[idx]
    if target.semester == new_semester:
        print("  Keine Änderung.\n")
        return False

    old_semester = target.semester
    old_dir = _course_folder(cfg, target)
    updated_course = CourseConfig(
        course_id=target.course_id,
        label=target.label,
        filter=target.filter,
        semester=new_semester,
    )
    new_dir = _course_folder(cfg, updated_course)

    if new_dir.exists():
        print(f"  Zielordner existiert schon: {new_dir}. Abgebrochen.\n")
        return False

    try:
        moved_folder = _move_course_folder(old_dir, new_dir)
    except FileExistsError:
        print(f"  Zielordner existiert schon: {new_dir}. Abgebrochen.\n")
        return False

    cfg.courses[idx] = updated_course
    _rewrite_config(cfg.config_path, cfg.courses)

    try:
        moved_state = _patch_course_state(
            cfg,
            target.course_id,
            old_dir=old_dir,
            new_dir=new_dir,
        )
    except Exception as exc:
        moved_state = 0
        log.warning("Could not patch state.json after semester change: %s", exc)

    removed_empty = _remove_empty_semester_dir(cfg.sync.inbox_dir, old_semester)

    print(
        f"  ✓ '{target.label}' → {new_semester or UNASSIGNED_LABEL}. "
        f"Ordner verschoben: {'ja' if moved_folder else 'nein'}, "
        f"State-Pfade: {moved_state}."
    )
    if removed_empty:
        print(f"  Leerer Ordner entfernt: {old_semester or UNASSIGNED_DIR_NAME}.")
    print()
    return True


def _filter_summary(flt: Filter) -> str:
    parts = []
    if flt.filename_patterns:
        parts.append(f"filename:{list(flt.filename_patterns)}")
    if flt.section_patterns:
        parts.append(f"section:{list(flt.section_patterns)}")
    if not parts:
        return "all_pdfs"
    if len(parts) == 2:
        parts.append(flt.combine)
    return " ".join(parts)


def _auto_migrate_unassigned_courses(cfg: Config) -> bool:
    result = migrate_unassigned_course_dirs(cfg)
    for blocker in result.blockers:
        print(f"  Keine-Zuordnung-Migration übersprungen: {blocker}")
    if result.changed:
        print(
            "  Keine-Zuordnung-Migration: "
            f"{result.moved_folders} Ordner verschoben, "
            f"{result.state_entries_updated} State-Pfade aktualisiert.\n"
        )
    return result.changed


# ---------- Actions ----------

def list_courses(cfg: Config) -> None:
    if not cfg.courses:
        print("\n  (Keine Kurse konfiguriert.)\n")
        return
    print()
    print(f"  {'Nr':<4} {'Label':<30} {'Semester':<10} {'ID':<8} {'PDFs':>5}  Filter")
    print(f"  {'-'*4} {'-'*30} {'-'*10} {'-'*8} {'-'*5}  {'-'*30}")
    for i, c in enumerate(cfg.courses, 1):
        n = _pdf_count(c, cfg.sync.inbox_dir)
        semester = c.semester or "-"
        print(f"  {i:<4} {c.label[:30]:<30} {semester:<10} {c.course_id:<8} {n:>5}  {_filter_summary(c.filter)}")
    print()


def _build_filter_interactive() -> Filter:
    print("    Filter-Optionen:")
    print("      [1] all_pdfs (jede PDF im Kurs) — Default")
    print("      [2] Filename-Patterns (blatt, übung, aufgabe, sheet, exercise)")
    print("      [3] Section-Patterns (Übung, Aufgabe)")
    choice = _prompt("    Wähle", default="1")
    if choice == "2":
        return Filter(
            filename_patterns=("blatt", "übung", "uebung", "aufgabe", "sheet", "exercise"),
            case_insensitive=True,
            require_pdf=True,
        )
    if choice == "3":
        return Filter(
            section_patterns=("Übung", "Aufgabe"),
            case_insensitive=True,
            require_pdf=True,
        )
    return Filter()  # default = all_pdfs


def _prompt_semester() -> tuple[bool, str | None]:
    raw = input("  Semester-Kürzel (leer = keines, z.B. SoSe26 oder WS25-26): ").strip()
    if not raw:
        return True, None
    try:
        return True, parse_semester(raw)
    except ConfigError as exc:
        print(f"  Ungültiges Semester: {exc}. Abgebrochen.\n")
        return False, None


def add_course(cfg: Config) -> bool:
    """Returns True if config was modified."""
    try:
        token = get_password(cfg.moodle.keychain_service, cfg.moodle.keychain_account)
    except KeychainError as exc:
        print(f"\n  Fehler: Moodle-Token nicht im Keychain ({exc}).")
        print("  Bitte erst `moodle-sync init` ausführen.\n")
        return False

    client = MoodleClient(cfg.moodle.base_url, token)
    print("\n  Lade eingeschriebene Kurse aus Moodle…")
    try:
        info = client.site_info()
        userid = int(info.get("userid", 0))
        all_courses = client.my_courses(userid)
    except (InvalidTokenError, MoodleError) as exc:
        print(f"  Moodle-API-Fehler: {exc}\n")
        return False

    configured_ids = {c.course_id for c in cfg.courses}
    available = [c for c in all_courses if int(c.get("id", -1)) not in configured_ids]

    if not available:
        print("  Alle eingeschriebenen Kurse sind bereits konfiguriert. Nichts hinzuzufügen.\n")
        return False

    print()
    for i, c in enumerate(available, 1):
        cid = c.get("id", "?")
        full = c.get("fullname") or c.get("shortname") or ""
        print(f"  [{i:>2}] id={cid:<6}  {full}")

    sel = _prompt("\n  Welche Nummer (oder 'q' zum Abbrechen)")
    if sel.lower() == "q" or not sel:
        return False
    try:
        idx = int(sel)
    except ValueError:
        print("  Ungültige Eingabe, abgebrochen.\n")
        return False
    if not (1 <= idx <= len(available)):
        print("  Nummer außerhalb des Bereichs, abgebrochen.\n")
        return False

    chosen = available[idx - 1]
    cid = int(chosen["id"])
    default_label = chosen.get("shortname") or chosen.get("fullname") or f"course-{cid}"

    label = _prompt("  Label (Ordnername)", default=default_label)
    if not label:
        print("  Label darf nicht leer sein, abgebrochen.\n")
        return False

    flt = _build_filter_interactive()
    semester_ok, semester = _prompt_semester()
    if not semester_ok:
        return False
    if semester is None:
        print("  Ohne Semester gespeichert.")

    cfg.courses.append(CourseConfig(course_id=cid, label=label, filter=flt, semester=semester))
    _rewrite_config(cfg.config_path, cfg.courses)
    print(f"\n  ✓ '{label}' (id={cid}) hinzugefügt. Greift beim nächsten Sync-Slot.\n")
    return True


def remove_course(cfg: Config) -> bool:
    if not cfg.courses:
        print("\n  Keine Kurse zum Entfernen.\n")
        return False
    list_courses(cfg)
    sel = _prompt("  Welche Nummer entfernen (oder 'q')")
    if sel.lower() == "q" or not sel:
        return False
    try:
        idx = int(sel)
    except ValueError:
        print("  Ungültige Eingabe, abgebrochen.\n")
        return False
    if not (1 <= idx <= len(cfg.courses)):
        print("  Nummer außerhalb des Bereichs, abgebrochen.\n")
        return False

    target = cfg.courses[idx - 1]
    pdfs = _pdf_count(target, cfg.sync.inbox_dir)
    print(f"\n  Inbox-Ordner '{target.label}' enthält {pdfs} PDFs (bleibt als Archiv stehen).")
    if not _yes_no(f"  Kurs '{target.label}' aus Config entfernen?", default=False):
        print("  Abgebrochen.\n")
        return False

    del cfg.courses[idx - 1]
    _rewrite_config(cfg.config_path, cfg.courses)
    print(f"\n  ✓ '{target.label}' aus der Config entfernt.")
    print(f"  Inbox-Ordner '{target.label}' bleibt unter {cfg.sync.inbox_dir} stehen.\n")
    return True


def rename_course(cfg: Config) -> bool:
    if not cfg.courses:
        print("\n  Keine Kurse zum Umbenennen.\n")
        return False
    list_courses(cfg)
    sel = _prompt("  Welche Nummer umbenennen (oder 'q')")
    if sel.lower() == "q" or not sel:
        return False
    try:
        idx = int(sel)
    except ValueError:
        print("  Ungültige Eingabe, abgebrochen.\n")
        return False
    if not (1 <= idx <= len(cfg.courses)):
        print("  Nummer außerhalb des Bereichs, abgebrochen.\n")
        return False

    target = cfg.courses[idx - 1]
    new_label = _prompt("  Neues Label", default=target.label)
    if not new_label or new_label == target.label:
        print("  Keine Änderung, abgebrochen.\n")
        return False

    old_dir = _course_folder(cfg, target)
    updated_course = CourseConfig(
        course_id=target.course_id,
        label=new_label,
        filter=target.filter,
        semester=target.semester,
    )
    new_dir = _course_folder(cfg, updated_course)

    if new_dir.exists():
        print(f"  Zielordner existiert schon: {new_dir}. Abgebrochen.\n")
        return False

    pdfs = _pdf_count(target, cfg.sync.inbox_dir)
    print(f"\n  '{target.label}' → '{new_label}', {pdfs} PDFs werden mitgezogen.")
    if not _yes_no("  OK?", default=True):
        print("  Abgebrochen.\n")
        return False

    # Update config first
    cfg.courses[idx - 1] = CourseConfig(
        course_id=target.course_id,
        label=new_label,
        filter=target.filter,
        semester=target.semester,
    )
    _rewrite_config(cfg.config_path, cfg.courses)

    # Move folder if it existed
    if old_dir.exists():
        shutil.move(str(old_dir), str(new_dir))

    # Patch state.json: update local_path entries that referenced the old folder
    try:
        _patch_course_state(
            cfg,
            target.course_id,
            old_dir=old_dir,
            new_dir=new_dir,
            new_label=new_label,
        )
    except Exception as exc:
        log.warning("Could not patch state.json after rename: %s", exc)

    print(f"\n  ✓ '{target.label}' → '{new_label}' umbenannt.\n")
    return True


def change_semester(cfg: Config) -> bool:
    if not cfg.courses:
        print("\n  Keine Kurse zum Verschieben.\n")
        return False
    _auto_migrate_unassigned_courses(cfg)
    list_courses(cfg)
    sel = _prompt("  Welche Nummer verschieben (oder 'q')")
    if sel.lower() == "q" or not sel:
        return False
    try:
        idx = int(sel)
    except ValueError:
        print("  Ungültige Eingabe, abgebrochen.\n")
        return False
    if not (1 <= idx <= len(cfg.courses)):
        print("  Nummer außerhalb des Bereichs, abgebrochen.\n")
        return False

    target = cfg.courses[idx - 1]
    old_dir = _course_folder(cfg, target)
    current = target.semester or "-"
    raw = input(f"  Neues Semester (leer = keines) [{current}]: ").strip()
    try:
        new_semester = parse_semester(raw) if raw else None
    except ConfigError as exc:
        print(f"  Ungültiges Semester: {exc}. Abgebrochen.\n")
        return False

    if new_semester == target.semester:
        print("  Keine Änderung, abgebrochen.\n")
        return False

    updated_course = CourseConfig(
        course_id=target.course_id,
        label=target.label,
        filter=target.filter,
        semester=new_semester,
    )
    new_dir = _course_folder(cfg, updated_course)
    if new_dir.exists():
        print(f"  Zielordner existiert schon: {new_dir}. Abgebrochen.\n")
        return False

    print(f"\n  '{target.label}' wird von '{current}' nach '{new_semester or '-'}' verschoben.")
    if old_dir.exists():
        print(f"  Ordner: {old_dir} → {new_dir}")
    if not _yes_no("  OK?", default=True):
        print("  Abgebrochen.\n")
        return False

    return _set_course_semester(cfg, idx - 1, new_semester)


def _semester_count(courses: list[CourseConfig], semester: str | None) -> int:
    return sum(1 for course in courses if course.semester == semester)


def _print_semester_overview(cfg: Config) -> None:
    print()
    print("  Semester pflegen")
    print("  ----------------")
    for i, semester in enumerate(KNOWN_SEMESTERS, 1):
        print(f"  [{i:>2}] {semester:<8}  {_semester_count(cfg.courses, semester):>2} Kurse")
    print(f"  [u ] {UNASSIGNED_LABEL:<16} {_semester_count(cfg.courses, None):>2} Kurse")
    print("  [q ] Zurück")
    print()


def _print_semester_course_toggles(cfg: Config, semester: str) -> None:
    print()
    print(f"  {semester} — Kurse zuordnen")
    print("  --------------------------")
    print(f"  {'Nr':<4} {'':<3} {'Label':<30} {'Aktuell':<12} {'PDFs':>5}")
    print(f"  {'-'*4} {'-'*3} {'-'*30} {'-'*12} {'-'*5}")
    for i, course in enumerate(cfg.courses, 1):
        marker = "[x]" if course.semester == semester else "[ ]"
        current = course.semester or "-"
        n = _pdf_count(course, cfg.sync.inbox_dir)
        print(f"  {i:<4} {marker:<3} {course.label[:30]:<30} {current:<12} {n:>5}")
    print("\n  Nummer toggelt Zuordnung, q geht zurück.\n")


def _print_unassigned_courses(cfg: Config) -> None:
    print()
    print(f"  {UNASSIGNED_LABEL}")
    print("  ----------------")
    unassigned = [course for course in cfg.courses if course.semester is None]
    if not unassigned:
        print("  (Keine Kurse ohne Semester.)\n")
        return
    print(f"  {'Nr':<4} {'Label':<30} {'ID':<8} {'PDFs':>5}")
    print(f"  {'-'*4} {'-'*30} {'-'*8} {'-'*5}")
    for i, course in enumerate(unassigned, 1):
        n = _pdf_count(course, cfg.sync.inbox_dir)
        print(f"  {i:<4} {course.label[:30]:<30} {course.course_id:<8} {n:>5}")
    print()


def _manage_single_semester(cfg: Config, semester: str) -> bool:
    changed = False
    while True:
        _print_semester_course_toggles(cfg, semester)
        sel = _prompt("  Kursnummer toggeln (oder q)")
        if sel.lower() in ("q", "quit", "exit", "b", "back"):
            return changed
        try:
            idx = int(sel)
        except ValueError:
            print("  Ungültige Eingabe.\n")
            continue
        if not (1 <= idx <= len(cfg.courses)):
            print("  Nummer außerhalb des Bereichs.\n")
            continue

        course = cfg.courses[idx - 1]
        new_semester = None if course.semester == semester else semester
        if _set_course_semester(cfg, idx - 1, new_semester):
            changed = True


def manage_semesters(cfg: Config) -> bool:
    if not cfg.courses:
        print("\n  Keine Kurse zum Pflegen.\n")
        return False

    changed = _auto_migrate_unassigned_courses(cfg)
    while True:
        _print_semester_overview(cfg)
        sel = _prompt("  Semester wählen (oder q)").lower()
        if sel in ("q", "quit", "exit", "b", "back"):
            return changed
        if sel in ("u", "unassigned", "nicht zugeordnet"):
            _print_unassigned_courses(cfg)
            continue
        try:
            idx = int(sel)
        except ValueError:
            print("  Ungültige Eingabe.\n")
            continue
        if not (1 <= idx <= len(KNOWN_SEMESTERS)):
            print("  Nummer außerhalb des Bereichs.\n")
            continue
        if _manage_single_semester(cfg, KNOWN_SEMESTERS[idx - 1]):
            changed = True


def trigger_sync(cfg: Config) -> None:
    from moodle_sync.sync import run_sync
    print("\n  Starte Sync…\n")
    result = run_sync(cfg, dry_run=False)
    print(f"\n  Fertig: {result.new_files} neu, {result.updated_files} aktualisiert,")
    print(f"  {result.skipped_files} unverändert, {len(result.errors)} Fehler.\n")


# ---------- Main loop ----------

MENU = """
================================================
   moodle-sync — Kurs-Pflege
================================================

  [1] Kurse anzeigen
  [2] Kurs hinzufügen
  [3] Kurs entfernen
  [4] Kurs umbenennen
  [5] Semester pflegen
  [6] Sync sofort ausführen
  [q] Beenden
"""


def run_menu(cfg: Config) -> int:
    _auto_migrate_unassigned_courses(cfg)
    while True:
        print(MENU)
        choice = input("  Auswahl: ").strip().lower()
        if choice == "1":
            list_courses(cfg)
        elif choice == "2":
            if add_course(cfg):
                cfg = config_mod.load(cfg.config_path)  # reload after change
        elif choice == "3":
            if remove_course(cfg):
                cfg = config_mod.load(cfg.config_path)
        elif choice == "4":
            if rename_course(cfg):
                cfg = config_mod.load(cfg.config_path)
        elif choice == "5":
            if manage_semesters(cfg):
                cfg = config_mod.load(cfg.config_path)
        elif choice == "6":
            trigger_sync(cfg)
        elif choice in ("q", "quit", "exit"):
            print("\n  Bis bald!\n")
            return 0
        else:
            print("  Ungültige Auswahl.")
