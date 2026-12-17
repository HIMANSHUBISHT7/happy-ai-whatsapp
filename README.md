# Happy AI: a consent-first WhatsApp assistant

An assistant that reads incoming WhatsApp messages and decides what may safely be answered on the
owner's behalf. It is built on [lharries/whatsapp-mcp](https://github.com/lharries/whatsapp-mcp) (MIT),
which provides the Go bridge and the MCP server that lets Claude search, read and send messages. The
original setup guide is in [docs/UPSTREAM_README.md](docs/UPSTREAM_README.md).

**Current mode: Shadow Mode.** It records consent and policy decisions and sends nothing.

## What I added

| Part | What it does |
|---|---|
| Consent | Opt-in only, with exact phrases. Stopping is easy: STOP words in English, Hinglish and Hindi. Append-only history, versioned consent text. ([policy](docs/CONSENT_POLICY.md)) |
| Policy engine | Deterministic and default-deny, run before any model call and again on every reply. Money, OTPs, health, legal and similar topics are handed to the owner. The model cannot override it. |
| Bridge hardening | Sending and downloading need a shared secret that the assistant code is never given. Files can only be sent from the user's own folders. |
| Data safety | Database migrations, WAL mode, verified backups and restore. |
| Models | Local Ollama by default; optional free cloud model, with phone numbers and emails masked first. |

```mermaid
flowchart LR
  WA[WhatsApp] <--> B[Go bridge]
  B --> DB[(messages.db)]
  DB --> C{Consent}
  C --> P{Policy engine}
  P --> R[(Decisions and audit)]
  R --> D[Local dashboard]
  DB <--> M[MCP server] <--> CL[Claude]
```

## How well the rules work

Evaluated on 298 synthetic messages in English, Hinglish and Devanagari (made by independent
generators, kept only where two blind labellers agreed):

| Measure | Result |
|---|---|
| Restricted messages wrongly allowed | 0 of 150 |
| Consent messages classified wrongly | 0 of 85 |
| Harmless messages handed off without need | 8 of 63 (12.7%) |

**Read these carefully:** the rules were tuned on this same set, so it is a regression test, not a
measure of accuracy on unseen messages. A held-out set is the next step.

## Run the tests

```bash
cd whatsapp-mcp-server
uv run python -X utf8 -m unittest discover -s tests

cd ../whatsapp-bridge
go test ./...        # needs CGO and a C compiler
```

## Not done yet

- Held-out evaluation of the policy rules.
- Multi-message conversations, reply proposals for approval, dashboard redesign.

## Caution

This uses an unofficial WhatsApp Web library. Automating a personal account may break WhatsApp's
terms and can get a number restricted. Message databases stay on your computer and are git-ignored.
