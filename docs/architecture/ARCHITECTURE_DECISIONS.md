# Architecture Decision Records (proposed)

Status of every ADR: **Proposed**, awaiting owner approval.

## ADR-001 Modular monolith, incremental migration
Keep the Go bridge and one Python process. Add a `happyai/` package next to `agent/`, switch features over behind flags, retire old modules after parity tests pass. Alternatives rejected: rewrite (loses working behavior and tests), microservices (operational cost with no benefit for one user).

## ADR-002 SQLite with WAL and FTS5, no new data store
One database engine already in use by both processes. WAL allows the Go writer and Python readers to coexist. FTS5 gives ranked keyword retrieval without embeddings. Redis, vector databases and message brokers are rejected. Embeddings are deferred until the benchmark shows keyword retrieval failing in measurable ways.

## ADR-003 Python stack: Pydantic v2 now, FastAPI for the API layer
- Pydantic v2 for message, policy, consent and model-output schemas. It is already a transitive dependency of the `mcp` package, so the cost is low.
- FastAPI (Starlette is already pulled in by `mcp[cli]`) replaces the hand-written HTTP handler in Phase 6/7 to get typed requests, dependency-based auth, CSRF and rate-limit middleware. The existing page and routes are kept. If you prefer zero new web dependencies, the alternative is to harden the stdlib server; I recommend FastAPI because validation and security middleware are the main gaps.
- Python stays at 3.11 (current, compatible). Upgrading to 3.12 gives no needed feature.
- pytest for new tests; existing unittest tests keep running unchanged.

## ADR-004 Shadow Mode enforced by capability separation
The strongest guarantee is that the agent cannot send, not that it chooses not to. Bridge `/api/send` gets a secret; only the MCP server holds it. The agent has no send code, a refusing gate, a config that only accepts `shadow`, and tests. This keeps the owner's MCP tools working while making accidental agent sends impossible.

## ADR-005 Ollama is the only provider, loopback enforced
`AIProvider` is an interface with a single implementation. Startup rejects any non-loopback `ollama_url`. The existing cloud client and Groq script are removed (deletion requires your explicit approval).

## ADR-006 Consent is a first-class record
Table `consents` with state, scope, evidence reference (the inbound message ID and text hash), timestamp, version of the consent text, and revoker. Append-only `consent_events`. Default deny. Legacy `convos.active` becomes `legacy_unverified`. Because Shadow Mode cannot send a consent request, opt-in sources are limited to (a) the contact explicitly sending an opt-in message that matches the approved consent keywords, or (b) the owner recording consent in the dashboard with a required evidence note. See open question Q2.

## ADR-007 Policy engine is deterministic and runs twice
Before the model (input policy) and after the model (output policy). Returns a typed `PolicyDecision(allow|deny|handoff, reasons[], rule_ids[])`. The model never sees or changes this. Sensitive topics come from a versioned, configurable rule list (patterns in English and Hinglish) plus owner additions.

*Added 2026-12-23:* a small classifier (`happyai/second_layer.py`) is asked only about messages the rules would allow, and can only turn that into a hand-off. It is deterministic and runs without a model server; if it cannot load, the message is handed off.

## ADR-008 Structured, validated, untrusted model output
Ollama JSON-schema `format`, Pydantic validation, one retry on invalid JSON, then handoff proposal. Confidence is recorded but never authorizes anything and is labeled uncalibrated.

## ADR-009 Knowledge records with approval and scopes
Each record: ID, category, content, source, verification, timestamps, review date, permission scope (`external_ok` vs `private`), version, approval. Only approved `external_ok` records are retrievable for replies. Teach creates a pending record; the owner approves it. No automatic learning from conversations.

## ADR-010 Persistent human takeover
State stored in `conversation_state`, changed only by an owner action or explicit resume. The 60-second cooldown is removed as a takeover mechanism.

## ADR-011 Logging without message bodies
Structured JSON logs, size-rotated, correlation IDs, message IDs and lengths only. A debug flag to include bodies is off by default and documented.

## ADR-012 Store relocation out of OneDrive (pending approval)
Configurable `HAPPYAI_HOME`, default `%LOCALAPPDATA%\HappyAI`. Move by verified copy; keep the old directory until you approve cleanup.

## ADR-013 Feature flags
Flags in config (not the dashboard) for each new subsystem so each phase can be enabled, tested and disabled independently. The `mode=shadow` flag cannot be changed to anything else in this release.
