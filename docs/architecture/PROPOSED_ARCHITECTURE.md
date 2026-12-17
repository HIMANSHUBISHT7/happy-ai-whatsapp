# Proposed Architecture: Happy AI 2.0 (proposal for approval)

Modular monolith. Same Go bridge, same Python agent process, same Ollama. New code is organized as a package with clear boundaries, introduced behind feature flags. **No component in this release can send a WhatsApp message.**

```
WhatsApp -> Go bridge (127.0.0.1:8080)
              |  /api/send requires secret (agent never holds it)
              v
         messages.db (WAL) ---- MCP server (holds secret; manual tools unchanged)
              |
              v                       Happy AI agent (Python, no send capability)
   [1 Ingestion] -> [2 Normalization] -> [3 Conversation] -> [4 Consent] -> [5 Policy]
                                                                              |
                                  deny / handoff <----------------------------+
                                                                              v
                       [6 Knowledge retrieval] -> [7 AI provider (Ollama only)] -> [8 Response validator]
                                                                              |
                                                                              v
                                   [9 Shadow evaluation: proposals, decisions, metrics]
                                                                              |
                                  [Audit service] <- every step      [Dashboard API + UI]
```

## Boundaries (Python package `happyai/`, built incrementally next to `agent/`)

| # | Module | Responsibility | Key rule |
|---|---|---|---|
| 1 | `ingestion` | read new `agent_inbox` rows; validate; dedupe by `(chat_jid, message_id)` plus event hash; persist state `received`; ignore groups, channels, broadcast, status with a recorded reason | persist before process |
| 2 | `normalize` | typed `Message` (Pydantic): text, language guess, media flag, timestamps | malformed events quarantined, never crash the loop |
| 3 | `conversation` | batching (debounce plus max window), per-conversation ordering, topic continuity, minimal context window | takeover cancels pending batch |
| 4 | `consent` | per-contact consent record, evidence, timestamp, version, revocation, STOP/NO | default deny |
| 5 | `policy` | deterministic decisions: consent, exclusions, takeover, pause, mode, sensitive topics, rate limits, validity | model can never override; every decision typed and audited |
| 6 | `knowledge` | records with provenance, approval, scope, expiry; FTS5 retrieval; private vs external scopes | only `approved` and `external` records reach the model |
| 7 | `ai` | `AIProvider` interface, one `OllamaProvider`; health check, timeouts, JSON-schema output, prompt versions | loopback-only URL enforced |
| 8 | `validator` | Pydantic validation, no-claim-to-be-owner check, sensitive output scan, grounding check against retrieved records | invalid means handoff proposal, not a reply |
| 9 | `shadow` | stores proposals, decisions, latency, model and prompt version; owner review workflow | proposals are data, never messages |
| - | `audit` | append-only events with actor and correlation ID | every state change |
| - | `repo` | repositories over SQLite, migrations | transactions, WAL |
| - | `api` | dashboard API | auth, CSRF, Origin, rate limits |

The existing `agent/` modules keep working until each is replaced; the old `worker` is switched off by a flag, then retired.

## Conversation states (persistent)

`CONSENT_REQUIRED` (default) -> `AI_ACTIVE` (valid consent, no takeover) ; any owner message or owner action -> `HUMAN_TAKEOVER` (stays until explicit resume) ; policy or model asks for owner -> `HANDOFF_PENDING` ; owner pauses -> `PAUSED` ; proposal needs owner look -> `REVIEW_REQUIRED`. Revocation (STOP/NO) forces `CONSENT_REQUIRED` immediately and blocks proposals. In Shadow Mode `AI_ACTIVE` only means "proposals may be generated".

## Shadow-mode no-send guarantee (defense in depth)

1. **Capability separation:** bridge `/api/send` needs a secret; the agent process is never given it.
2. **Code:** the agent package has no send function; a static test greps the package and imports.
3. **Gate:** a single `OutboundGate` exists only to refuse and audit attempts.
4. **Config:** `mode` accepts only `shadow` in this release; any other value stops startup.
5. **UI:** no send control exists in the dashboard build.
6. **Startup self-test:** agent attempts a send to a loopback stub and must get refusal.
7. **Test:** a network-level test fails if the agent process ever calls the send route.

## Data model additions (SQLite, WAL, FTS5)

`schema_migrations`, `consents`, `consent_events`, `conversation_state`, `state_events`, `knowledge_records`, `knowledge_versions`, `knowledge_fts` (FTS5), `policy_decisions`, `proposals`, `proposal_reviews`, `model_runs`, `audit` (extended), `retention_policy`, `ingest` columns on `agent_inbox`. Indexes follow actual queries: inbox by status and sequence, proposals by conversation and time, decisions by proposal.

## Model output contract (untrusted)

Pydantic model with fields such as `intent`, `risk`, `action` (`propose_reply`, `request_handoff`, `no_reply`), `reply`, `knowledge_refs`, `requires_human`, `reason`, `confidence`. Ollama `format` JSON schema constrains output. `confidence` is stored but labeled "uncalibrated" until the benchmark validates it. `action` is a recommendation; the policy engine and validator decide what is stored.

## Dashboard (evolution of the existing page, not a second app)

Sections: Overview, Inbox, Knowledge, Teach and Review, Consent and Contacts, Automation (shows "Shadow Mode, sending unavailable"), Settings and Security, System Diagnostics. Light and dark tokens already exist and are kept. Proposals are visibly labeled "Proposal, not sent". No send button anywhere. Accessible confirm dialogs and toasts already replace browser alerts.

## Operations

`happyai-start/stop/status/health/backup/restore.ps1`; old `happybot-*` scripts kept as wrappers (the old `happybot-on.ps1` is changed to a refusal that explains Shadow Mode). No auto-start of anything that can send after reboot.

## Observability

Rotating JSON logs with correlation IDs and no message bodies, `/api/health` aggregate (bridge, Ollama, agent), queue depth, oldest pending age, failures, model latency histograms, proposal statistics, diagnostic bundle script that excludes secrets and message text.

## Testing strategy

pytest for new code (existing `unittest` suites keep running); Go tests for ingestion; Playwright for UI; Ruff and mypy; `pip-audit`, `govulncheck`, Gitleaks; failure-injection tests; 200+ English and Hinglish scenarios with metrics defined in the directive. No claim of 100% accuracy without full benchmark evidence.

## Phase map and files

| Phase | New or changed files (indicative) |
|---|---|
| 1 Reliability, persistence, migrations | `happyai/repo/*`, `happyai/migrations/*`, `whatsapp-bridge/main.go` (WAL, busy timeout, ingest columns, send secret), `whatsapp-mcp-server/whatsapp.py` (send header only), `scripts/happyai-backup.ps1`, `-restore.ps1` |
| 2 Consent and policy | `happyai/consent/*`, `happyai/policy/*`, tests |
| 3 Conversation and takeover | `happyai/conversation/*`, `happyai/ingestion/*` |
| 4 Ollama and knowledge | `happyai/ai/*`, `happyai/knowledge/*`, `happyai/validator/*`, remove `llm.py` cloud code |
| 5 Shadow evaluation | `happyai/shadow/*`, benchmark corpus `tests/eval/*` |
| 6 Dashboard | `agent/ui.html` evolved, API routes |
| 7 Security hardening | auth, CSP, rate limits, logging, store relocation |
| 8 Testing and shadow deployment | Playwright suite, benchmark report, release report |

Each phase waits for your approval.
