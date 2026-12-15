#!/usr/bin/env python3
"""
Ping — One Text Away
Merry Shipmas prototype: Linq (main) + Shelled AI + Nebius (Power-Ups)

Zero-dependency Python 3.10+ app.
- iMessage-style chat UI (static/index.html)
- Stateful agent: remembers profile, reminders, lists, notes across turns
- Real local actions: weather (Open-Meteo, no key), reminders, lists, notes,
  agent-fleet deployment (local threads; Shelled AI swap-in point)
- Model: any OpenAI-compatible endpoint via env vars.
  Default target is Nebius Token Factory:
    NEBIUS_API_KEY=your-key-here
    NEBIUS_BASE_URL=https://api.tokenfactory.nebius.com/v1/
    NEBIUS_MODEL=nvidia/nemotron-3-super-120b-a12b   (check /v1/models)
  With no key, a local rule engine answers so the demo always runs.
- Linq swap-in point: POST /api/linq/webhook accepts an inbound text
  payload and returns the reply text to send back through Linq once the
  sandbox is approved. No external account is created by this code.
"""
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "data" / "state.json"
PORT = int(os.environ.get("PORT", "8765"))

API_KEY = os.environ.get("NEBIUS_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
BASE_URL = (os.environ.get("NEBIUS_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
            or "https://api.tokenfactory.nebius.com/v1/").rstrip("/") + "/"
MODEL = os.environ.get("NEBIUS_MODEL") or os.environ.get("OPENAI_MODEL") \
    or "nvidia/nemotron-3-super-120b-a12b"

_lock = threading.Lock()


# ---------------------------------------------------------------- state
def default_state():
    return {
        "profile": {"name": None, "city": None},
        "reminders": [],   # {id, text, due_iso, created_iso, done}
        "list": [],        # shopping / todo items (strings)
        "notes": [],       # {text, created_iso}
        "agents": [],      # {id, name, task, status, result, created_iso}
        "history": [],     # {role, content, ts}
    }


def load_state():
    if DATA_FILE.exists():
        try:
            s = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            base = default_state()
            base.update(s)
            return base
        except Exception:
            pass
    return default_state()


def save_state(state):
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


STATE = load_state()


def now():
    # Demo timezone (override with PING_TZ); VM clock is UTC, user is Beijing.
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(os.environ.get("PING_TZ", "Asia/Shanghai")))
    except Exception:
        return datetime.now().astimezone()


def fmt_dt(dt):
    return dt.strftime("%a %b %d, %H:%M")


# ---------------------------------------------------------------- weather (real, keyless)
WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
       45: "fog", 48: "fog", 51: "light drizzle", 53: "drizzle", 55: "drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 71: "light snow",
       73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers",
       82: "violent showers", 95: "thunderstorm", 96: "thunderstorm w/ hail",
       99: "thunderstorm w/ hail"}


