from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import requests

log = logging.getLogger(__name__)


class MoodleError(RuntimeError):
    pass


class InvalidTokenError(MoodleError):
    pass


@dataclass
class MoodleFile:
    fileurl: str
    filename: str
    filesize: int
    timemodified: int
    mimetype: str | None
    section_name: str
    section_id: int
    module_name: str
    module_type: str
    # Submission-Tracking (Tier 1+2):
    # is_assignment=True bedeutet: dieses File ist Teil einer Abgabe (entweder direkt
    # als mod_assign-Anhang = Tier 1, oder mod_resource in derselben Sektion wie ein
    # mod_assign mit duedate = Tier 2). duedate ist ein unix timestamp.
    is_assignment: bool = False
    duedate: int | None = None
    assignment_name: str | None = None


class MoodleClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: int = 30,
        max_retries: int = 3,
        backoff_sec: int = 30,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_sec = backoff_sec
        self._session = requests.Session()

    @property
    def endpoint(self) -> str:
        return f"{self.base_url}/webservice/rest/server.php"

    def call(self, function: str, **params: Any) -> Any:
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self._session.post(
                    self.endpoint,
                    data={
                        "wstoken": self.token,
                        "wsfunction": function,
                        "moodlewsrestformat": "json",
                        **{k: v for k, v in params.items() if v is not None},
                    },
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict) and data.get("exception"):
                    code = data.get("errorcode", "")
                    message = data.get("message", "")
                    if code == "invalidtoken":
                        raise InvalidTokenError(f"Invalid Moodle token: {message}")
                    raise MoodleError(f"Moodle API error [{code}]: {message}")
                return data
            except InvalidTokenError:
                raise
            except (requests.RequestException, MoodleError, ValueError) as exc:
                last_exc = exc
                log.warning("API call %s attempt %d/%d failed: %s",
                            function, attempt, self.max_retries, exc)
                if attempt < self.max_retries:
                    time.sleep(self.backoff_sec * (2 ** (attempt - 1)))
        raise MoodleError(f"API call {function} failed after {self.max_retries} attempts: {last_exc}")

    def site_info(self) -> dict[str, Any]:
        return self.call("core_webservice_get_site_info")

    def my_courses(self, userid: int) -> list[dict[str, Any]]:
        result = self.call("core_enrol_get_users_courses", userid=userid)
        if not isinstance(result, list):
            raise MoodleError(f"Unexpected response type for users_courses: {type(result).__name__}")
        return result

    def course_contents(self, courseid: int) -> list[dict[str, Any]]:
        result = self.call("core_course_get_contents", courseid=courseid)
        if not isinstance(result, list):
            raise MoodleError(f"Unexpected response type for course_contents: {type(result).__name__}")
        return result

    def assignments_for_course(self, courseid: int) -> list[dict[str, Any]]:
        """Liefert mod_assign-Aufgaben des Kurses mit duedate + introattachments.

        Antwort schlechtes Schema:
        {
          "courses": [
            {
              "id": <courseid>,
              "assignments": [
                {
                  "id": <assign_id>, "cmid": <cm_id>, "name": "...",
                  "duedate": <unix>, "allowsubmissionsfromdate": <unix>,
                  "introattachments": [
                    {"filename": "...", "fileurl": "...", "filesize": ..., ...}
                  ],
                  ...
                }
              ]
            }
          ]
        }
        Gibt nur die assignments-Liste des angeforderten Kurses zurück, oder [].
        Bei Fehler: leere Liste (kein Crash — manche Kurse haben einfach keine).
        """
        try:
            data = self.call("mod_assign_get_assignments", **{"courseids[0]": courseid})
        except MoodleError as exc:
            log.warning("mod_assign_get_assignments failed for course %d: %s", courseid, exc)
            return []
        if not isinstance(data, dict):
            return []
        for c in data.get("courses", []) or []:
            try:
                if int(c.get("id", -1)) == courseid:
                    return c.get("assignments", []) or []
            except (TypeError, ValueError):
                continue
        return []

    def list_course_files(
        self,
        courseid: int,
        *,
        assignments: list[dict[str, Any]] | None = None,
    ) -> list[MoodleFile]:
        sections = self.course_contents(courseid)
        assigns = assignments if assignments is not None else self.assignments_for_course(courseid)

        # cmid -> assignment-info (für Cross-Referenz Tier 2)
        assigns_by_cmid: dict[int, dict[str, Any]] = {}
        for a in assigns:
            try:
                cmid = int(a.get("cmid", 0))
                if cmid > 0:
                    assigns_by_cmid[cmid] = a
            except (TypeError, ValueError):
                continue

        # Pro Sektion: liste der mod_assigns in dieser Sektion (für Tier 2-Inheritance)
        # → mappe section_id auf earliest-upcoming duedate + Assignment-Name
        section_assignment_info: dict[int, tuple[int, str]] = {}  # section_id -> (duedate, name)
        for section in sections:
            section_id = int(section.get("id", 0))
            best_due: int | None = None
            best_name: str | None = None
            for module in section.get("modules", []) or []:
                if str(module.get("modname", "")) != "assign":
                    continue
                cmid = int(module.get("id", 0))
                a = assigns_by_cmid.get(cmid)
                if not a:
                    continue
                due = int(a.get("duedate", 0) or 0)
                if due <= 0:
                    continue
                if best_due is None or due < best_due:
                    best_due = due
                    best_name = str(a.get("name", "") or "")
            if best_due is not None and best_name:
                section_assignment_info[section_id] = (best_due, best_name)

        files: list[MoodleFile] = []

        for section in sections:
            section_name = str(section.get("name", "") or "")
            section_id = int(section.get("id", 0))
            section_due_info = section_assignment_info.get(section_id)

            for module in section.get("modules", []) or []:
                modname = str(module.get("modname", ""))
                module_name = str(module.get("name", ""))

                if modname in ("resource", "folder"):
                    # Tier 2: PDFs aus der gleichen Sektion wie ein mod_assign
                    # erben das duedate
                    is_assign = section_due_info is not None
                    duedate = section_due_info[0] if section_due_info else None
                    assign_name = section_due_info[1] if section_due_info else None

                    contents = module.get("contents") or []
                    for c in contents:
                        if c.get("type") != "file":
                            continue
                        fileurl = str(c.get("fileurl", ""))
                        filename = str(c.get("filename", ""))
                        if not fileurl or not filename:
                            continue
                        files.append(MoodleFile(
                            fileurl=fileurl,
                            filename=filename,
                            filesize=int(c.get("filesize", 0) or 0),
                            timemodified=int(c.get("timemodified", 0) or 0),
                            mimetype=c.get("mimetype"),
                            section_name=section_name,
                            section_id=section_id,
                            module_name=module_name,
                            module_type=modname,
                            is_assignment=is_assign,
                            duedate=duedate,
                            assignment_name=assign_name,
                        ))

                elif modname == "assign":
                    # Tier 1: PDFs aus mod_assign.introattachments
                    cmid = int(module.get("id", 0))
                    a = assigns_by_cmid.get(cmid)
                    if not a:
                        continue
                    due = int(a.get("duedate", 0) or 0)
                    assign_name = str(a.get("name", "") or module_name)
                    for c in a.get("introattachments", []) or []:
                        fileurl = str(c.get("fileurl", ""))
                        filename = str(c.get("filename", ""))
                        if not fileurl or not filename:
                            continue
                        files.append(MoodleFile(
                            fileurl=fileurl,
                            filename=filename,
                            filesize=int(c.get("filesize", 0) or 0),
                            timemodified=int(c.get("timemodified", 0) or 0),
                            mimetype=c.get("mimetype"),
                            section_name=section_name,
                            section_id=section_id,
                            module_name=module_name,
                            module_type=modname,
                            is_assignment=True,
                            duedate=due if due > 0 else None,
                            assignment_name=assign_name,
                        ))

        return files
