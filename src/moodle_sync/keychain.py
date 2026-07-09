"""macOS Keychain wrapper using the `security` CLI."""
from __future__ import annotations

import subprocess


class KeychainError(RuntimeError):
    pass


def get_password(service: str, account: str) -> str:
    proc = subprocess.run(
        ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        msg = proc.stderr.strip() or proc.stdout.strip() or "unknown error"
        raise KeychainError(
            f"Could not read keychain entry (service={service!r}, account={account!r}): {msg}"
        )
    return proc.stdout.rstrip("\n")


def set_password(service: str, account: str, password: str) -> None:
    proc = subprocess.run(
        [
            "security",
            "add-generic-password",
            "-s", service,
            "-a", account,
            "-w", password,
            "-U",
            "-D", "moodle-sync token",
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        msg = proc.stderr.strip() or proc.stdout.strip() or "unknown error"
        raise KeychainError(f"Could not write keychain entry: {msg}")


def delete_password(service: str, account: str) -> bool:
    proc = subprocess.run(
        ["security", "delete-generic-password", "-s", service, "-a", account],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0
