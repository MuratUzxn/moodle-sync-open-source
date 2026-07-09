from __future__ import annotations

import sys
from pathlib import Path

from moodle_sync.paths import (
    DEFAULT_LAUNCHD_ERR,
    DEFAULT_LAUNCHD_OUT,
    LAUNCHD_LABEL,
)


def render_plist(*, python_path: str, repo_dir: str, schedule_times: list[tuple[int, int]]) -> str:
    if not schedule_times:
        raise ValueError("schedule_times must contain at least one (hour, minute) tuple")
    interval_blocks = "\n".join(
        f"        <dict><key>Hour</key><integer>{h}</integer><key>Minute</key><integer>{m}</integer></dict>"
        for h, m in schedule_times
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{LAUNCHD_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>{python_path}</string>
        <string>-m</string>
        <string>moodle_sync</string>
        <string>sync</string>
    </array>
    <key>WorkingDirectory</key>
    <string>{repo_dir}</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin</string>
        <key>LANG</key>
        <string>en_US.UTF-8</string>
        <key>PYTHONPATH</key>
        <string>{repo_dir}/src</string>
    </dict>
    <key>StartCalendarInterval</key>
    <array>
{interval_blocks}
    </array>
    <key>RunAtLoad</key>
    <false/>
    <key>ThrottleInterval</key>
    <integer>60</integer>
    <key>StandardOutPath</key>
    <string>{DEFAULT_LAUNCHD_OUT}</string>
    <key>StandardErrorPath</key>
    <string>{DEFAULT_LAUNCHD_ERR}</string>
    <key>ProcessType</key>
    <string>Background</string>
    <key>LowPriorityIO</key>
    <true/>
    <key>Nice</key>
    <integer>5</integer>
</dict>
</plist>
"""


def detect_python_path() -> str:
    return sys.executable


def detect_repo_dir() -> str:
    # The package is installed in editable mode under src/, so go up from this file
    # to the repo root: <repo>/src/moodle_sync/plist_template.py -> <repo>
    return str(Path(__file__).resolve().parents[2])
