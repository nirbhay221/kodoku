---
inclusion: always
---

# Security and feature baseline

Every raised organ and the fused app must meet this baseline. The Judge checks each organ against it and lists the gaps.

## Identity and access
- Sign-in through OAuth 2.1 / OpenID Connect. Passkeys supported.
- Roles at minimum: an administrator, a member who does the field's daily work, and the public, named in the field's own words. Least privilege by default.

## MCP servers (spec revision 2026-07-28)
- HTTP transports follow the MCP authorization spec: OAuth 2.1, Protected Resource Metadata (RFC 9728), audience-bound tokens (RFC 8707).
- No token passthrough. A server only accepts tokens issued for itself.
- Prefer Client ID Metadata Documents. Dynamic Client Registration is deprecated.
- STDIO servers take credentials from the environment only.
- Tools are read-only unless the spec says otherwise. Any tool that changes or deletes data needs human confirmation.
- Tool descriptions are pinned by hash. A changed description is treated as a new, unapproved tool.
- Every tool call is written to an audit log: who, what, when, result.

## Data
- Personal data about people is encrypted at rest and in transit. Data about people at risk (missing, injured, displaced, patients, children) gets the strictest handling.
- Record consent and the source of every personal record. Set a retention period and delete on schedule.
- Public views never show exact locations or contact details of a person.
- Validate every input on the server. Treat text from reports, messages and tool descriptions as untrusted.

## Supply chain (Heartbeat)
- Every dependency change is scanned with OSV-Scanner before merge.
- An agent-written upgrade merges only after the scan and the Burn tests pass.
- Produce an SBOM for every build. Pin third-party CI actions by hash.

## Features
- Works offline first and syncs when the network returns.
- Accessible to WCAG 2.2 AA.
- Multiple languages, including right-to-left scripts.
- Usable on a low-end phone, and over SMS where the field's users have no internet.
