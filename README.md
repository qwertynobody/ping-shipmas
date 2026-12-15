# Ping — One Text Away

**Merry Shipmas entry prototype**
- Main challenge: **Linq — "One Text Away"** ($3,000)
- Power-Ups: **Shelled AI** ($700) · **Nebius** ($1,500 credits)
- Submission deadline: **2026-12-20 15:59 Beijing time**

Ping is a personal agent you reach by texting it like a friend on iMessage.
It remembers who you are, acts in the real world (weather, reminders, lists,
notes), briefs you, and deploys a small fleet of helper agents in parallel.
The right-hand panel shows the agent's live state — memory, reminders, list,
and every deployed agent — updating as you text, so judges can *see* actions
happen, not just read chat.

## Run it (zero dependencies)

Requires Python 3.10+. No pip installs.

```bash
cd ~/workspace/shipmas
python3 app.py            # http://127.0.0.1:8765
```

Open the URL, tap the suggestion chips or type. State persists in
`data/state.json` (delete it or hit **Reset demo** to start fresh).
Port override: `PORT=9000 python3 app.py`.

Smoke test (server must be running):

```bash
python3 test_smoke.py
```

## Connect Nebius Token Factory (Power-Up)

The model layer speaks the OpenAI-compatible API, so Nebius is three env vars.
Get a key at <https://tokenfactory.nebius.com/> → API keys (account already
exists with $25 free credits; key creation is a manual step, not done by code).

```bash
export NEBIUS_API_KEY=your-key-here
export NEBIUS_BASE_URL="https://api.tokenfactory.nebius.com/v1/"
export NEBIUS_MODEL="nvidia/nemotron-3-super-120b-a12b"
python3 app.py
```

- Verify the exact model id available to the account first:
  `curl https://api.tokenfactory.nebius.com/v1/models -H "Authorization: Bearer $NEBIUS_API_KEY"`
  then set `NEBIUS_MODEL` to one from the list (e.g. a Nemotron or Kimi id).
- With a key set, open-ended chat is answered by the model (panel badge turns
  **LIVE** and shows model + base URL); deterministic actions (weather /
  reminders / lists / agents) still execute in code first, and the model
  receives memory + reminders + list as context.
- With **no key**, a local rule engine answers everything, so the demo never
  dead-ends. Any provider error also falls back to rules automatically.
- `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL` work as aliases.

Why this model choice: Nemotron-class open models on Token Factory support
function calling and long context at low cost — a good fit for a texting agent
that must stay cheap per message. (Confirm availability via `/v1/models`.)

## Linq integration point (main challenge)

Sandbox application is submitted and **waitlisted** — no Linq API access yet,
so the demo uses a pixel-faithful iMessage UI plus a ready webhook:

```
POST /api/linq/webhook
{"from": "+1...", "text": "remind me to call mom tomorrow 9am"}
→ {"to": "+1...", "reply_text": "Done — I'll remind you…", "actions": [...]}
```

Once the sandbox is approved: point Linq's inbound webhook at this endpoint,
confirm the real payload schema (the handler already normalises
`text` / `message` / `data.text` and `from` / `sender`), and send
`reply_text` back through the Linq API with the issued bearer token and
assigned number. The agent core does not change. Remember the opt-in rule:
the recipient must text the sandbox number first before Ping can reply.

## Shelled AI integration point (Power-Up)

Texting **"deploy 3 agents"** spawns parallel helper agents (weather scout,
briefing, list keeper, researcher), each doing a real task with visible
status/result in the fleet panel. Today they run as local threads
(`run_agent_job` in `app.py`); the registry, UI and chat command are the
product surface. To claim the Power-Up for real: log in at
<https://app.shelled.ai>, confirm the developer API (endpoint/key/agent
creation), and swap the thread body for Shelled API calls that create and
run each agent — then deploy as many genuinely-working agents as the free
tier allows (brief says 5 agents / 1,000 calls a month; verify in-app).

## What already works vs. what's missing

| Piece | Status |
|---|---|
| iMessage-style multi-turn chat, typing indicator, chips | ✅ working |
| Memory (name / city / notes) across turns, persisted to disk | ✅ working |
| Real weather (Open-Meteo, keyless) | ✅ working |
| Reminders (EN + 中文 time parsing), list, notes, briefing | ✅ working |
| Agent fleet deployment with live status panel | ✅ local threads |
| Nebius model chat | ✅ key created (shipmas2), model id verified in live /v1/models 2026-12-14; smoke tests pass |
| Real iMessage via Linq | ⏳ sandbox waitlisted — webhook ready |
| Shelled-hosted agents | ⏳ needs login to confirm API, then swap-in |
| Reminder *delivery* (push at due time) | ❌ needs Linq number to text back |

## 90-second demo script

1. **(0:00)** "This is Ping. No app to install — you just text it, like a
   friend on iMessage." Show phone + live panel.
2. **(0:10)** Tap **"My name is Lucas"**, then **"I live in Pingliang"** —
   point at Memory card filling in. "It remembers you."
3. **(0:25)** Tap **"Weather?"** — real forecast comes back, action pill
   shows the lookup. "Real data, real action — and it knew my city."
4. **(0:40)** Tap **"Remind me to call mom tomorrow 9am"**, then
   **"Add milk, eggs to my list"** — Reminders + List cards update live.
5. **(0:55)** Tap **"Deploy 3 agents"** — fleet panel fills, agents flip
   from working to done with results. "Ping delegates — this is the Shelled
   fleet surface."
6. **(1:10)** Tap **"Briefing"** — one text summarises reminders, list and
   weather. "Everything it knows, one text away."
7. **(1:20)** Close: "Brain runs on Nebius Token Factory (Nemotron,
   OpenAI-compatible); the Linq webhook is built and waiting on sandbox
   approval to go live on real iMessage. One text away."

Record at 1080p, phone left / panel right, chips only (no typing) so it
stays under 90s. If the Nebius key is live by then, add one free-form
question before the close and show the LIVE badge.

## Files

- `app.py` — server + agent (stdlib only)
- `static/index.html` — iMessage UI + live state panel
- `test_smoke.py` — end-to-end checks against a running server
- `.env.example` — env var template (copy values into your shell, no loader)
- `data/state.json` — demo state (auto-created, safe to delete)
