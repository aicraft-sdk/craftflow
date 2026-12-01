#!/usr/bin/env python3
"""
craftflow_dispatch_table.py

One reader for the `## Explicit Dispatcher` table of `skills/_shared/router-protocol.md`. A cell may hold a composite
such as `kind:remfix` + `origin:a|b`, so a row is split only on `|` outside backtick spans. Used by the route-law static
test and by the QA build replay so neither silently drops a composite row.
"""
from __future__ import annotations

from typing import List


def split_row(line: str) -> List[str]:
    """Cells of one table row, split only on `|` outside backtick spans."""
    cells, buf, in_code = [], [], False
    for ch in line.strip().strip("|"):
        if ch == "`":
            in_code = not in_code
        if ch == "|" and not in_code:
            cells.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    cells.append("".join(buf).strip())
    return cells


def dispatcher_rows(text: str) -> List[List[str]]:
    """Cells of every data row of the Explicit Dispatcher section (header and separator rows skipped)."""
    start = text.index("## Explicit Dispatcher")
    end = text.find("\n## ", start + 1)
    rows = []
    for line in text[start:end if end != -1 else len(text)].splitlines():
        if line.startswith("|") and not line.startswith("|--") and "Task Phase" not in line:
            rows.append(split_row(line))
    return rows


def duplicate_cells(rows: List[List[str]]) -> List[str]:
    """First cells that more than one row defines: a later row must never silently replace an earlier one."""
    firsts = [cells[0] for cells in rows if cells]
    return sorted({cell for cell in firsts if firsts.count(cell) > 1})
