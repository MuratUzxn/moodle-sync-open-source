from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

from moodle_sync.paths import course_dir, ensure_dir, sanitize_path_component

log = logging.getLogger(__name__)

CHUNK_SIZE = 64 * 1024


class DownloadError(RuntimeError):
    pass


def add_token(url: str, token: str) -> str:
    # The returned URL embeds the auth token as a query parameter; never log it
    # directly. Pass it through `_safe_url()` before including it in diagnostics.
    parts = urlparse(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["token"] = token
    return urlunparse(parts._replace(query=urlencode(query)))


def _safe_url(url: str) -> str:
    """Return a copy of `url` with any `token` query parameter masked."""
    parts = urlparse(url)
    if not parts.query:
        return url
    query = parse_qsl(parts.query, keep_blank_values=True)
    masked = [(k, "REDACTED" if k == "token" else v) for k, v in query]
    return urlunparse(parts._replace(query=urlencode(masked)))


def archive_existing(target: Path, old_timemodified: int) -> Path | None:
    if not target.exists():
        return None
    stem = target.stem
    suffix = target.suffix
    archive_name = f"{stem}.v{old_timemodified}{suffix}"
    archive_path = target.with_name(archive_name)
    counter = 1
    while archive_path.exists():
        archive_path = target.with_name(f"{stem}.v{old_timemodified}.{counter}{suffix}")
        counter += 1
    target.rename(archive_path)
    log.info("Archived previous version: %s -> %s", target.name, archive_path.name)
    return archive_path


def resolve_target_path(
    inbox_dir: Path,
    course_label: str,
    filename: str,
    section_name: str,
    *,
    existing_paths: dict[Path, str],
    own_url: str,
    course_semester: str | None = None,
    create_dirs: bool = True,
) -> Path:
    """Pick a local path for a file.

    Adds a section suffix if another file from a different URL would collide.
    """
    target_course_dir = course_dir(inbox_dir, course_label, course_semester)
    if create_dirs:
        target_course_dir = ensure_dir(target_course_dir)
    safe_name = sanitize_path_component(filename)
    candidate = target_course_dir / safe_name

    if candidate in existing_paths and existing_paths[candidate] != own_url:
        stem = Path(safe_name).stem
        suffix = Path(safe_name).suffix
        sect = sanitize_path_component(section_name) if section_name else "section"
        candidate = target_course_dir / f"{stem}__{sect}{suffix}"
        idx = 2
        while candidate in existing_paths and existing_paths[candidate] != own_url:
            candidate = target_course_dir / f"{stem}__{sect}-{idx}{suffix}"
            idx += 1

    return candidate


def download_with_retries(
    url: str,
    target: Path,
    *,
    timeout: int,
    max_retries: int,
    backoff_sec: int,
    expected_size: int | None = None,
) -> None:
    ensure_dir(target.parent)
    partial = target.with_suffix(target.suffix + ".partial")
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            with requests.get(url, stream=True, timeout=timeout) as resp:
                if resp.status_code != 200:
                    raise DownloadError(
                        f"HTTP {resp.status_code} for {target.name}: "
                        f"{resp.text[:200]!r}"
                    )
                ctype = resp.headers.get("Content-Type", "")
                if "text/html" in ctype.lower():
                    raise DownloadError(
                        f"Server returned HTML instead of file (likely auth): "
                        f"{resp.text[:200]!r}"
                    )
                with partial.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                        if chunk:
                            f.write(chunk)
            if expected_size is not None and expected_size > 0:
                actual = partial.stat().st_size
                if actual != expected_size:
                    log.warning(
                        "Size mismatch for %s: expected %d, got %d (continuing)",
                        target.name, expected_size, actual,
                    )
            os.replace(partial, target)
            return
        except (requests.RequestException, DownloadError, OSError) as exc:
            last_exc = exc
            log.warning("Download attempt %d/%d failed for %s: %s",
                        attempt, max_retries, target.name, exc)
            if partial.exists():
                try:
                    partial.unlink()
                except OSError:
                    pass
            if attempt < max_retries:
                wait = backoff_sec * (2 ** (attempt - 1))
                time.sleep(wait)

    raise DownloadError(f"Download failed after {max_retries} attempts: {last_exc}")
