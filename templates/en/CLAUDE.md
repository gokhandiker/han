# {{name}} — project rules

Project kind: {{kind}}
Method: {{method}} ({{lane}} lane)

## Before changing code
- Read the project documents first: {{docs}}.
- Follow them. If the documents and the code conflict, or a request would break them, raise the conflict and ask; do not diverge silently.
- After each change keep the documents in sync: tick finished tasks, update what the code decided, record decisions in `{{decisions}}`.

## Kind-specific rules ({{kind}})
<!-- Add rules that apply only to this project kind: where code may be pushed, what data may be used, naming, licensing. -->

## Tests
Command: <!-- the one command that runs all tests -->
Run it before declaring a task done.
