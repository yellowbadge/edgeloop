# Threat Model

## Assets
Ledger and audit integrity, approval authority, risk policy, provider token, restricted data, sealed test data.

## Trust boundaries
Browser ↔ localhost API; API ↔ workers/validator; process ↔ filesystem; app ↔ external providers and Claude; imported files and fetched text → parser.

| Threat | Mitigation | Residual |
|---|---|---|
| Malicious website calls localhost | Bind 127.0.0.1; Host allow-list (DNS rebinding); Origin check; no CORS; SameSite=Strict HttpOnly cookie; CSRF header | Low |
| Other local process or user | One-time launch token exchanged for a session; file mode 0700 | Same-user malware can read everything |
| Forged or stale approval | Hash binding, state check, typed confirmation, idempotency | Reviewer identity is self-declared |
| Agent or LLM escalation | No tools or writes; schema-validated output; bounds check; no import path to registry | Plausible but bad hypotheses; validator handles them |
| Prompt injection via fetched text | Treat as data; structured fields only; no free text to tools | Low |
| Token leak | Keychain; never in DB, logs, argv; redaction; secret scan in CI | Owner's own machine |
| Malicious import file | Size and type limits, schema validation, no pickle, path confinement | Parser bugs |
| Tampered journal | Append-only triggers, hash chain, backups | Owner can rewrite the file and chain |
| Restricted data leaves device | Rights gate on every outbound path; no telemetry; synced-folder refusal | Screenshots by the user |
| Dependency compromise | Lockfiles with hashes, pip/npm audit, minimal dependencies | Zero-days |
| Sealed data peeking | Separate process, access registry, forward data | Owner can open files |

Never: debug endpoints, public bind, arbitrary file serving, arbitrary SQL, order endpoints.

v1 protects against web attackers, bugs and agent overreach. It does not protect against the machine's owner or malware running as that user.
