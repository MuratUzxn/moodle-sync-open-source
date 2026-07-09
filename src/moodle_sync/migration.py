from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from moodle_sync.config import Config
from moodle_sync.lockfile import LockFile
from moodle_sync.paths import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_INBOX_DIR,
    DEFAULT_LOCK_PATH,
    DEFAULT_STATE_PATH,
    OLD_DEFAULT_INBOX_DIR,
    course_dir,
    ensure_dir,
    expand,
    legacy_unassigned_course_dir,
)
from moodle_sync.state import load as load_state, save as save_state


class MigrationError(RuntimeError):
    pass


@dataclass
class InboxMigrationPlan:
    config_path: Path
    state_path: Path
    old_dir: Path
    new_dir: Path
    current_inbox_dir: Path
    should_migrate: bool
    source_exists: bool
    target_exists: bool
    state_entries_to_update: int
    blockers: list[str] = field(default_factory=list)


@dataclass
class InboxMigrationResult:
    plan: InboxMigrationPlan
    moved_folder: bool = False
    config_updated: bool = False
    state_entries_updated: int = 0
    config_backup: Path | None = None
    state_backup: Path | None = None


@dataclass
class UnassignedCourseMigrationResult:
    moved_folders: int = 0
    state_entries_updated: int = 0
    blockers: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.moved_folders > 0 or self.state_entries_updated > 0


_INBOX_LINE_RE = re.compile(
    r'^(?P<prefix>\s*inbox_dir\s*=\s*)(?P<quote>["\'])(?P<value>.*?)(?P=quote)(?P<suffix>\s*)$',
    re.MULTILINE,
)


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True


def _toml_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _next_backup_path(path: Path) -> Path:
    candidate = path.with_suffix(path.suffix + ".bak")
    if not candidate.exists():
        return candidate
    counter = 1
    while True:
        numbered = path.with_suffix(path.suffix + f".bak.{counter}")
        if not numbered.exists():
            return numbered
        counter += 1


def _backup(path: Path) -> Path:
    backup_path = _next_backup_path(path)
    shutil.copy2(path, backup_path)
    return backup_path


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _replace_config_inbox(text: str, old_dir: Path, new_dir: Path) -> tuple[str, bool]:
    changed = False

    def replace(match: re.Match[str]) -> str:
        nonlocal changed
        value = match.group("value")
        if expand(value) != old_dir:
            return match.group(0)
        changed = True
        return f'{match.group("prefix")}"{_toml_escape(str(new_dir))}"{match.group("suffix")}'

    return _INBOX_LINE_RE.sub(replace, text, count=1), changed


def _count_state_paths(state_path: Path, old_dir: Path) -> int:
    if not state_path.exists():
        return 0
    state = load_state(state_path)
    count = 0
    for entry in state.files.values():
        if _is_relative_to(Path(entry.local_path), old_dir):
            count += 1
    return count


def _rewrite_state_paths(state_path: Path, old_dir: Path, new_dir: Path) -> int:
    state = load_state(state_path)
    count = 0
    for entry in state.files.values():
        local = Path(entry.local_path)
        try:
            rel = local.relative_to(old_dir)
        except ValueError:
            continue
        entry.local_path = str(new_dir / rel)
        count += 1
    if count:
        save_state(state_path, state)
    return count


def migrate_unassigned_course_dirs(config: Config) -> UnassignedCourseMigrationResult:
    """Move legacy unassigned course folders into `Keine Zuordnung`.

    The config keeps representing unassigned courses as `semester=None`; this
    helper only migrates the filesystem and state paths from the old flat layout.
    """
    result = UnassignedCourseMigrationResult()
    state_path = expand(config.sync.state_path)
    state = load_state(state_path)
    state_changed = False

    for course in config.courses:
        if course.semester is not None:
            continue

        old_dir = legacy_unassigned_course_dir(config.sync.inbox_dir, course.label)
        new_dir = course_dir(config.sync.inbox_dir, course.label, None)
        if old_dir == new_dir:
            continue

        old_exists = old_dir.exists()
        new_exists = new_dir.exists()
        if old_exists and new_exists:
            result.blockers.append(
                f"Zielordner existiert schon für '{course.label}': {new_dir}"
            )
            continue

        if old_exists:
            ensure_dir(new_dir.parent)
            shutil.move(str(old_dir), str(new_dir))
            result.moved_folders += 1

        for entry in state.files.values():
            if entry.course_id != course.course_id:
                continue
            local = Path(entry.local_path)
            try:
                rel = local.relative_to(old_dir)
            except ValueError:
                continue
            entry.local_path = str(new_dir / rel)
            result.state_entries_updated += 1
            state_changed = True

    if state_changed:
        save_state(state_path, state)

    return result


