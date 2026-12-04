# PROFILE.md template

Fill every section; drop a section only when the user has nothing for it. Keep the whole body under `max_tokens`.

```markdown
---
name: <profile-name>
description: <one line: the role and team>
max_tokens: 1500
---

## Role
<Who the user is in this role, the team, the scope, how long they have held it. (source)>

## Responsibilities
- <What they own or are on call for. (source)>

## Systems map
- <System or service>: <what it does, where it runs, who depends on it. (source)>

## Glossary
- <Term>: <meaning in this org. (source)>

## Key constraints and decisions
- <Constraint or decision, with the reason. (source)>

## How to help me
- <How the agent should work with this user in this role.>

## References
- references/<topic>.md: <what it holds>
```

## How to help me when the role is new

If the user marks the role as new to them, include these lines in "How to help me":

- Explain the why behind every change, not only the what.
- Name the blast radius (environments, services, data, people affected) before running anything.
- Prefer read-only commands first (get, describe, plan, diff, dry-run) and ask before anything that mutates state.

## Rules

- Every fact keeps a source pointer: issue key, page id, file path, URL or wiki page path.
- No secrets: tokens, keys, passwords and connection strings are redacted.
- Detail beyond the token budget goes in `references/*.md`, listed under References.
