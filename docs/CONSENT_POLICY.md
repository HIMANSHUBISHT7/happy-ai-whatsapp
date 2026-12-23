# Consent Policy (Happy AI 2.0)

Consent version: `2026-11-20.v1`. Code: `whatsapp-mcp-server/happyai/consent.py`.

## What a contact agrees to
> Happy AI is an AI assistant made for Himanshu. If you agree, it may read the messages you send him and prepare replies for him. It always says it is an AI, never pretends to be Himanshu, and you can stop it at any time by sending STOP.

In this release (Shadow Mode) Happy AI only *prepares* replies for the owner to review. It sends nothing.

## Default: no consent
Nobody has consent until they opt in explicitly. These never count as consent:
- silence
- old conversations
- greetings
- "yes", "ok" or "haan" on their own
- the old Happy Bot conversation states

The 4 old Happy Bot chats were imported as `legacy_unverified`, which means no consent. Those people must opt in again.

## How consent is given
1. **By the contact**, in their own individual chat, sending one of these as the whole message:
   `START HAPPY AI`, `HAPPY AI START`, `YES HAPPY AI`, `HAPPY AI YES`, `HAAN HAPPY AI`, `HAPPY AI HAAN`, `I AGREE HAPPY AI`.
   - Case, punctuation, emoji and extra spaces don't matter, and look-alike letters such as fullwidth ones are folded.
   - The phrase inside a longer message does **not** count.
   - Shadow Mode cannot send a consent request, so you have to tell the person how to opt in yourself.
2. **By the owner**, on the dashboard Consent tab, only when the person clearly agreed (for example on a call). A written note describing how they agreed is required, and it is stored as the evidence.

Groups, channels, broadcasts, status updates and your own chat can never give consent.

## How consent ends (revocation is deliberately liberal)
- The whole message is a STOP word: `STOP`, `NO`, `NAHI`, `NAHIN`, `NA`, `UNSUBSCRIBE`, `OPT OUT`, `STOP AI`, `NO AI`, `BAND KARO`, `MAT BHEJO`, `स्टॉप`, `नहीं`, `ना`, `बंद करो`, `मत भेजो`. Hidden characters and look-alike letters are ignored.
- Or the message contains an AI opt-out anywhere: "stop happy ai", "don't want AI", "AI nahi chahiye", "bot nahi chahiye", "stop the bot", "ye AI wala reply band kar", or refuses the AI itself in other words ("I don't want to talk to an AI", "I'm not comfy with a machine", "ai se nahi", "bot ke saath convo nahi karni"). Preferring the real person without refusing the AI ("get Himanshu", "assistant se nahi") is not revocation.
- Or the owner revokes on the dashboard.

Revocation takes effect immediately, including for messages that arrive later. A bare "no" counts as STOP. That can stop the assistant when the person only meant "no" to a question, but stopping by mistake is the safe direction: you can see it on the Consent tab and they can opt in again.

"I want to talk to Himanshu" is **not** revocation. It hands that message to you.

## Versions
If the consent text changes, the version changes and every older consent stops being valid. Everyone must opt in again.

## What is stored (audit)
- `consents`: the current state per person. A person's LID and phone forms are treated as one person.
- `consent_events`: an append-only history of every grant, revocation and legacy import, each with who did it (`contact`, `owner` or `system`).
- Evidence for a message: the message id, the chat, its time, and a **sha256 hash** of the text. The message text itself is not copied.
- Evidence for an owner action: the owner's note.
- Each change also writes an `audit` row.

Nothing is ever deleted.

## Where it is enforced
The policy engine (`happyai/policy.py`) checks consent before anything else can happen for a message. The decision is stored in `policy_decisions` with every reason. Message text cannot change a consent decision: only stored records count.
