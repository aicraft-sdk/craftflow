#!/usr/bin/env python3
"""
craftflow_contract_validate_qa_researcher.py

Cross-field rules for the qa-researcher Router Contract that the field-level schema
(schemas/qa-researcher.json) cannot express. Used by craftflow_contract_validate_pilot.py
for `--agent qa-researcher`:

1. STATUS BLOCKED needs NEXT_ACTION gate and a non-empty GRANT_NEEDED; on any other STATUS
   GRANT_NEEDED stays empty and NEXT_ACTION is not gate.
2. STATUS PASS needs SOURCE_COVERAGE full or partial with a non-empty USER_FLOW or SYSTEM_FLOW,
   or SOURCE_COVERAGE empty or unavailable with a non-empty SOURCE_COVERAGE_REASON.
3. Every BEHAVIOUR_SURFACE entry carries a non-empty enumerated_from and a boolean complete.
4. A `code` or `code:{repo}` source with full coverage and an empty BEHAVIOUR_SURFACE needs a
   non-empty GAPS entry that says why.
5. BLOCKING follows STATUS: BLOCKED needs BLOCKING true, PASS needs BLOCKING false.
6. STATUS PASS with partial coverage needs a SOURCE_COVERAGE_REASON or a non-empty GAPS entry.
7. A BEHAVIOUR_SURFACE entry with `complete: false` needs a non-empty GAPS entry.

A list counts as non-empty only when at least one entry has content (`[""]` and `[{}]` do not).

`qa_researcher_violations(parsed)` returns [{"field", "reason"}, ...]; it never raises for a
malformed `parsed` (fail-closed: odd shapes are left to the schema pass or reported).
"""
from __future__ import annotations

from typing import Any, List


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _has_content(item: Any) -> bool:
    """A list entry that says something: not None, not blank text, not an empty mapping or list."""
    if isinstance(item, str):
        return bool(item.strip())
    if isinstance(item, (dict, list)):
        return len(item) > 0
    return item is not None


def _nonempty_list(value: Any) -> bool:
    """A list with at least one entry that has content; `[""]` and `[{}]` do not count."""
    return isinstance(value, list) and any(_has_content(item) for item in value)


def _is_code_source(source: Any) -> bool:
    return isinstance(source, str) and (source == "code" or source.startswith("code:"))


def qa_researcher_violations(parsed: dict) -> List[dict]:
    out: List[dict] = []

    def bad(field: str, reason: str) -> None:
        out.append({"field": field, "reason": reason})

    verdict = parsed.get("verdict") if isinstance(parsed, dict) else None
    rationale = parsed.get("rationale") if isinstance(parsed, dict) else None
    if not isinstance(verdict, dict) or not isinstance(rationale, dict):
        return out  # the schema pass already reports the missing sections

    status = verdict.get("STATUS")
    action = verdict.get("NEXT_ACTION")
    grants = verdict.get("GRANT_NEEDED")
    coverage = rationale.get("SOURCE_COVERAGE")

    # Rule 5: BLOCKING follows STATUS (FAIL may block or not).
    if status == "BLOCKED" and verdict.get("BLOCKING") is not True:
        bad("BLOCKING", "BLOCKED needs BLOCKING true")
    if status == "PASS" and verdict.get("BLOCKING") is True:
        bad("BLOCKING", "PASS needs BLOCKING false")

    # Rule 1: the grant gate pairing.
    if status == "BLOCKED":
        if action != "gate":
            bad("NEXT_ACTION", "BLOCKED needs NEXT_ACTION gate")
        if not _nonempty_list(grants):
            bad("GRANT_NEEDED", "BLOCKED needs a non-empty GRANT_NEEDED naming the grant")
    else:
        if _nonempty_list(grants):
            bad("GRANT_NEEDED", "GRANT_NEEDED is non-empty only with STATUS BLOCKED")
        if action == "gate":
            bad("NEXT_ACTION", "NEXT_ACTION gate is only for STATUS BLOCKED")

    # Rule 2: what a PASS must carry.
    if status == "PASS":
        if coverage in ("full", "partial"):
            if not (_nonempty_list(rationale.get("USER_FLOW")) or _nonempty_list(rationale.get("SYSTEM_FLOW"))):
                bad("SOURCE_COVERAGE", f"PASS with {coverage} coverage needs a non-empty USER_FLOW or SYSTEM_FLOW")
            if coverage == "partial" and not (
                _nonempty_str(rationale.get("SOURCE_COVERAGE_REASON")) or _nonempty_list(rationale.get("GAPS"))
            ):
                bad("SOURCE_COVERAGE_REASON", "PASS with partial coverage needs a SOURCE_COVERAGE_REASON or a GAPS entry")
        elif coverage in ("empty", "unavailable"):
            if not _nonempty_str(rationale.get("SOURCE_COVERAGE_REASON")):
                bad("SOURCE_COVERAGE_REASON", f"PASS with {coverage} coverage needs a SOURCE_COVERAGE_REASON")

    # Rule 3: every surface entry says how it was enumerated and whether it is complete.
    surface = rationale.get("BEHAVIOUR_SURFACE")
    if isinstance(surface, list):
        for index, entry in enumerate(surface, start=1):
            if not isinstance(entry, dict):
                bad("BEHAVIOUR_SURFACE", f"entry {index} is not a mapping")
                break
            if not _nonempty_str(entry.get("enumerated_from")):
                bad("BEHAVIOUR_SURFACE", f"entry {index} has no enumerated_from")
                break
            if not isinstance(entry.get("complete"), bool):
                bad("BEHAVIOUR_SURFACE", f"entry {index} has no boolean complete")
                break
            if entry.get("complete") is False and not _nonempty_list(rationale.get("GAPS")):
                bad("GAPS", f"BEHAVIOUR_SURFACE entry {index} has complete false and needs a GAPS entry")
                break

    # Rule 4: an empty surface on a fully read code source must be explained.
    if (
        _is_code_source(rationale.get("SOURCE"))
        and coverage == "full"
        and isinstance(surface, list)
        and not surface
    ):
        gaps = rationale.get("GAPS")
        if not (isinstance(gaps, list) and any(_nonempty_str(g) for g in gaps)):
            bad("GAPS", "a code source with full coverage and an empty BEHAVIOUR_SURFACE needs a GAPS reason")
    return out