def http_get_json(url, timeout=5):
    req = urllib.request.Request(url, headers={"User-Agent": "ping-shipmas/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def get_weather(city):
    """Real weather via Open-Meteo (free, no API key). Returns dict or None."""
    try:
        q = urllib.parse.quote(city)
        geo = http_get_json(
            f"https://geocoding-api.open-meteo.com/v1/search?name={q}&count=1&language=en")
        results = geo.get("results") or []
        if not results:
            return None
        g = results[0]
        fc = http_get_json(
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={g['latitude']}&longitude={g['longitude']}"
            "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m"
            "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
            "&timezone=auto&forecast_days=2")
        cur, daily = fc["current"], fc["daily"]
        return {
            "place": ", ".join(x for x in [g.get("name"), g.get("country")] if x),
            "temp": cur["temperature_2m"], "feels": cur["apparent_temperature"],
            "cond": WMO.get(cur["weather_code"], "unknown"),
            "wind": cur["wind_speed_10m"],
            "hi": daily["temperature_2m_max"][0], "lo": daily["temperature_2m_min"][0],
            "rain": daily["precipitation_probability_max"][0],
            "tomorrow_hi": daily["temperature_2m_max"][1],
            "tomorrow_lo": daily["temperature_2m_min"][1],
        }
    except Exception:
        return None


# ---------------------------------------------------------------- LLM (OpenAI-compatible)
def llm_chat(state, user_text):
    """Returns reply string, or None if no key / call failed (caller falls back)."""
    if not API_KEY:
        return None
    ctx = {
        "profile": state["profile"],
        "reminders": [r["text"] + " @ " + r["due_iso"] for r in state["reminders"] if not r["done"]],
        "list": state["list"],
        "notes": [n["text"] for n in state["notes"][-5:]],
    }
    messages = [{
        "role": "system",
        "content": ("You are Ping, a friendly personal agent the user texts like a friend "
                    "over iMessage. Reply briefly (1-3 short sentences), warm, concrete. "
                    "You remember this context: " + json.dumps(ctx, ensure_ascii=False)
                    + f" Current local time: {now().isoformat()}. "
                    "Actions like reminders/lists/weather are executed by the system "
                    "before you see the message; never claim you did something not in context."),
    }]
    for h in state["history"][-10:]:
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": user_text})
    body = json.dumps({"model": MODEL, "messages": messages,
                       "temperature": 0.7, "max_tokens": 300}).encode()
    req = urllib.request.Request(
        BASE_URL + "chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {API_KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"].strip()
    except Exception as e:  # keep demo alive on any provider error
        print(f"[llm] call failed, falling back to rules: {e}")
        return None


# ---------------------------------------------------------------- agent fleet (Shelled swap-in)
def run_agent_job(agent_id, kind, arg, state_snapshot):
    """A deployed sub-agent doing one real, visible task in a thread.
    Shelled AI integration point: replace this local thread with a Shelled
    API call that creates/runs the agent; the registry + UI stay the same."""
    time.sleep(1.2)  # make 'working' state visible in the demo
    try:
        if kind == "weather":
            w = get_weather(arg or state_snapshot["profile"].get("city") or "Beijing")
            result = (f"{w['place']}: {w['temp']}°C, {w['cond']}, "
                      f"high {w['hi']}° / low {w['lo']}°") if w else "weather lookup failed"
        elif kind == "briefing":
            open_r = [r for r in state_snapshot["reminders"] if not r["done"]]
            result = (f"{len(open_r)} open reminder(s), {len(state_snapshot['list'])} "
                      f"list item(s), {len(state_snapshot['notes'])} note(s) on file")
        elif kind == "list":
            result = ("list: " + (", ".join(state_snapshot["list"]) or "empty"))
        else:
            result = f"researched '{arg}': noted for the main agent"
    except Exception as e:
        result = f"failed: {e}"
    with _lock:
        for a in STATE["agents"]:
            if a["id"] == agent_id:
                a["status"], a["result"] = "done", result
        save_state(STATE)


def deploy_agents(state, count, topic):
    jobs = [("weather", topic), ("briefing", topic), ("list", topic),
            ("research", topic), ("briefing", topic)]
    created = []
    snapshot = json.loads(json.dumps(state))
    for i in range(max(1, min(count, 5))):
        kind, arg = jobs[i % len(jobs)]
        agent = {"id": f"ag-{int(time.time()*1000)}-{i}",
                 "name": f"agent-{len(state['agents']) + 1}",
                 "task": f"{kind}: {arg}" if arg else kind,
                 "status": "working", "result": None,
                 "created_iso": now().isoformat()}
        state["agents"].append(agent)
        created.append(agent)
        threading.Thread(target=run_agent_job,
                         args=(agent["id"], kind, arg, snapshot),
                         daemon=True).start()
    return created


# ---------------------------------------------------------------- intent parsing (EN + ZH)
def parse_due(text, base):
    """Very small time parser: 'in 30 minutes', 'tomorrow 9am', '明天早上9点', '今晚8点'."""
    t = text.lower()
    m = re.search(r"in\s+(\d+)\s*(min|minute|hour|hr)", t)
    if m:
        n = int(m.group(1))
        return base + (timedelta(minutes=n) if m.group(2).startswith("min")
                       else timedelta(hours=n))
    m = re.search(r"(\d+)\s*分钟后", text)
    if m:
        return base + timedelta(minutes=int(m.group(1)))
    m = re.search(r"(\d+)\s*小时后", text)
    if m:
        return base + timedelta(hours=int(m.group(1)))

    day = base
    if "tomorrow" in t or "明天" in text:
        day = base + timedelta(days=1)
    elif "tonight" in t or "今晚" in text or "今天晚上" in text:
        day = base
    hour = None
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", t)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) == "pm" and hour < 12:
            hour += 12
        if m.group(3) == "am" and hour == 12:
            hour = 0
    else:
        m = re.search(r"(早上|上午|中午|下午|晚上|今晚)?\s*(\d{1,2})\s*点(?:(\d{1,2})分)?", text)
        if m:
            hour, minute = int(m.group(2)), int(m.group(3) or 0)
            if m.group(1) in ("下午", "晚上", "今晚") and hour < 12:
                hour += 12
            if m.group(1) == "中午" and hour < 12:
                hour = 12
    if hour is not None:
        due = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= base and "tomorrow" not in t and "明天" not in text:
            due += timedelta(days=1)
        return due
    if "tomorrow" in t or "明天" in text:
        return (base + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    return base + timedelta(hours=1)


def clean_task(text):
    s = text
    for pat in [r"^(please\s+)?remind me( to)?\s*", r"^提醒我\s*", r"^记得提醒我\s*",
                r"\s*(tomorrow|tonight)(\s+at)?\s*\d{0,2}(:\d{2})?\s*(am|pm)?\s*$",
                r"\s*in\s+\d+\s*(minutes?|hours?|hrs?)\s*$",
                r"\s*(明天|今晚|今天晚上)?(早上|上午|中午|下午|晚上)?\s*\d{1,2}\s*点(\d{1,2}分)?\s*$",
                r"\s*\d+\s*(分钟|小时)后\s*$"]:
        s = re.sub(pat, "", s, flags=re.I).strip(" ,，。")
    return s or text.strip()


def handle_message(state, text):
    """Returns (reply, actions). Actions are executed for real, then described."""
    raw, t = text.strip(), text.strip().lower()
    actions = []
    name = state["profile"].get("name")
    hi = f"{name}, " if name else ""

    # --- remember profile ---
    m = re.search(r"(?:my name is|i'?m|call me)\s+([A-Za-z][A-Za-z ]{0,20})", raw, re.I) \
        or re.search(r"(?:我叫|叫我)\s*([^\s，。,.]{1,10})", raw)
    if m and ("name" in t or "call me" in t or "我叫" in raw or "叫我" in raw):
        state["profile"]["name"] = m.group(1).strip().title()
        actions.append({"type": "memory", "label": "Saved your name",
                        "detail": state["profile"]["name"]})
        return f"Nice to meet you, {state['profile']['name']}! I'll remember that. " \
               "Text me anything — weather, a reminder, a list.", actions
    m = re.search(r"(?:i live in|i'?m in|my city is)\s+([A-Za-z][A-Za-z ]{0,25})", raw, re.I) \
        or re.search(r"(?:我住在|我在)\s*([^\s，。,.]{1,12})", raw)
    if m and any(k in t for k in ("live", "city")) or (m and ("我住在" in raw)):
        city = m.group(1).strip().title()
        state["profile"]["city"] = city
        actions.append({"type": "memory", "label": "Saved your city", "detail": city})
        return f"Got it — {city} saved. Ask me 'weather?' anytime and I'll check {city}.", actions

    # --- deploy agent fleet (Shelled Power-Up surface) ---
    m = re.search(r"(?:deploy|spin up|launch|派出|部署)\s*(\d+)?\s*(?:agents?|个?agent|个?智能体)?"
                  r"(?:\s+(?:to|for|去|帮我))?\s*(.*)", t)
    if m and any(k in t for k in ("agent", "智能体")):
        count = int(m.group(1) or 3)
        topic = (m.group(2) or "").strip(" .。") or state["profile"].get("city") or "today"
        created = deploy_agents(state, count, topic)
        for a in created:
            actions.append({"type": "agent", "label": f"Deployed {a['name']}",
                            "detail": a["task"]})
        return (f"On it — deployed {len(created)} agents in parallel "
                f"({', '.join(a['task'].split(':')[0] for a in created)}). "
                "Watch the panel on the right; results land in a second or two."), actions

    # --- weather ---
    if any(k in t for k in ("weather", "天气", "气温", "下雨", "下雪", "冷不冷", "热不热")):
        m = re.search(r"(?:in|at)\s+([A-Za-z][A-Za-z ]{0,25}?)(?:\?|$| today| tomorrow)", raw, re.I) \
            or re.search(r"([^\s，。,.?？]{1,12}?)(?:的)?天气", raw)
        city = (m.group(1).strip() if m else None) or state["profile"].get("city")
        if not city:
            return "Which city? Tell me once ('I live in …') and I'll remember it.", actions
        w = get_weather(city)
        if not w:
            return f"I couldn't look up {city} just now — network hiccup. Try again?", actions
        state["profile"]["city"] = state["profile"].get("city") or city.title()
        actions.append({"type": "weather", "label": f"Checked weather · {w['place']}",
                        "detail": f"{w['temp']}°C {w['cond']}"})
        return (f"{hi}{w['place']} right now: {w['temp']}°C (feels {w['feels']}°), "
                f"{w['cond']}, wind {w['wind']} km/h. Today {w['lo']}–{w['hi']}°, "
                f"rain chance {w['rain']}%. Tomorrow {w['tomorrow_lo']}–{w['tomorrow_hi']}°."), actions

    # --- reminders: list ---
    if re.search(r"(my reminders|list reminders|what.*remind|我的提醒|有哪些提醒|提醒列表)", t):
        open_r = [r for r in state["reminders"] if not r["done"]]
        if not open_r:
            return "No open reminders. Text 'remind me to … tomorrow 9am' and I'll set one.", actions
        lines = [f"• {r['text']} — {fmt_dt(datetime.fromisoformat(r['due_iso']))}"
                 for r in open_r]
        return "Your reminders:\n" + "\n".join(lines), actions

    # --- reminders: create ---
    if any(k in t for k in ("remind me", "提醒我", "记得提醒")):
        due = parse_due(raw, now())
        task = clean_task(raw)
        state["reminders"].append({
            "id": f"rm-{int(time.time()*1000)}", "text": task,
            "due_iso": due.isoformat(), "created_iso": now().isoformat(), "done": False})
        actions.append({"type": "reminder", "label": "Reminder created",
                        "detail": f"{task} · {fmt_dt(due)}"})
        return f"Done{', ' + name if name else ''} — I'll remind you to {task} " \
               f"on {fmt_dt(due)}. It's saved; ask 'my reminders' anytime.", actions

    # --- list: add / show / clear ---
    m = re.search(r"(?:add|put)\s+(.+?)\s+(?:to|on)\s+(?:my\s+)?(?:shopping\s+)?list", raw, re.I) \
        or re.search(r"(?:把)?(.+?)(?:加到|加入)(?:购物)?清单", raw) \
        or re.search(r"清单(?:里)?(?:加|添加)\s*(.+)", raw)
    if m:
        items = [x.strip() for x in re.split(r",|，|、|\band\b", m.group(1)) if x.strip()]
        state["list"].extend(items)
        actions.append({"type": "list", "label": "Added to list",
                        "detail": ", ".join(items)})
        return (f"Added {', '.join(items)}. Your list now: "
                f"{', '.join(state['list'])}."), actions
    if re.search(r"(show|what'?s on|my list|清单|购物单)", t) and "add" not in t:
        if any(k in t for k in ("clear", "清空")):
            state["list"] = []
            actions.append({"type": "list", "label": "List cleared", "detail": ""})
            return "List cleared. Fresh start.", actions
        return ("Your list: " + (", ".join(state["list"]) or "empty — "
                "text 'add milk to my list' to start one.")), actions

    # --- notes ---
    m = re.search(r"(?:note|remember that|记一下|记住)[:：]?\s*(.+)", raw, re.I)
    if m:
        state["notes"].append({"text": m.group(1).strip(),
                                "created_iso": now().isoformat()})
        actions.append({"type": "note", "label": "Note saved", "detail": m.group(1).strip()})
        return "Saved. I'll keep that in mind.", actions

    # --- briefing / summary ---
    if any(k in t for k in ("briefing", "summary", "what do i have", "总结", "汇报", "今天有什么")):
        open_r = [r for r in state["reminders"] if not r["done"]]
        parts = [f"{len(open_r)} reminder(s) open"]
        if open_r:
            nxt = min(open_r, key=lambda r: r["due_iso"])
            parts.append(f"next: {nxt['text']} ({fmt_dt(datetime.fromisoformat(nxt['due_iso']))})")
        parts.append(f"list: {', '.join(state['list']) or 'empty'}")
        if state["profile"].get("city"):
            w = get_weather(state["profile"]["city"])
            if w:
                parts.append(f"{w['place']} {w['temp']}°C {w['cond']}")
                actions.append({"type": "weather", "label": "Checked weather",
                                "detail": w["place"]})
        return f"{hi}here's your briefing — " + "; ".join(parts) + ".", actions

    # --- help / greeting ---
    if any(k in t for k in ("help", "what can you do", "你能做什么", "功能")):
        return ("Text me like a person. I can: check real weather ('weather in Tokyo?'), "
                "set reminders ('remind me to call mom tomorrow 9am'), keep a list "
                "('add milk, eggs to my list'), remember things ('my name is …', "
                "'I live in …'), deploy helper agents ('deploy 3 agents'), "
                "and brief you ('briefing')."), actions
    if re.fullmatch(r"(hi|hello|hey|你好|嗨|在吗)[!！。. ]*", t):
        who = f" {name}" if name else ""
        return (f"Hey{who}! One text away, as promised. Try 'weather?', "
                "'remind me to …', or 'help'."), actions

    # --- open chat: LLM if configured, else honest rule fallback ---
    reply = llm_chat(state, raw)
    if reply:
        actions.append({"type": "model", "label": "Answered by model", "detail": MODEL})
        return reply, actions
    return ("I hear you. In this demo build I act on weather, reminders, lists, "
            "notes and agent deployment — try 'help' for examples. "
            "(Connect a Nebius key and I'll chat about anything.)"), actions


def chat(text):
    with _lock:
        reply, actions = handle_message(STATE, text)
        STATE["history"].append({"role": "user", "content": text, "ts": now().isoformat()})
        STATE["history"].append({"role": "assistant", "content": reply, "ts": now().isoformat()})
        STATE["history"] = STATE["history"][-50:]
        save_state(STATE)
        return reply, actions


def public_state():
    with _lock:
        return {
            "profile": STATE["profile"],
            "reminders": [r for r in STATE["reminders"] if not r["done"]],
            "list": STATE["list"],
            "notes": STATE["notes"][-5:],
            "agents": STATE["agents"][-8:],
            "model": {"configured": bool(API_KEY), "model": MODEL if API_KEY else None,
                      "base_url": BASE_URL if API_KEY else None,
                      "mode": "nebius/openai-compatible" if API_KEY else "local-rules"},
        }


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}")

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            page = (ROOT / "static" / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
        elif self.path == "/api/health":
            self.send_json({"ok": True, "app": "ping-one-text-away",
                            "model_configured": bool(API_KEY),
                            "model": MODEL if API_KEY else None})
        elif self.path == "/api/state":
            self.send_json(public_state())
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path == "/api/chat":
            text = (self.read_json().get("message") or "").strip()
            if not text:
                return self.send_json({"error": "empty message"}, 400)
            reply, actions = chat(text)
            self.send_json({"reply": reply, "actions": actions, "state": public_state()})
        elif self.path == "/api/linq/webhook":
            # Linq integration point. Once the sandbox is approved, Linq will
            # POST inbound iMessages here; we run the same agent and return
            # the text to send back via the Linq API. Payload shape is
            # normalised defensively until the real schema is confirmed.
            payload = self.read_json()
            text = (payload.get("text") or payload.get("message")
                    or (payload.get("data") or {}).get("text") or "").strip()
            sender = payload.get("from") or payload.get("sender") or "unknown"
            if not text:
                return self.send_json({"error": "no text in payload"}, 400)
            reply, actions = chat(text)
            self.send_json({"to": sender, "reply_text": reply, "actions": actions,
                            "note": "TODO: send reply_text via Linq API once sandbox is live"})
        elif self.path == "/api/reset":
            with _lock:
                STATE.clear()
                STATE.update(default_state())
                save_state(STATE)
            self.send_json({"ok": True, "state": public_state()})
        else:
            self.send_json({"error": "not found"}, 404)


if __name__ == "__main__":
    print(f"Ping — One Text Away  http://127.0.0.1:{PORT}")
    print("Model:", f"{MODEL} @ {BASE_URL}" if API_KEY
          else "local rule engine (set NEBIUS_API_KEY to enable Nebius)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
