"""macOS notification wrapper via osascript."""
from __future__ import annotations

import logging
import shlex
import subprocess

log = logging.getLogger(__name__)


def _quote_for_applescript(s: str) -> str:
    # Newlines/tabs would close the AppleScript string literal and let attacker-controlled
    # input append further statements (e.g. `do shell script`). Strip them first.
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return s.replace("\\", "\\\\").replace('"', '\\"')


def notify(title: str, message: str, *, subtitle: str | None = None, sound: str | None = None) -> None:
    parts = [f'display notification "{_quote_for_applescript(message)}"']
    parts.append(f'with title "{_quote_for_applescript(title)}"')
    if subtitle:
        parts.append(f'subtitle "{_quote_for_applescript(subtitle)}"')
    if sound:
        parts.append(f'sound name "{_quote_for_applescript(sound)}"')
    script = " ".join(parts)

    try:
        subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Notification failed: %s (script=%s)", exc, shlex.quote(script))


def create_reminder(title: str, *, list_name: str = "Moodle Sync", body: str | None = None) -> bool:
    """Erzeugt eine Apple-Reminder mit Fälligkeit "jetzt".

    Synct via iCloud auf iPhone + iPad und triggert dort eine Banner-Notification.
    Erzeugt die Liste bei Bedarf neu. Erste Aufruf-Berechtigung muss interaktiv
    gegeben werden (System-Dialog "Reminders-Zugriff erlauben").

    Returns:
        True bei Erfolg, False bei Fehler.
    """
    title_q = _quote_for_applescript(title)
    list_q = _quote_for_applescript(list_name)
    body_clause = ""
    if body:
        body_q = _quote_for_applescript(body)
        body_clause = f', body:"{body_q}"'

    script = f'''
        tell application "Reminders"
            if not (exists list "{list_q}") then
                make new list with properties {{name:"{list_q}"}}
            end if
            tell list "{list_q}"
                make new reminder with properties {{name:"{title_q}", remind me date:(current date){body_clause}}}
            end tell
        end tell
    '''
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            log.warning("Reminder creation failed: %s", proc.stderr.strip() or proc.stdout.strip())
            return False
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Reminder creation failed: %s", exc)
        return False


def delete_old_reminders(list_name: str, *, older_than_days: int = 7) -> int:
    """Loescht Apple-Reminder aus der Liste, die aelter als ``older_than_days`` sind.

    Returns:
        Anzahl geloeschter Reminder. Bei Fehlern wird gewarnt und 0 zurueckgegeben.
    """
    if older_than_days <= 0:
        return 0

    list_q = _quote_for_applescript(list_name)
    script = f'''
        tell application "Reminders"
            if not (exists list "{list_q}") then
                return 0
            end if
            set cutoffDate to (current date) - ({older_than_days} * days)
            tell list "{list_q}"
                set oldReminders to (reminders whose remind me date comes before cutoffDate)
                set deletedCount to 0
                repeat with oldReminder in oldReminders
                    try
                        delete (contents of oldReminder)
                        set deletedCount to deletedCount + 1
                    end try
                end repeat
            end tell
            return deletedCount
        end tell
    '''
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if proc.returncode != 0:
            log.warning("Reminder cleanup failed: %s", proc.stderr.strip() or proc.stdout.strip())
            return 0
        try:
            return int(proc.stdout.strip() or "0")
        except ValueError:
            log.warning("Reminder cleanup returned unexpected output: %s", proc.stdout.strip())
            return 0
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Reminder cleanup failed: %s", exc)
        return 0
