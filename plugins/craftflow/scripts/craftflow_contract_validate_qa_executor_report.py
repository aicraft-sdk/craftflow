#!/usr/bin/env python3
"""
craftflow_contract_validate_qa_executor_report.py

The report-on-disk rules of the qa-executor contract, split from craftflow_contract_validate_qa_executor.py. The router seeds
`.craftflow/qa/<uuid>/report.md` from templates/qa-report.template.md before the dispatch, so a file that merely exists proves nothing.
The report must be:
  - the workflow's own `.craftflow/qa/<uuid>/report.md` when the uuid is known (any `wf-...` path otherwise);
  - filled: none of the template's own `{placeholder}` tokens left in the report's prose (read from the template, so a token added there is
    covered; text in code spans and closed fences, and a route path such as `/orders/{id}`, is not checked);
  - in agreement with the contract: the `**Verdict:**` line is STATUS, and the failure-class table carries one integer row per
    FAILURE_CLASS_COUNTS key equal to the contract's count.

`report_violations(...)` returns [{"field", "reason"}, ...]; it never raises.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, List, Optional

TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "qa-report.template.md"
REPORT_RE = re.compile(r"^\.craftflow/qa/wf-[A-Za-z0-9-]+/report\.md$")
COUNT_KEYS = ("missing_input", "wrong_guess", "defect", "unconfirmed")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_CODE = re.compile(r"^(`{3,}|~{3,}).*?^\1[ \t]*$|`[^`\n]*`", re.S | re.M)
_TOKEN = re.compile(r"(?<!\$)\{[^{}\n]*[A-Za-z][^{}\n]*\}")
_VERDICT = re.compile(r"^\*\*Verdict:\*\*[ \t]*(.*?)[ \t]*$", re.M)


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _prose(text: str) -> str:
    """The text outside HTML comments, closed code fences and inline code spans (an unclosed fence hides nothing)."""
    return _CODE.sub("", _COMMENT.sub("", text))


def template_tokens() -> List[str]:
    """The `{placeholder}` tokens the seeded template carries in its prose (not in comments or code)."""
    return sorted(set(_TOKEN.findall(_prose(TEMPLATE.read_text(encoding="utf-8")))))


def _rows(text: str) -> dict:
    found = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.strip().startswith("|") and len(cells) == 2 and cells[0] in {k.replace("_", "-") for k in COUNT_KEYS}:
            found.setdefault(cells[0], cells[1])
    return found


def report_violations(rationale: dict, status: str, project: Optional[str], uuid: Optional[str], report_required: bool) -> List[dict]:
    out: List[dict] = []

    def bad(reason: str) -> None:
        out.append({"field": "REPORT_FILE", "reason": reason})

    report = rationale.get("REPORT_FILE")
    if not isinstance(report, str) or not REPORT_RE.fullmatch(report):
        bad("REPORT_FILE is `.craftflow/qa/<workflow_uuid>/report.md`, project-relative")
        return out
    if uuid is not None and report != f".craftflow/qa/{uuid}/report.md":
        bad(f"REPORT_FILE is {report}, not this workflow's own .craftflow/qa/{uuid}/report.md")
        return out
    if project is None:
        if report_required:
            bad("a PASS needs the report on disk: validate with --project so the file can be checked")
        return out
    path = Path(project) / report
    if not path.is_file():
        bad(f"{report} is not a file under the project: prose is not a report")
        return out
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        bad(f"the report cannot be read: {exc}")
        return out
    out.extend({"field": "REPORT_FILE", "reason": r} for r in text_violations(text, status, rationale.get("FAILURE_CLASS_COUNTS")))
    return out


def text_violations(text: str, status: Any, counts: Any) -> List[str]:
    """What is wrong with a report's content: a placeholder left, a Verdict line that is not `status`, a failure-class row missing or
    different from `counts` (a dict of the four COUNT_KEYS). Shared with the LV-QA judge."""
    out: List[str] = []
    try:
        tokens = template_tokens()
    except (OSError, UnicodeDecodeError) as exc:
        return [f"the report template cannot be read: {exc}"]
    body = _COMMENT.sub("", text)
    prose = _prose(text)
    left = [t for t in tokens if t in prose]
    if left:
        out.append(f"the report still carries template placeholders {left[:4]}: the seeded skeleton was not filled")
    verdict = _VERDICT.search(body)
    if verdict is None or verdict.group(1).strip(" *`") != status:
        out.append(f"the report's Verdict line is {verdict.group(1) if verdict else 'absent'!r}, the contract STATUS is {status}")
    rows = _rows(body)
    if isinstance(counts, dict):
        for key in COUNT_KEYS:
            cell = rows.get(key.replace("_", "-"))
            if cell is None or not re.fullmatch(r"\d+", cell):
                out.append(f"the report's failure-class table has no integer row for {key.replace('_', '-')} (got {cell!r}): zeros are written, not left blank")
            elif _int(counts.get(key)) and int(cell) != counts[key]:
                out.append(f"the report's failure-class table says {key.replace('_', '-')} {cell}, FAILURE_CLASS_COUNTS says {counts[key]}")
    return out
