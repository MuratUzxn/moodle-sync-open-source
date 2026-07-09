from __future__ import annotations

import subprocess
from types import SimpleNamespace

from moodle_sync import notify as notify_mod


def test_delete_old_reminders_returns_deleted_count(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="3\n", stderr="")

    monkeypatch.setattr(notify_mod.subprocess, "run", fake_run)

    deleted = notify_mod.delete_old_reminders("Moodle Sync", older_than_days=7)

    assert deleted == 3
    assert calls == [["osascript", "-e", calls[0][2]]]
    assert 'exists list "Moodle Sync"' in calls[0][2]
    assert "7 * days" in calls[0][2]


def test_delete_old_reminders_missing_list_returns_zero(monkeypatch):
    monkeypatch.setattr(
        notify_mod.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="0\n", stderr=""),
    )

    assert notify_mod.delete_old_reminders("Moodle Sync", older_than_days=7) == 0


def test_delete_old_reminders_nonzero_logs_and_returns_zero(monkeypatch, caplog):
    monkeypatch.setattr(
        notify_mod.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="Reminders access denied",
        ),
    )

    assert notify_mod.delete_old_reminders("Moodle Sync", older_than_days=7) == 0
    assert "Reminder cleanup failed" in caplog.text


def test_delete_old_reminders_subprocess_error_logs_and_returns_zero(monkeypatch, caplog):
    def fake_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="osascript", timeout=30)

    monkeypatch.setattr(notify_mod.subprocess, "run", fake_run)

    assert notify_mod.delete_old_reminders("Moodle Sync", older_than_days=7) == 0
    assert "Reminder cleanup failed" in caplog.text


def test_quote_escapes_backslash_and_quote():
    assert notify_mod._quote_for_applescript('he said "hi"') == 'he said \\"hi\\"'
    assert notify_mod._quote_for_applescript("path\\file") == "path\\\\file"


def test_quote_strips_newline_injection():
    payload = 'foo"\ndo shell script "echo pwned"'
    quoted = notify_mod._quote_for_applescript(payload)
    assert "\n" not in quoted
    line = f'display notification "{quoted}"'
    assert "\n" not in line


def test_quote_strips_carriage_return_and_tab():
    assert "\r" not in notify_mod._quote_for_applescript("a\rb")
    assert "\t" not in notify_mod._quote_for_applescript("a\tb")


def test_quote_preserves_unicode():
    assert notify_mod._quote_for_applescript("Übung — Größenklasse") == "Übung — Größenklasse"
