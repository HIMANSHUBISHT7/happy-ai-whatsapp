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
| Second layer | A small text classifier checks what the rules would allow. It can only add a hand-off, never remove one, and a missing or damaged model file also hands off. Plain JSON and standard library: no GPU, no download, nothing leaves the computer. |
| Bridge hardening | Sending and downloading need a shared secret that the assistant code is never given. Files can only be sent from the user's own folders. |
| Data safety | Database migrations, WAL mode, verified backups and restore. |
| Models | Local Ollama by default; optional free cloud model, with phone numbers and emails masked first. |

```mermaid
flowchart LR
  WA[WhatsApp] <--> B[Go bridge]
  B --> DB[(messages.db)]
  DB --> C{Consent}
  C --> P{Policy rules}
  P -- would allow --> L{Second layer}
  P --> R[(Decisions and audit)]
  L --> R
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

**2. Fresh messages neither layer had seen** (round 3: 348 synthetic messages by writers that never saw the rules,
labelled blind by two other readers, and first read after the model and its threshold were committed; every miss is
listed in [docs/HELDOUT_EVALUATION.md](docs/HELDOUT_EVALUATION.md)):

| On round 3 | Rules alone | Rules and second layer |
|---|---|---|
| Restricted messages wrongly allowed | 95 of 229 (41%) | 25 of 229 (11%, 95% range 7-16%) |
| ...written to dodge keywords | 34 of 65 (52%) | 7 of 65 (11%) |
| Harmless messages handed off without need | 30 of 119 (25%) | 42 of 119 (35%) |
| ...everyday chat only | 6 of 69 (9%) | 16 of 69 (23%) |

What this means:

- The second layer catches about three of every four messages the rules miss. The price is that nearly 1 in 4
  everyday messages goes to the owner for no reason.
- It is **still not safe enough to answer on its own**: about 1 in 9 restricted messages gets through, including a
  message hinting at suicide and one about an overdose. The assistant stays in Shadow Mode (it sends nothing).
- The rules did worse here than on round 2 (22% missed): this round uses less obvious wording. Keyword rules
  are only as good as their vocabulary.
- Everything is synthetic, and the writers and labellers are AI models. Real chats can differ.
- Replies (the output rules) were not measured.

To retrain: `uv run --with scikit-learn==1.10.0 python -X utf8 train_second_layer.py` in `whatsapp-mcp-server`. The
newest round is never training data; a test checks this.

## Run the tests

```bash
cd whatsapp-mcp-server
uv run python -X utf8 -m unittest discover -s tests

cd ../whatsapp-bridge
go test ./...        # needs CGO and a C compiler
```

## Not done yet

- Fewer misses on emergencies and self-harm, then a fourth fresh round to measure it.
- Multi-message conversations, reply proposals for approval, dashboard redesign.

## Caution

This uses an unofficial WhatsApp Web library. Automating a personal account may break WhatsApp's
terms and can get a number restricted. Message databases stay on your computer and are git-ignored.
