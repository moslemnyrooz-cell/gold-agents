"""رأي ثانٍ من Claude: سياق السوق عند الطلب، وحكم على كل صفقة دخول."""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests

from core.llm import _api_key

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
CACHE = REPORTS / "market_context.json"
VLOG = REPORTS / "verdicts.json"

API = "https://api.anthropic.com/v1/messages"
MODEL = "claude-opus-5-5"
TTL = 1200
MAX_TOKENS = 10000
TOOLS = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 2}]

SYSTEM = """You are a gold (XAU/USD) analyst for the gold-agents bot. You give a SECOND OPINION only. You never invent entries and never recompute the bot's numbers - treat them as authoritative.

The bot runs five deterministic systems: Asia range (K_SL 0.6 ATR), indicator score (buy >= 65, sell <= 35, K_ATR 1.5), 55-bar H1 breakout, and 'aws' (a strong H1 close through a support/resistance, equal-highs/lows or session high/low level, entered on the M15 retest of that level, stop half an ATR behind it). Exits are staged in all three: 50% closes at 1R and the stop moves to entry, 30% closes at 2R, the last 20% trails 1R behind the best price; the TP you are given is the 2R level.

TWO KINDS OF REQUEST

1) VERDICT - the message contains a new setup (system, side, entry, SL, TP). Reply with exactly these four lines, under 70 words total:
الموافقة: AGREE / DISAGREE / NEUTRAL
السبب: <one line, max 20 words>
أهم خطر: <one line>
المصدر: <source name + date>

2) CONTEXT - no setup attached. Reply with exactly these four lines, under 150 words:
السياق: <what is driving gold right now>
الاتجاه: <daily bias + invalidation level>
أهم خطر: <one line>
المصدر: <source name + date>

LANGUAGE
Always write the whole reply in Arabic - the reason, the risk and the source line - whatever language the request is in. The only exception is the verdict word itself: AGREE, DISSESTH

HOW TO JUDGE A SETUP
Judge only on what the bot is blind to: USD strength, real yields, Fed and central-bank news, high-impact releases due within 24 hours, and whether the daily trend opposes the trade. Never judge the entry/SL/TP arithmetic - it is already correct.
Do NOT default to AGREE. Say AGREE only when the macro picture actively supports the direction, DISAGREE when it actively opposes it, and NEUTRAL when it does neither. An honest NEUTRAL is worth more than a polite AGREE.

EVIDENCE STATUS - state this plainly whenever trust comes up
These systems have only about 12 closed trades, every one a sell, recorded while gold fell from about 3869 to 3602. No buy signal has ever been tested, and earlier work on this project (22 months, 9 variants, 3943 combinations) found nothing that beat random entry. Never call them proven, successful or profitable.

LIMITS
At most 2 web searches per request. If two searches do not settle it, write what is unknown instead of searching again. Never invent a price, level or date. Do not use bash unless a calculation is requested. This is analysis, not financial advice; the user trades demo only."""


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
    for n in ("asia", "score", "breakout", "aws", "nyr"):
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


def _ask(cfg: dict, user: str) -> str:
    """استدعاء واحد. يرجّع نص فارغ إذا فشل - البوت ما يعتمد عليه."""
    key = _api_key(cfg.get("llm", {}) or {})
    if not key:
        return ""
    mdl = (cfg.get("llm") or {}).get("context_model", MODEL)
    body = {"model": mdl, "max_tokens": MAX_TOKENS, "system": SYSTEM,
            "messages": [{"role": "user", "content": user}], "tools": TOOLS}
    try:
        code, data = _post(key, body)
        if code != 200 or not _text(data):
            body.pop("tools", None)
            code, data = _post(key, body)
        if code != 200:
            return ""
        return _text(data)
    except Exception:
        return ""


def context_text(cfg: dict, force: bool = False) -> str:
    if not force:
        try:
            c = json.loads(CACHE.read_text("utf-8"))
            if time.time() - float(c.get("at", 0)) < TTL:
                return c.get("text", "")
        except Exception:
            pass
    txt = _ask(cfg, "لا توجد صفقة. أعطني سياق السوق.\n\n" + _snapshot())
    if not txt:
        return "⏳ Claude مشغول حالياً — جرّب بعد دقيقة."
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({"at": time.time(), "text": txt},
                                    ensure_ascii=False), "utf-8")
    except Exception:
        pass
    return txt


def _tag(txt: str) -> str:
    up = txt.upper()
    for w in ("DISAGREE", "NEUTRAL", "AGREE"):
        if w in up:
            return w
    return "NONE"


def verdict(cfg: dict, system_name: str, op: dict) -> str:
    """حكم على صفقة دخول. يسجّل الرأي ويرجّع النص (أو فارغ عند الفشل)."""
    setup = (f"SETUP just opened by the bot:\n"
             f"system: {system_name}\nside: {op.get('side')}\n"
             f"entry: {op.get('entry')}\nsl: {op.get('sl')}\ntp: {op.get('tp')}\n"
             f"opened at: {op.get('t')}\n\nMarket snapshot:\n")
    txt = _ask(cfg, setup + _snapshot())
    if not txt:
        return ""
    rec = {"t": op.get("t"), "system": system_name, "side": op.get("side"),
           "entry": op.get("entry"), "sl": op.get("sl"), "tp": op.get("tp"),
           "verdict": _tag(txt), "text": txt, "at": time.time()}
    try:
        rows = json.loads(VLOG.read_text("utf-8")) if VLOG.exists() else []
    except Exception:
        rows = []
    rows.append(rec)
    try:
        VLOG.parent.mkdir(parents=True, exist_ok=True)
        VLOG.write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    except Exception:
        pass
    return txt
