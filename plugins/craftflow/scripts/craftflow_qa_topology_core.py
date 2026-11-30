#!/usr/bin/env python3
"""Pure functions of the QA topology record (no I/O, no subprocess).

Adapted from cc10x (MIT) @36c7b06. The CLI shell is craftflow_qa_topology.py.
Everything here is a function of its arguments, so the unit suite pins each
promise directly: slug safety, secret lines never copied, members only ever
added, a superset run resolving to one record.
"""

from __future__ import annotations

import json
import re

SENSITIVE_NAME = r"(?:password|passwd|pwd|secret|token|credential|api[_-]?key|access[_-]?key|private[_-]?key|_key|_pats?(?![a-z]))"
SECRET_SHAPES = (
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("db_uri_with_password", re.compile(r"(?<![a-z0-9+])[a-z][a-z0-9+]*://[^/\s:@]+:[^@\s/]+@")),
    ("long_token", re.compile(r"\b[A-Za-z0-9_\-]{40,}\b")),
    ("assignment", re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*(?![\"']?\$\{?[A-Za-z_])\S{6,}")),
    ("uri_with_password", re.compile(r"(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^/\s:@]*:[^@\s/]+@")),
    ("aws_key", re.compile(r"\bASIA[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY")),
    ("basic_auth", re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/=]{8,}")),
    ("known_token_prefix", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{20,}|\bxox[abpr]-[\w-]{10,}|\bdckr_pat_[\w-]{20,}|\bnpm_[A-Za-z0-9]{30,}")),
    ("credential_flag", re.compile(r"(?:^|\s)(?:(?:-u|--user)\s*(?!\d+:\d+(?:\s|$))[^\s:]+:\S+|-p(?![\d.:-]+(?:/\w+)?(?:\s|$))(?![a-z]+=)(?!\$)[^\s-]\S{3,}|--password[=\s]+\S+)")),
    # Both name shapes start only at a token boundary and look ahead within that one token,
    # so a long line costs linear time; `(?![a-z])` keeps `_pat` from matching `_PATH` or `_PATTERN`.
    (
        "sensitive_assignment",
        re.compile(
            r"(?i)(?<![\w.-])(?=[\w.-]*?" + SENSITIVE_NAME + r")[\w.-]+"
            r"\s*[:=]\s*(?![\"']?\$\{?[A-Za-z_])\S{6,}"
        ),
    ),
    (
        "sensitive_table_cell",
        re.compile(
            r"(?i)\|\s*`?(?=[\w.-]*?" + SENSITIVE_NAME + r")[\w.-]+`?\s*\|"
            r"\s*(?![\"'`]?\$\{?[A-Za-z_])[^|\s][^|]{5,}\|"
        ),
    ),
)
PEM_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY")
PEM_END = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY")

SLUG_SHAPE = re.compile(r"[a-z0-9][a-z0-9._-]{0,120}")
GROUND_TRUTH_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,120}")
SECRET_NAME = re.compile(r"(?<![^|`\s])[A-Z][A-Z0-9_]{2,}(?![^|`\s])")
SECTION_HEADING = re.compile(r"## (\d+)\. ")
TABLE_SEPARATOR = re.compile(r"\|[\s:|-]+\|?")
# Marks a scan_repos warning for a --repos entry that produced no member.
NO_MEMBER_MARK = ": no member — "
VALID_STATUSES = frozenset({"confirmed", "executed", "unverified"})

SECTION_TITLES = {
    "1": "1. Services",
    "2": "2. Wiring",
    "3": "3. Startup order",
    "4": "4. Data stores",
    "5": "5. Gotchas",
    "6": "6. Deployed ground truth",
    "7": "7. Secrets — locations only",
}

# env-plan heading -> record section: (record section, start, stop-or-None).
# A slice also ends at the next `## ` heading.
ENV_PLAN_SLICES = (
    ("1", re.compile(r"## 1\. "), re.compile(r"### Wiring\b")),
    ("2", re.compile(r"### Wiring\b"), None),
    ("3", re.compile(r"## 4\. "), None),
    ("4", re.compile(r"## 5\. "), None),
)
ENV_PLAN_SECRETS = re.compile(r"## 7\. ")
SETUP_FACTS = re.compile(r"## 2\. Measured facts")
SETUP_CORRECTIONS = re.compile(r"## 4\. Corrections to ")

_SCHEME_URL = re.compile(r"(?:ssh|git|git\+ssh|https?)://(?:[^@/]*@)?([^/]+)/(.+)")
_SCP_URL = re.compile(r"(?:[^@/:]+@)?([^/:]+):(?!//)(.+)")
_BARE_URL = re.compile(r"([^/:]+)/(.+)")
_HOST = re.compile(r"(?:[a-z0-9-]+(?:\.[a-z0-9-]+)+|localhost)(?::\d+)?")
_PATH_SEGMENT = re.compile(r"[a-z0-9._~-]+")



# ------------------------------------------------------------ pure functions


def validate_slug(slug: str) -> bool:
    """True iff the slug is safe as one path component under the home."""
    return bool(SLUG_SHAPE.fullmatch(slug)) and ".." not in slug


def derive_slug(run_members: dict[str, list[str]], existing_slugs: set[str] = frozenset()) -> str:
    """Mint a slug from the lexicographically first member, numbered on collision.

    `host/org/repo` -> `host--org--repo`, lower-cased, any character outside
    `[a-z0-9._-]` replaced by `-`. The same members give the same slug on
    every machine; the result always satisfies `validate_slug`.
    """
    if not run_members:
        raise ValueError("an empty member set has no slug")
    first = sorted(run_members)[0]
    base = re.sub(r"[^a-z0-9._-]", "-", first.replace("/", "--").lower())
    base = re.sub(r"\.{2,}", ".", base).lstrip("._-")[:110]
    if not base:
        raise ValueError(f"member {first!r} yields no slug characters")
    if base not in existing_slugs:
        return base
    n = 2
    while f"{base}--{n}" in existing_slugs:
        n += 1
    return f"{base}--{n}"


def normalise_remote(url: str) -> str | None:
    """A git remote URL as lower-case `host/org/repo`, or None when it does not parse."""
    text = url.strip().lower()
    if not text or any(ch.isspace() for ch in text):
        return None
    for pattern in (_SCHEME_URL, _SCP_URL, _BARE_URL):
        match = pattern.fullmatch(text)
        if match:
            break
    else:
        return None
    host, path = match.group(1), match.group(2).strip("/")
    if not _HOST.fullmatch(host):
        return None
    if path.endswith(".git"):
        path = path[: -len(".git")]
    segments = [seg for seg in path.split("/") if seg]
    if len(segments) < 2 or not all(
        _PATH_SEGMENT.fullmatch(seg) and seg.strip(".") for seg in segments
    ):
        return None
    return host + "/" + "/".join(segments)


def resolve(run_members: dict[str, list[str]], records: list[dict]) -> dict:
    """Match a run's members against the existing records.

    For each record R, `R_set = members | aliases`; `run_set` is the run's
    members plus all their aliases. Records whose set intersects the run's
    are the candidates: none -> `none`; two or more -> `tie`; exactly one ->
    `one` when every run member is in `R_set`, `superset` when the run's
    members strictly contain R's members, otherwise `tie`.
    """
    run_keys = set(run_members)
    run_set = run_keys | {alias for aliases in run_members.values() for alias in aliases}
    hits: list[tuple[str, set[str], set[str]]] = []
    for record in records:
        members = set(record.get("members", []))
        record_set = members | set(record.get("aliases", []))
        if run_set & record_set:
            hits.append((record["slug"], members, record_set))
    if not hits:
        match = "none"
    elif len(hits) >= 2:
        match = "tie"
    elif run_keys <= hits[0][2]:
        match = "one"
    elif run_keys > hits[0][1]:
        match = "superset"
    else:
        match = "tie"
    return {"match": match, "records": [slug for slug, _, _ in hits]}


def classify_secret(line: str) -> str | None:
    """The name of the first secret shape the line matches, or None."""
    for shape, pattern in SECRET_SHAPES:
        if pattern.search(line):
            return shape
    return None


def parse_front_block(text: str) -> dict | None:
    """The JSON object between the first two `---` lines; None when absent or unparseable."""
    lines = text.split("\n")
    marks = [i for i, line in enumerate(lines) if line.strip() == "---"][:2]
    if len(marks) < 2:
        return None
    try:
        data = json.loads("\n".join(lines[marks[0] + 1 : marks[1]]))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def render_record(template: str, front: dict, sections: dict[str, str]) -> str:
    """Fill the template: the front block, the slug, and each section's body.

    `sections` is keyed by section number ("1".."7"); a body lands directly
    under its `## N.` heading and that heading's description comment.
    """
    filled = template.replace("{slug}", str(front.get("slug", ""))).replace(
        "{front_block_json}", json.dumps(front, sort_keys=True, indent=2)
    )
    lines = filled.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        out.append(lines[i])
        heading = SECTION_HEADING.match(lines[i])
        if heading:
            if i + 1 < len(lines) and lines[i + 1].lstrip().startswith("<!--"):
                i += 1
                out.append(lines[i])
            body = sections.get(heading.group(1), "").strip("\n")
            if body:
                out.append(body)
        i += 1
    return "\n".join(out)


def merge_members(existing: dict, new_members: dict[str, list[str]]) -> dict:
    """Union of members and of aliases; nothing is ever removed; sorted."""
    members = set(existing.get("members", [])) | set(new_members)
    aliases = set(existing.get("aliases", [])) | {
        alias for group in new_members.values() for alias in group
    }
    return {"members": sorted(members), "aliases": sorted(aliases)}


def merge_gotchas(existing: str, incoming: str) -> str:
    """Union of gotcha rows: existing rows first, order kept, duplicates by exact row text dropped; nothing is ever removed."""
    rows = [ln for ln in existing.split("\n") if ln.strip()]
    seen = set(rows)
    for ln in incoming.split("\n"):
        if ln.strip() and ln not in seen:
            rows.append(ln)
            seen.add(ln)
    return "\n".join(rows)


def _slice(lines: list[str], start: re.Pattern[str], stop: re.Pattern[str] | None) -> list[tuple[int, str]]:
    """(1-based line number, line) after the first `start` line, up to `stop` or the next `## `."""
    for i, line in enumerate(lines):
        if start.match(line):
            body: list[tuple[int, str]] = []
            for j in range(i + 1, len(lines)):
                if lines[j].startswith("## ") or (stop is not None and stop.match(lines[j])):
                    break
                body.append((j + 1, lines[j]))
            return body
    return []


def _secret_lines(numbered: list[tuple[int, str]]) -> dict[int, str]:
    """Line number -> shape for every line to refuse: each secret-shaped line, and every line of a private-key block."""
    hits: dict[int, str] = {}
    in_key = False
    for line_no, line in numbered:
        shape = classify_secret(line)
        if PEM_BEGIN.search(line):
            # Whichever shape caught the BEGIN line, the key body follows it.
            in_key = True
        if in_key:
            hits[line_no] = "private_key"
            in_key = not PEM_END.search(line)
        elif shape:
            hits[line_no] = shape
    return hits


def _copy(numbered: list[tuple[int, str]], section: str, refused: list[dict]) -> str:
    """The lines with every secret-shaped one dropped and recorded in `refused`."""
    kept: list[str] = []
    hits = _secret_lines(numbered)
    for line_no, line in numbered:
        if line.strip() == "---":
            continue
        shape = hits.get(line_no)
        if shape:
            refused.append({"section": SECTION_TITLES[section], "line_no": line_no, "shape": shape})
            continue
        kept.append(line)
    return "\n".join(kept).strip("\n")


def _cells(row: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", row.strip().strip("|"))]


def gotchas_from_setup(lines: list[str]) -> list[tuple[int, str]]:
    """Derived measured facts plus every correction row of a setup record."""
    rows = [(n, ln) for n, ln in _slice(lines, SETUP_FACTS, None) if ln.lstrip().startswith("|")]
    picked = [(n, ln) for n, ln in rows if "derived" in _cells(ln)]
    table = [(n, ln) for n, ln in _slice(lines, SETUP_CORRECTIONS, None) if ln.lstrip().startswith("|")]
    picked += [(n, ln) for n, ln in table[1:] if not TABLE_SEPARATOR.fullmatch(ln.strip())]
    return picked


def secret_names(lines: list[str], refused: list[dict]) -> str:
    """The NAMES in the env plan's secrets section, one per line, never values: a line that is itself a secret shape is refused whole and yields no name."""
    names: list[str] = []
    numbered = _slice(lines, ENV_PLAN_SECRETS, None)
    hits = _secret_lines(numbered)
    for line_no, line in numbered:
        shape = hits.get(line_no)
        is_row = line.lstrip().startswith("|")
        if shape == "sensitive_table_cell":
            # A sensitive name beside its source is this section's normal row; its value cells are never copied.
            shape = None
        if shape:
            refused.append({"section": SECTION_TITLES["7"], "line_no": line_no, "shape": shape})
            continue
        # Only a table row's first (Variable) column is a name. Prose cannot tell a name from an
        # all-caps value, so it yields none.
        found = SECRET_NAME.findall(_cells(line)[0]) if is_row else []
        for name in found:
            if name not in names:
                names.append(name)
    return "\n".join(f"- `{name}`" for name in names)


def record_sections(text: str) -> dict[str, str]:
    """Section number -> body of an existing record (comment line excluded)."""
    lines = text.split("\n")
    marks = [i for i, line in enumerate(lines) if line.strip() == "---"]
    out: dict[str, list[str]] = {}
    current: str | None = None
    i = marks[1] + 1 if len(marks) >= 2 else 0
    while i < len(lines):
        line = lines[i]
        heading = SECTION_HEADING.match(line)
        if heading:
            current = heading.group(1)
            out[current] = []
            if i + 1 < len(lines) and lines[i + 1].lstrip().startswith("<!--"):
                i += 1
        elif line.startswith("## ") or line.strip() == "---":
            current = None
        elif current is not None:
            out[current].append(line)
        i += 1
    return {key: "\n".join(body).strip("\n") for key, body in out.items()}


def _rewrite_front(text: str, front: dict) -> str:
    lines = text.split("\n")
    marks = [i for i, line in enumerate(lines) if line.strip() == "---"][:2]
    head = lines[: marks[0] + 1]
    return "\n".join(head + [json.dumps(front, sort_keys=True, indent=2)] + lines[marks[1] :])
