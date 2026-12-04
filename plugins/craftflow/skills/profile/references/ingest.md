# Profile ingest

Read-only. Each source yields facts with a source pointer. Skip and report any source whose tool is absent or fails; one failure never stops the others.

## Sources

### Jira (Atlassian MCP)

- Epic: fetch the issue by key (summary, description, status, labels).
- Children: search `parent = KEY` (page through results); take summary, status, assignee role, short description.
- Linked issues: follow the epic's and children's links one hop; record link type and key.
- Pointer: the issue key (`OPS-123`). Hash: the issue `updated` value, or a hash of the text read.

### Confluence (Atlassian MCP)

- Page: fetch by id or URL; add its descendants, or run CQL (`space = KEY AND type = page AND text ~ "..."`) when the user names a space.
- Pointer: the page id (and title). Hash: version number or a hash of the text read.

### Local folders

Read, in this order and within reason: READMEs, `docs/`, CI files (`.github/workflows/`, `.gitlab-ci.yml`, `Jenkinsfile`), Terraform (`*.tf`, never `*.tfvars` values or state files), Helm charts and k8s manifests (never Secret data), Dockerfiles and compose files.
- Pointer: the file path. Hash: SHA-256 of the file content read.
- Skip `.env*`, key files, `node_modules`, build output and anything over about 200 KB.

### URLs

Fetch with the web fetch tool, then reduce to the facts that matter for the role.
- Pointer: the URL. Hash: SHA-256 of the text read.

### aicraft wiki (optional)

Only when `wiki_query` and `wiki_browse` tools exist. Query by the role's topics and browse the matching sections; read only.
- Pointer: the wiki page path. Hash: SHA-256 of the text read.
- If the tools are absent, say "aicraft wiki not available, skipped" and continue.

## Redaction

Before any text is drafted, saved or echoed back, replace with `[REDACTED]`: bearer and API tokens, cloud access keys, passwords, private key blocks, and credentials inside connection strings or URLs (`scheme://user:pass@host`). Keep the key name and the fact that a secret exists ("DB password lives in Vault path X") but never the value. If unsure, redact.

## sources.json

```json
{
  "sources": [
    {"kind": "jira", "id": "OPS-123", "read_at": "2026-12-04T10:00:00Z", "hash": "sha256:..."},
    {"kind": "confluence", "id": "123456", "read_at": "...", "hash": "sha256:..."},
    {"kind": "folder", "path": "/abs/path", "read_at": "...", "hash": "sha256:..."},
    {"kind": "url", "id": "https://...", "read_at": "...", "hash": "sha256:..."},
    {"kind": "wiki", "id": "runbooks/deploy", "read_at": "...", "hash": "sha256:..."}
  ]
}
```

A folder hash covers the files read (hash the sorted list of path and file hash pairs). `refresh` re-reads each entry and compares the hash; a differing hash means "changed".

## Distill

Group facts under the template sections, merge duplicates, keep one source pointer per fact (for example `(OPS-123)`, `(page 123456)`, `(infra/main.tf)`). Put long detail in `references/<topic>.md` and link it from the References section of `PROFILE.md`.
