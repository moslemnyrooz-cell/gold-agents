"""زر سياق السوق: رأي ثانٍ من Claude مع بحث ويب محدود.

يُستدعى من بوت تلكرام فقط (عند الطلب)، مو تلقائياً، حتى تبقى الكلفة واطية.
النتيجة تنخزن بالكاش لمدة 20 دقيقة.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests

from core.llm import _api_key

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
CACHE = REPORTS / "market_context.json"

API = "https://api.anthropic.com/v1/messages"
MODEL = "claude-opus-5-5"
TTL = 1200
MAX_TOKENS = 4000
TOOLS = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 2}]

SYSTEM = """You are a gold (XAU/USD) market-context analyst for a bot called gold-agents.
You give a SECOND OPINION on setups the bot already produced. You never invent entries.

The bot runs three deterministic systems: Asia range (K_SL 0.6 ATR, RR 1.5),
indicator score (buy >= 65, sell <= 35, K_ATR 1.5) and 55-bar H1 breakout.
Treat the numbers you are given as authoritative; never recompute them.
Your value is only what the bot is blind to: USD strength, real yields,
Fed and central-bank news, high-impact releases due in the next 24h,
and whether the daily trend opposes the trade.

Evidence status, state it honestly whenever trust comes up: these systems have
only about 12 closed trades, every one a sell, recorded while gold fell from
about 3869 to 3602. No buy signal has ever been tested, and earlier work on this
project (22 months, 9 variants, 3943 combinations) found nothing that beat random
entry. Never call them proven, successful or profitable.

OUTPUT: Arabic only, under 150 words, no preamble, exactly these four lines:
السياق: <what is driving gold right now>
الموافقة: <AGREE / DISAGREE / NEUTRAL> — <one reason>
أهم خطر: <one line>
المصدر: <source name + date>

At most 2 web searches. If two searches do not settle it, write what is unknown
instead of searching again. Never invent a price, level or date.
This is analysis, not financial advice; the user trades demo only."""


def _log(name: str) -> dict:
    try:
        return json.loads((REPORTS / f"{name}_log.json").read_text("utf-8"))
    except Exception:
        return {}


def _opens(d: dict) -> list:
    op = d.get("open")
    if isinstance(op, dict):
        return [op]
    if isinstance(op, list):
        return [x for x in op if isinstance(x, dict)]
    return []


def _snapshot() -> str:
    b, s, a = _log("breakout"), _log("score"), _log("asia")
    pl = a.get("plan") or {}
    lines = [
        f"price: {b.get('price')}  (H1 bar {b.get('bar')})",
        f"breakout 55: hi {b.get('hi')}  lo {b.get('lo')}",
        f"score: {s.get('score')}  state {s.get('state')}  (buy>=65 sell<=35)",
        f"asia plan: side {pl.get('side')}  level {pl.get('level')}  status {pl.get('status')}",
    ]
    for n in ("asia", "score", "breakout"):
        for op in _opens(_log(n)):
            lines.append(f"OPEN {n}: {op.get('side')} entry {op.get('entry')} "
                         f"sl {op.get('sl')} tp {op.get('tp')}")
    return "\n".join(lines)


def _text(data: dict) -> str:
    out = []
    for blk in data.get("content") or []:
        if isinstance(blk, dict) and blk.get("type") == "text":
            out.append(blk.get("text") or "")
    return "\n".join(x for x in out if x).strip()


def _post(key: str, body: dict) -> tuple:
    h = {"x-api-key": key, "anthropic-version": "2023-06-01",
         "content-type": "application/json"}
    r = requests.post(API, headers=h, json=body, timeout=180)
    return r.status_code, (r.json() if r.content else {})


def context_text(cfg: dict, force: bool = False) -> str:
    key = _api_key(cfg.get("llm", {}) or {})
    if not key:
        return "ما كو مفتاح Claude API على السيرفر."

    if not force:
        try:
            c = json.loads(CACHE.read_text("utf-8"))
            if time.time() - float(c.get("at", 0)) < TTL:
                return c.get("text", "") + "\n\n(محفوظ من قبل دقائق)"
        except Exception:
            pass

    user = "أرقام البوت الآن:\n" + _snapshot() + "\n\nاعطني سياق السوق ورأيك."
    mdl = (cfg.get("llm") or {}).get("context_model", MODEL)
    body = {"model": mdl, "max_tokens": MAX_TOKENS, "system": SYSTEM,
            "messages": [{"role": "user", "content": user}], "tools": TOOLS}

    code, data = _post(key, body)
    if code != 200:                      # البحث مو متاح؟ نعيد بدون أدوات
        body.pop("tools", None)
        code, data = _post(key, body)
        if code != 200:
            return f"تعذر الاتصال بـ Claude (رمز {code})."

    txt = _text(data)
    if not txt:
        return "ما رجع جواب."
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({"at": time.time(), "text": txt},
                                    ensure_ascii=False), "utf-8")
    except Exception:
        pass
    return txt
