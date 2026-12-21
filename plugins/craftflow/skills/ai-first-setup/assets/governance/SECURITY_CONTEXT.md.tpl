# Security Context — {{PROJECT_NAME}}

Trust boundaries for reviewers. A reviewer reads this file only when a diff touches auth, input parsing, secrets, network, files or dependencies. A change that crosses a boundary listed here is a CRITICAL finding.

Keep it short and true. Delete rows that do not apply and remove the comments when filled in. Generic rules live in [SECURITY.md](./SECURITY.md).

## Trust zones

<!-- Where does untrusted data enter, and what does each zone trust? -->

| Zone | Trusted? | Notes |
|---|---|---|
| {{ZONE_NAME}} (e.g. public HTTP clients) | untrusted | {{ZONE_NOTES}} |
| {{ZONE_NAME}} (e.g. internal services) | trusted after authn | {{ZONE_NOTES}} |

## Boundaries that must hold

<!-- One line each: "X must never reach Y without Z". Reviewers cite these lines. -->

- {{BOUNDARY}} (e.g. user input never reaches a shell, SQL string or file path without validation at `src/http/`)
- {{BOUNDARY}} (e.g. every route outside `/public` passes the auth middleware)

## Secrets and sensitive data

- Where secrets live: {{SECRET_STORE}}
- Data that must never be logged or returned to callers: {{SENSITIVE_FIELDS}}

## Out of scope

<!-- Threats accepted on purpose, so reviewers do not flag them. -->

- {{ACCEPTED_RISK}}
