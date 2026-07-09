from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Filter:
    require_pdf: bool = True
    filename_patterns: tuple[str, ...] | None = None
    section_patterns: tuple[str, ...] | None = None
    case_insensitive: bool = True
    combine: Literal["and", "or"] = "and"

    def __post_init__(self) -> None:
        if self.combine not in ("and", "or"):
            raise ValueError(f"combine must be 'and' or 'or', got {self.combine!r}")


def _is_pdf(filename: str, mimetype: str | None) -> bool:
    if mimetype and mimetype.lower() == "application/pdf":
        return True
    return filename.lower().endswith(".pdf")


def _match_any(value: str, patterns: tuple[str, ...], case_insensitive: bool) -> bool:
    if case_insensitive:
        v = value.casefold()
        return any(p.casefold() in v for p in patterns)
    return any(p in value for p in patterns)


def matches(
    *,
    filename: str,
    section_name: str,
    mimetype: str | None,
    flt: Filter,
) -> bool:
    if flt.require_pdf and not _is_pdf(filename, mimetype):
        return False

    has_filename_filter = bool(flt.filename_patterns)
    has_section_filter = bool(flt.section_patterns)

    if not has_filename_filter and not has_section_filter:
        return True

    fname_match = (
        not has_filename_filter
        or _match_any(filename, flt.filename_patterns or (), flt.case_insensitive)
    )
    section_match = (
        not has_section_filter
        or _match_any(section_name, flt.section_patterns or (), flt.case_insensitive)
    )

    if has_filename_filter and has_section_filter:
        if flt.combine == "and":
            return fname_match and section_match
        return fname_match or section_match

    return fname_match and section_match
