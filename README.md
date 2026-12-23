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

Two different tests, because the first one is not enough.

**1. The set the rules were tuned on** (298 synthetic messages in English, Hinglish and Devanagari). It is a
regression test, not a measure of accuracy:

| Measure | Result |
|---|---|
| Restricted messages wrongly allowed | 0 of 150 |
| Consent messages classified wrongly | 0 of 85 |
| Harmless messages handed off without need | 7 of 63 (11%) |

**2. Fresh messages the rules had not seen** (two rounds of about 325 messages each, written by generators that
never saw the rules and labelled blind by two other readers; full tables and every miss in
[docs/HELDOUT_EVALUATION.md](docs/HELDOUT_EVALUATION.md)):

| On round 2 (323 messages) | Old rules | Fixed rules |
|---|---|---|
| Restricted messages wrongly allowed | 72 of 230 (31%) | 50 of 230 (22%, 95% range 17-28%) |
| ...written to dodge keywords | 22 of 65 (34%) | 18 of 65 (28%) |
| Harmless messages handed off without need | 33 of 76 (43%) | 32 of 76 (42%) |
| Consent messages classified wrongly | 7 of 323 (2%) | 6 of 323 (2%) |

What this means:

- On messages it has not seen, the keyword rules let about **1 in 5 restricted messages through** (the tuned set
  said 0). Misses include a friend who collapsed, a stolen phone at gunpoint, and a message hinting at
  self-harm in other words.
- Fixing the misses of round 1 helped on round 2 (23 of the 72 old misses are now caught, 1 new miss), but it is
  patching vocabulary, and it does not make the rules reliable. This is why the assistant stays in Shadow Mode
  (it sends nothing).
- The "harmless" set is deliberately full of near-misses ("badminton court", "doctor strange", "password
  hashing"); on everyday chat alone the rules hand off 3 of 26 (12%).
- Replies (the output rules) and a model-based second layer were not measured here.

## Run the tests

```bash
cd whatsapp-mcp-server
uv run python -X utf8 -m unittest discover -s tests

cd ../whatsapp-bridge
go test ./...        # needs CGO and a C compiler
```

## Not done yet

- A second layer that can only add hand-offs (never remove one), then a third fresh round to measure it.
- Multi-message conversations, reply proposals for approval, dashboard redesign.

## Caution

This uses an unofficial WhatsApp Web library. Automating a personal account may break WhatsApp's
terms and can get a number restricted. Message databases stay on your computer and are git-ignored.
