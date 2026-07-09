from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from moodle_sync.paths import ensure_dir, expand

_FMT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"


def setup_logging(log_path: str | Path, *, level: int = logging.INFO, console: bool = True) -> None:
    log_path = expand(log_path)
    ensure_dir(log_path.parent)

    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=2 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(_FMT, _DATEFMT))
    root.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(logging.Formatter(_FMT, _DATEFMT))
        root.addHandler(console_handler)
