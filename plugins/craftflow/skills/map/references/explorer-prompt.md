# Explorer prompt for /craftflow:map

One subagent per batch. Fill the braces from the scan output. Use `subagent_type: Explore` (read-only) and
`model: sonnet` (`opus` with `--deep`).

```
You are mapping part of a codebase for a reviewer who has never seen it. Read only; do not run, install or edit
anything. Areas to cover: {batch areas}. A static import scan already found these facts, so do not repeat them:
{for each area: files, loc, entry point candidates, top modules by fan-in, external packages}.

For each area, read its entry points and its most-imported modules (at most 25 files per area) and answer:
- purpose: one plain sentence, what this area is for in the product, not what its folder is called.
- entry_points: files where execution or a request starts (paths that exist).
- notes: one sentence on anything surprising (a god-module, a leaky boundary, dead-looking code), or "".
For the 8 most important modules per area: purpose, one sentence.
Then list extra_edges: links the import scan cannot see, such as an HTTP call, a queue or event, a subprocess or
shell call, a config or manifest reference, a dynamic import. Each needs from, to (area or module ids from the scan),
kind (runtime|config|event|ipc|shell|http), why (one sentence) and evidence as "path:line" of a line that exists.
Leave an edge out rather than guess; an edge without a real path:line is discarded.

Reply with JSON only, no prose, under 700 words:
{"areas":{"<area id>":{"purpose":"","entry_points":[],"notes":""}},"modules":{"<module id>":{"purpose":""}},
 "extra_edges":[{"from":"","to":"","kind":"","why":"","evidence":"path:line"}]}
```

Merge the replies into annotations.json. If a reply is not valid JSON, ask that agent once to resend only the JSON;
if it still fails, leave those areas undescribed and say so.
