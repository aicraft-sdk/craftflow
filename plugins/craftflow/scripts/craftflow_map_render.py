#!/usr/bin/env python3
"""HTML renderer for /craftflow:map: graph.json plus cleaned annotations -> one self-contained page.

The page has no external script, font, stylesheet or image. The data is embedded as JSON in an inert <script> block;
`<` is escaped so no value can close it early. Text from the repository or from subagents is only ever set with
textContent in the page, never as markup.
"""
import json
import os

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "templates", "architecture-map.html")


def embed(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render_html(graph, annotations):
    with open(TEMPLATE, encoding="utf-8") as f:
        page = f.read()
    marker = "/*__DATA__*/"
    if page.count(marker) != 1:
        raise ValueError("template must hold the data marker exactly once")
    title = (str(graph.get("root", "repository"))[:80]).replace("<", "").replace("&", "")
    page = page.replace(marker, embed({"graph": graph, "annotations": annotations}))
    return page.replace("<title>Architecture map</title>", f"<title>{title} architecture map</title>", 1)
