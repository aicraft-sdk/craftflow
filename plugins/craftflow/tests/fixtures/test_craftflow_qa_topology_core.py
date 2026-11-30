#!/usr/bin/env python3
"""Unit tests for the pure QA topology core (promises adapted from the upstream QA suite).

    python3 tests/fixtures/test_craftflow_qa_topology_core.py
"""
import importlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "scripts"))
core = importlib.import_module("craftflow_qa_topology_core")

FAILS = []


def check(name, got, want):
    if got == want:
        print("PASS " + name)
    else:
        FAILS.append(name)
        print("FAIL %s\n  got:  %r\n  want: %r" % (name, got, want))


# slug safety
for bad in ("", "a/b", "a\\b", "..", "a..b", "../x", "A", "-x", "x" * 200):
    check("validate_slug refuses %r" % bad[:12], core.validate_slug(bad), False)
check("validate_slug accepts host--org--repo", core.validate_slug("github.com--org--repo"), True)
check("derive_slug from first sorted member", core.derive_slug({"github.com/Org/Repo": [], "b.io/x/y": []}), "b.io--x--y")
check("derive_slug numbers on collision", core.derive_slug({"b.io/x/y": []}, {"b.io--x--y"}), "b.io--x--y--2")
check("derive_slug result is a valid slug", core.validate_slug(core.derive_slug({"h.io/a b/c": []})), True)
try:
    core.derive_slug({})
    check("derive_slug empty raises", "no raise", "ValueError")
except ValueError:
    check("derive_slug empty raises", "ValueError", "ValueError")

# remotes
check("normalise ssh scp form", core.normalise_remote("git@GitHub.com:Org/Repo.git"), "github.com/org/repo")
check("normalise https with creds", core.normalise_remote("https://user:pw@github.com/org/repo.git"), "github.com/org/repo")
check("normalise junk is None", core.normalise_remote("not a url"), None)
check("normalise one segment is None", core.normalise_remote("https://github.com/repo"), None)

# secrets never written
check("classify aws key", core.classify_secret("key AKIAABCDEFGHIJKLMNOP"), "aws_key")
check("classify bearer", core.classify_secret("Authorization: Bearer abcdefgh12345678"), "bearer")
check("classify password assignment", core.classify_secret("DB_PASSWORD=hunter2hunter2"), "assignment")
check("classify env reference is not a secret", core.classify_secret("DB_PASSWORD=${DB_PASSWORD}"), None)
check("classify plain prose is None", core.classify_secret("the api listens on port 8080"), None)
refused = []
copied = core._copy([(1, "web :3000"), (2, "TOKEN=abcdef123456789"), (3, "db :5432")], "1", refused)
check("_copy drops the secret line", copied, "web :3000\ndb :5432")
check("_copy reports the refused line", refused, [{"section": "1. Services", "line_no": 2, "shape": "assignment"}])
pem = [(1, "-----BEGIN RSA PRIVATE KEY-----"), (2, "MIIEowIBAAKCAQEA"), (3, "-----END RSA PRIVATE KEY-----"), (4, "after")]
refused = []
check("_copy drops a whole private-key block", core._copy(pem, "1", refused), "after")

# members only added
merged = core.merge_members({"members": ["a/b/c"], "aliases": ["x/y/z"]}, {"d/e/f": ["g/h/i"]})
check("merge_members is a sorted union", merged, {"members": ["a/b/c", "d/e/f"], "aliases": ["g/h/i", "x/y/z"]})
check("merge_members never removes", core.merge_members({"members": ["a/b/c"], "aliases": []}, {})["members"], ["a/b/c"])
check("merge_gotchas keeps order and drops duplicate rows", core.merge_gotchas("| a |\n| b |", "| b |\n| c |"), "| a |\n| b |\n| c |")

# resolve: none, one, superset, tie
recs = [{"slug": "s1", "members": ["h/o/a"], "aliases": ["h/o/a-alias"]}]
check("resolve none", core.resolve({"h/o/zzz": []}, recs), {"match": "none", "records": []})
check("resolve one", core.resolve({"h/o/a": []}, recs), {"match": "one", "records": ["s1"]})
check("resolve one via alias", core.resolve({"h/o/a-alias": []}, recs), {"match": "one", "records": ["s1"]})
check("resolve superset is one record", core.resolve({"h/o/a": [], "h/o/b": []}, recs), {"match": "superset", "records": ["s1"]})
two = recs + [{"slug": "s2", "members": ["h/o/b"], "aliases": []}]
check("resolve tie across two records", core.resolve({"h/o/a": [], "h/o/b": []}, two), {"match": "tie", "records": ["s1", "s2"]})

# front block and render round-trip
front = {"slug": "s1", "members": ["h/o/a"], "aliases": [], "fingerprints": {}, "status": "confirmed"}
tpl = "---\n{front_block_json}\n---\n# Topology {slug}\n\n## 1. Services\n<!-- c -->\n\n## 5. Gotchas\n<!-- g -->\n"
out = core.render_record(tpl, front, {"1": "web :3000", "5": "| g |"})
check("front block round-trips", core.parse_front_block(out), front)
check("record_sections reads bodies back", core.record_sections(out), {"1": "web :3000", "5": "| g |"})
check("parse_front_block unparseable is None", core.parse_front_block("---\nnot json\n---\n"), None)
check("parse_front_block absent is None", core.parse_front_block("no fences"), None)

if FAILS:
    print("FAILED: %d" % len(FAILS))
    sys.exit(1)
print("PASS")
