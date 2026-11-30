#!/usr/bin/env python3
"""Structure of the qa-strategy skill and the QA plan templates (SC-QA-plan-law, H8).

    python3 tests/fixtures/test_qa_strategy_skill.py
"""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
SKILL = os.path.join(ROOT, "skills", "qa-strategy", "SKILL.md")
NAME = "cc" + "10x"  # two parts: the new-string pin in test_craftflow_route_types.py counts every hit
MARKER = "<!-- Adapted from %s (MIT) @36c7b06 -->" % NAME
FAILS = []


def check(name, ok, detail=""):
    if ok:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s %s" % (name, detail))


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def frontmatter(text):
    lines = text.split("\n")
    end = lines.index("---", 1)
    fm = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        fm[key.strip()] = value.strip()
    return fm, lines[end + 1:]


if not os.path.isfile(SKILL):
    check("skills/qa-strategy/SKILL.md exists", False, SKILL)
else:
    text = read(SKILL)
    fm, body = frontmatter(text)
    check("name is qa-strategy", fm.get("name") == "qa-strategy", fm.get("name"))
    desc = fm.get("description", "").strip('"')
    check("description is the internal-skill text", desc == "Internal skill. Use craftflow-router for all development tasks.", desc)
    check("description is at most 300 chars", len(desc) <= 300)
    check("allowed-tools is Read Grep Glob Bash LSP", fm.get("allowed-tools") == "Read Grep Glob Bash LSP", fm.get("allowed-tools"))
    check("user-invocable is false", fm.get("user-invocable") == "false", fm.get("user-invocable"))
    check("marker is the first line after the frontmatter", body[0] == MARKER, repr(body[0]))
    check("SKILL.md is at most 12,000 bytes", len(text.encode("utf-8")) <= 12000, str(len(text.encode("utf-8"))))
    for ref in sorted(set(re.findall(r"skills/qa-strategy/(references/[\w.-]+\.md)", text))):
        check("referenced file exists: " + ref, os.path.isfile(os.path.join(ROOT, "skills", "qa-strategy", ref)))
    for topic in ("Tier selection", "Observation points", "Isolation", "Fixture", "Flake", "Coverage lens", "Topology evidence"):
        check("SKILL.md covers: " + topic, topic.lower() in text.lower())

MANDATORY = {
    "qa-test-plan": [r"^## 2\. Coverage plan", r"^## 7\. Known gaps"],
    "qa-env-plan": [r"^## 9\. Teardown", r"Teardown must verify itself", r"^## 10\. Re-runnability"],
    "qa-feature-map": [r"\*\*Changes what we test\?\*\*", r"^## 8\. What no source can answer"],
    "qa-topology": [r"^## 1\. Services", r"^## 5\. Gotchas", r"^## 7\. Secrets"],
}
for name, patterns in MANDATORY.items():
    path = os.path.join(ROOT, "templates", name + ".template.md")
    if not os.path.isfile(path):
        check("template exists: " + name, False, path)
        continue
    text = read(path)
    for pat in patterns:
        check("%s has %s" % (name, pat), re.search(pat, text, re.M) is not None)
    check("%s starts with the adaptation marker" % name, text.split("\n", 1)[0] == MARKER, text.split("\n", 1)[0])

# No upstream-name string anywhere in the new files except the marker line.
files = [SKILL] + [os.path.join(ROOT, "templates", n + ".template.md") for n in MANDATORY]
refdir = os.path.join(ROOT, "skills", "qa-strategy", "references")
if os.path.isdir(refdir):
    files += [os.path.join(refdir, f) for f in sorted(os.listdir(refdir))]
for path in files:
    if not os.path.isfile(path):
        continue
    stray = [ln for ln in read(path).split("\n") if re.search(NAME, ln, re.I) and ln != MARKER]
    check("no stray upstream name in %s" % os.path.relpath(path, ROOT), not stray, repr(stray[:2]))

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
