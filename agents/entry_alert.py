"""توصيات مباشرة من أنظمة: نطاق آسيا، المؤشرات، الاختراق."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from core.notify import telegram_send
from core.risk import lot_size

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
STATE = REPORTS / "entry_alert.json"
BAGHDAD = "Asia/Baghdad"

NAMES = {"asia": "نطاق آسيا", "score": "المؤشرات", "breakout": "الاختراق", "aws": "نظام أوس", "nyr": "نظام نطاق نيويورك"}
SIDE_AR = {"buy": "شراء", "sell": "بيع"}

NEAR_PCT = 0.004
SCORE_NEAR = 9.0
BUY_TH, SELL_TH = 65.0, 35.0
MAX_NEAR_PER_DAY = 8
KEEP = 400


def _load() -> dict:
    try:
        return json.loads(STATE.read_text("utf-8"))
    except Exception:
        return {}


def _save(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, STATE)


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


def _lot_line(cfg: dict, entry: float, sl: float) -> str:
    r = cfg.get("risk", {}) or {}
    res = lot_size(float(r.get("balance", 1000)), float(r.get("risk_pct", 1)),
                   abs(entry - sl), float(r.get("contract_size", 100)),
                   float(r.get("lot_step", 0.01)), float(r.get("min_lot", 0.01)))
    line = f"اللوت: {res['lot']}  (مخاطرة {res['risk_amount']}$)"
    if res.get("note"):
        line += "\n⚠️ " + str(res["note"])
    return line


def _entry_msg(name: str, op: dict, cfg: dict) -> str:
    from core import stages
    side = str(op.get("side", ""))
    entry, sl, d, _ = stages.base(op)
    head = [
        f"🔔 توصية دخول — {NAMES.get(name, name)}",
        f"الاتجاه: {SIDE_AR.get(side, side)}",
        f"الدخول: {entry}",
        f"الوقف: {sl}",
    ]
    if stages.staged(op):
        t1, t2 = stages.targets(op)
        head += [
            f"🎯 هدف 1: {t1} — أغلق 50% وانقل الوقف إلى الدخول",
            f"🎯 هدف 2: {t2} — أغلق 30%",
            f"🎯 الباقي 20%: وقف متحرك يبعد {round(stages.TRAIL * d, 2)}$ عن أفضل سعر",
        ]
    else:
        tp = float(op["tp"])
        rr = round(abs(tp - entry) / d, 2) if d else 0.0
        head.append(f"الهدف: {tp}   (R:R = {rr})")
    if op.get("why"):
        head.insert(2, "السبب: " + str(op["why"]))
    if name in ("breakout", "aws"):
        head.append("🔍 نظام قيد المراجعة — اختباره التاريخي سلبي حتى الآن.")
    elif name == "nyr":
        head.append("🔍 نظام تحت القياس — اختباره التاريخي موجب، لكنه يتحرك مع نظام نطاق آسيا؛ إذا دخلت الاثنين خلّيهما صفقة واحدة.")
    return "\n".join(head + ["", "ديمو فقط — النظام تحت القياس."])


def _near_msg(name: str, side: str, level: float, price: float, unit: str) -> str:
    if unit == "score":
        body = f"المؤشر الآن: {level}   العتبة: {BUY_TH if side == 'buy' else SELL_TH}"
    else:
        body = (f"المستوى: {level}   السعر: {price}   "
                f"الفرق: {round(abs(level - price), 2)}$")
    return "\n".join([
        f"⏳ اقتراب — {NAMES.get(name, name)}",
        f"الاتجاه المتوقع: {SIDE_AR.get(side, side)}",
        body,
        "راقب فقط — لا تدخل قبل إشعار الدخول.",
    ])


def _price(data: dict) -> float | None:
    try:
        return round(float((data or {})["entry"]["close"].iloc[-1]), 2)
    except Exception:
        return None


def _near(price: float | None) -> list:
    out: list = []
    b = _log("breakout")
    if price and b and not _opens(b):
        for lvl, side in ((b.get("hi"), "buy"), (b.get("lo"), "sell")):
            try:
                lvl = float(lvl)
            except (TypeError, ValueError):
                continue
            if abs(lvl - price) <= price * NEAR_PCT:
                out.append(("breakout", side, round(lvl, 2), price, "price"))
    a = _log("asia")
    pl = a.get("plan") or {}
    if price and not _opens(a) and pl.get("status") == "wait":
        try:
            lvl = float(pl.get("level"))
        except (TypeError, ValueError):
            lvl = None
        if lvl and abs(lvl - price) <= price * NEAR_PCT:
            out.append(("asia", str(pl.get("side", "")), round(lvl, 2), price, "price"))
    s = _log("score")
    if s and not _opens(s):
        try:
            sc = float(s.get("score"))
        except (TypeError, ValueError):
            sc = None
        if sc is not None:
            if BUY_TH - SCORE_NEAR <= sc < BUY_TH:
                out.append(("score", "buy", round(sc, 1), sc, "score"))
            elif SELL_TH < sc <= SELL_TH + SCORE_NEAR:
                out.append(("score", "sell", round(sc, 1), sc, "score"))
    return out


def check(cfg: dict, data: dict | None = None, now: pd.Timestamp | None = None) -> str:
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    day = now.strftime("%Y-%m-%d")
    st = _load()
    if st.get("day") != day:
        st = {"day": day, "near": 0, "sent": list(st.get("sent", []))[-KEEP:]}
    sent = list(st.get("sent", []))
    seen = set(sent)
    msgs: list = []
    entries: list = []
    for name in ("asia", "score", "breakout", "aws", "nyr"):
        for op in _opens(_log(name)):
            key = f"entry|{name}|{op.get('t')}"
            if key in seen or not all(k in op for k in ("entry", "sl", "tp")):
                continue
            seen.add(key)
            sent.append(key)
            _m = _entry_msg(name, op, cfg)
            try:
                from agents.close_alert import tag_line
                _m += tag_line(data, op)
                from core.openlock import exposure_line
                _m += exposure_line(cfg, name)
            except Exception:
                pass
            msgs.append(_m)
            entries.append((name, op))
    try:
        from agents.close_alert import close_msgs
        _cm, _ck = close_msgs(seen)
        for _k in _ck:
            seen.add(_k)
            sent.append(_k)
        msgs.extend(_cm)
    except Exception:
        pass
    try:
        from agents.aws_log import break_msgs
        _bm, _bk = break_msgs(seen, now)
        for _k in _bk:
            seen.add(_k)
            sent.append(_k)
        msgs.extend(_bm)
    except Exception:
        pass
    near = int(st.get("near", 0))
    if near < MAX_NEAR_PER_DAY:
        for name, side, lvl, px, unit in _near(_price(data)):
            key = f"near|{name}|{day}|{side}"
            if key in seen:
                continue
            seen.add(key)
            sent.append(key)
            near += 1
            msgs.append(_near_msg(name, side, lvl, px, unit))
            if near >= MAX_NEAR_PER_DAY:
                break
    st["day"], st["near"], st["sent"] = day, near, sent[-KEEP:]
    if not msgs:
        _save(st)
        return "no alerts"
    tg = dict(cfg.get("telegram") or {})
    tg["force"] = True
    out_cfg = {**cfg, "telegram": tg}
    ok = 0
    for m in msgs:
        try:
            if telegram_send(out_cfg, m):
                ok += 1
        except Exception:
            pass
    for nm, eop in entries:
        try:
            from agents.market_context import verdict
            vt = verdict(cfg, nm, eop)
            if vt:
                telegram_send(out_cfg, vt)
        except Exception:
            pass
    _save(st)
    return f"sent {ok}/{len(msgs)}"