def build_inbox_migration_plan(
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    state_path: Path = DEFAULT_STATE_PATH,
    current_inbox_dir: Path = OLD_DEFAULT_INBOX_DIR,
    old_dir: Path = OLD_DEFAULT_INBOX_DIR,
    new_dir: Path = DEFAULT_INBOX_DIR,
) -> InboxMigrationPlan:
    config_path = expand(config_path)
    state_path = expand(state_path)
    current_inbox_dir = expand(current_inbox_dir)
    old_dir = expand(old_dir)
    new_dir = expand(new_dir)
    should_migrate = current_inbox_dir == old_dir

    blockers: list[str] = []
    if not config_path.exists():
        blockers.append(f"Config not found: {config_path}")
    if should_migrate:
        if not old_dir.exists():
            blockers.append(f"Source inbox does not exist: {old_dir}")
        if new_dir.exists():
            blockers.append(f"Target inbox already exists: {new_dir}")

    return InboxMigrationPlan(
        config_path=config_path,
        state_path=state_path,
        old_dir=old_dir,
        new_dir=new_dir,
        current_inbox_dir=current_inbox_dir,
        should_migrate=should_migrate,
        source_exists=old_dir.exists(),
        target_exists=new_dir.exists(),
        state_entries_to_update=(
            _count_state_paths(state_path, old_dir) if should_migrate else 0
        ),
        blockers=blockers,
    )


def format_migration_plan(plan: InboxMigrationPlan) -> str:
    lines = [
        "Inbox migration preview",
        f"  Current inbox: {plan.current_inbox_dir}",
        f"  Old inbox:     {plan.old_dir}",
        f"  New inbox:     {plan.new_dir}",
    ]
    if not plan.should_migrate:
        lines.append("  Action:        no-op; configured inbox is not the old default")
        return "\n".join(lines)

    lines.extend([
        f"  Move folder:   {'yes' if plan.source_exists else 'no'}",
        "  Config:        update inbox_dir",
        f"  State:         update {plan.state_entries_to_update} local_path entries",
    ])
    if plan.blockers:
        lines.append("  Cannot apply:")
        lines.extend(f"    - {msg}" for msg in plan.blockers)
    else:
        lines.append("  Status:        ready; run again with --apply to migrate")
    return "\n".join(lines)


def migrate_inbox(
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    state_path: Path = DEFAULT_STATE_PATH,
    current_inbox_dir: Path = OLD_DEFAULT_INBOX_DIR,
    old_dir: Path = OLD_DEFAULT_INBOX_DIR,
    new_dir: Path = DEFAULT_INBOX_DIR,
    lock_path: Path = DEFAULT_LOCK_PATH,
) -> InboxMigrationResult:
    lock_path = expand(lock_path)
    with LockFile(lock_path):
        plan = build_inbox_migration_plan(
            config_path=config_path,
            state_path=state_path,
            current_inbox_dir=current_inbox_dir,
            old_dir=old_dir,
            new_dir=new_dir,
        )
        if plan.blockers:
            raise MigrationError("; ".join(plan.blockers))
        if not plan.should_migrate:
            return InboxMigrationResult(plan=plan)

        config_text = plan.config_path.read_text(encoding="utf-8")
        new_config_text, config_changed = _replace_config_inbox(
            config_text,
            plan.old_dir,
            plan.new_dir,
        )
        if not config_changed:
            raise MigrationError(
                f"Could not find inbox_dir pointing to {plan.old_dir} in {plan.config_path}"
            )

        result = InboxMigrationResult(plan=plan)
        result.config_backup = _backup(plan.config_path)
        if plan.state_path.exists():
            result.state_backup = _backup(plan.state_path)

        ensure_dir(plan.new_dir.parent)
        plan.old_dir.rename(plan.new_dir)
        result.moved_folder = True

        try:
            _write_text_atomic(plan.config_path, new_config_text)
            result.config_updated = True
            if plan.state_path.exists():
                result.state_entries_updated = _rewrite_state_paths(
                    plan.state_path,
                    plan.old_dir,
                    plan.new_dir,
                )
        except Exception:
            if result.moved_folder and plan.new_dir.exists() and not plan.old_dir.exists():
                plan.new_dir.rename(plan.old_dir)
            raise

        return result
