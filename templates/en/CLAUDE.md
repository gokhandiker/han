# {{name}} — project rules

Project kind: {{kind}}

## Before changing code
- Read `han/brief.md`, `han/spec.md`, `han/plan.md` and `han/tasks.md` first (fast lane projects have no spec or plan).
- Follow the spec. If the spec, the plan and the code conflict, or a request would break the spec, raise the conflict and ask; do not diverge silently.
- After each change keep the documents in sync: tick finished tasks, update spec and plan where the code decided something, append `han/decisions.md`.

## Kind-specific rules ({{kind}})
<!-- Add rules that apply only to this project kind: where code may be pushed, what data may be used, naming, licensing. -->

## Tests
Command: <!-- the one command that runs all tests -->
Run it before declaring a task done.
