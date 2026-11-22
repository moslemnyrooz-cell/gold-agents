"""
المراقبة اللحظية (بدون انتظار إغلاق شمعة 15 دقيقة).

يفحص السعر 24 ساعة بسرعة متغيّرة (شموع الدقيقة من Twelve Data = طلب واحد لكل فحص):
  كل 4 دقايق والسعر بعيد، وكل دقيقة والسعر قريب من مستوى — وكل فحص يغطي الدقايق اللي فاتت
  حتى ما يفوته لمس. ويرسل:
  1. قبل التحقق: «اقتراب» — السعر صار قريبًا من مستوى مهم.
  2. لحظة التحقق: «تحقّق الآن» — السعر لمس المستوى أو تجاوزه، والشمعة لم تُغلق بعد.
والتأكيد بعد إغلاق الشمعة يبقى من مهمة session_watch و breaker (كل 15 دقيقة).

المستويات المراقبة (تُحدَّث بعد كل تحليل في reports/live_levels.json):
  - قمم وقيعان الجلسات (CBDR / آسيا / لندن / نيويورك) وقمة وقاع اليوم السابق — اللي ما انسحبت بعد
  - الدعوم والمقاومات التاريخية القريبة (يومي + 4 ساعات)
  - البريكر بلوك النشط (اقتراب / ملامسة)
  - الأوردر بلوك اللي ما انكسر بعد (اقتراب / كسر جارٍ = بريكر محتمل)
"""
from __future__ import annotations

from core.timefmt import hm as _hm

import json
import os
import threading
import time
from pathlib import Path

import pandas as pd

from core.data import fetch_twelvedata
from core.notify import telegram_send
from core.sessions import BAGHDAD, is_market_closed

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
LEVELS = REPORTS / "live_levels.json"
STATE = REPORTS / "live_watch.json"
DEFAULTS = {
    "enabled": True,
    # فحص متغيّر السرعة حتى تبقى المراقبة 24 ساعة ضمن الخطة المجانية (800 طلب/يوم):
    "slow_sec": 240,           # السعر بعيد عن كل المستويات → كل 4 دقايق
    "fast_sec": 60,            # السعر قريب من مستوى → كل دقيقة
    "fast_zone_atr": 1.2,      # «قريب» للفحص السريع = ضمن 1.2 × ATR من أي مستوى (وبحد أدنى 6$)
    "daily_limit": 800,        # حد الخطة المجانية
    "main_reserve": 260,       # نحجز طلبات للتحليل كل 15 دقيقة (القياس الفعلي ≈ 11 طلب بالساعة + الخطط وإعادة التشغيل)
    "safety": 20,
    "levels_updates": True,    # رسالة عند ظهور مستوى جديد (جلسة خلصت / أوردر بلوك جديد)
    "max_level_updates": 10,
    "hours": ["00:00", "24:00"],  # 24 ساعة
    "near_atr": 0.5,           # «اقتراب» = المسافة ≤ نصف ATR فريم 15 دقيقة
    "near_min": 1.5,           # وبحد أدنى 1.5$
    "near_max": 4.0,           # وبحد أعلى 4$
    "max_alerts_per_day": 24,
    "merge_usd": 0.6,          # مستويات متقاربة جدًا تُدمج برسالة وحدة
}


def _cfg(cfg: dict) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("live_watch") or {})}


def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


_LOCK = threading.RLock()     # الخيط اللحظي والدورة الرئيسية يكتبون نفس ملف الحالة


def _write(p: Path, obj) -> None:
    REPORTS.mkdir(exist_ok=True)
    tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, p)


def _f(x: float) -> str:
    return f"{x:.2f}"


_DF = {"m15": None}   # آخر شموع M15 من التحليل (للرسم مع التنبيهات اللحظية)


def _live_df(m1: pd.DataFrame | None) -> pd.DataFrame | None:
    """شموع M15 + الشمعة الحالية مبنية من شموع الدقيقة (حتى الصورة تكون لحظية)."""
    df = _DF["m15"]
    if df is None or m1 is None or m1.empty:
        return df
    start = m1.index[-1].floor("15min")
    cur = m1[m1.index >= start]
    if cur.empty:
        return df
    row = pd.DataFrame({"open": [float(cur.open.iloc[0])], "high": [float(cur.high.max())],
                        "low": [float(cur.low.min())], "close": [float(cur.close.iloc[-1])]}, index=[start])
    return pd.concat([df[df.index < start], row])


# ================================================================ 1. بناء قائمة المستويات (بعد كل تحليل)
def build(cfg: dict, out: dict, now: pd.Timestamp) -> str:
    """يجمع المستويات المهمة حول السعر ويحفظها حتى يراقبها الخيط اللحظي."""
    from agents.breaker import STATE as BRK
    from agents.session_watch import LEVELS_JSON
    r = (out.get("results") or [{}])[0]
    ctx = r.get("context") or {}
    price = float(ctx.get("price") or 0)
    brk = _read(BRK, {})
    atr = float(brk.get("atr") or 0) or 5.0
    items: list[dict] = []

    # قمم وقيعان الجلسات واليوم السابق اللي ما انسحبت
    for x in _read(LEVELS_JSON, {}).get("raw", []):
        if x.get("status") != "intact":
            continue
        up = x["side"] == "high"
        items.append({"id": f"lv_{x['side']}_{x['price']}", "kind": "level", "up": up, "price": float(x["price"]),
                      "label": x["label"]})

    # الدعوم والمقاومات التاريخية
    for x in ctx.get("sr_near") or []:
        lvl = float(x["level"])
        if not price or abs(lvl - price) < 0.05:
            continue
        up = lvl > price
        items.append({"id": f"sr_{lvl}", "kind": "level", "up": up, "price": lvl,
                      "label": f"{'مقاومة' if up else 'دعم'} تاريخي ({x.get('touches', '?')} لمسات)"})

    # البريكر النشط: بيعي فوق السعر (مقاومة) / شرائي تحت السعر (دعم)
    for b in brk.get("active", []):
        if "body_bot" not in b:
            continue
        sell = b["role"] == "sell"
        items.append({"id": f"bb_{b['id']}", "kind": "breaker", "up": sell,
                      "price": float(b["body_bot"] if sell else b["body_top"]),
                      "zone": f"{_f(b['body_bot'])}-{_f(b['body_top'])}", "role": b["role"],
                      "label": f"بريكر بلوك {'بيعي' if sell else 'شرائي'}"})

    # أوردر بلوك ما انكسر بعد: كسره = بريكر محتمل
    for o in brk.get("candidates", []):
        bull = o["dir"] == "bull"          # أوردر بلوك شرائي (دعم) ينكسر لتحت
        edge = float(o["bot"] if bull else o["top"])
        if price and ((bull and edge > price) or (not bull and edge < price)):
            continue                       # السعر أصلًا خلفه
        items.append({"id": f"ob_{o['id']}", "kind": "ob_break", "up": not bull, "price": edge,
                      "zone": f"{_f(o['body_bot'])}-{_f(o['body_top'])}", "dir": o["dir"],
                      "label": f"أوردر بلوك {'شرائي' if bull else 'بيعي'}"})

    prev = _read(LEVELS, None)
    _write(LEVELS, {"updated": f"{now:%Y-%m-%d %H:%M}", "price": price, "atr": round(atr, 2), "items": items})
    df = (out.get("data") or {}).get("entry")
    if df is not None:
        _DF["m15"] = df.iloc[-200:]
    return f"{len(items)} live levels" + levels_update(cfg, prev, items, price, now, df)


def _is_new(it: dict, prev_ids: set, now: pd.Timestamp) -> bool:
    if it["id"] in prev_ids:
        return False
    if it["kind"] == "level":          # قمة/قاع جلسة خلصت هسه (مو الدعوم التاريخية sr_)
        return it["id"].startswith("lv_")
    if it["kind"] == "ob_break":       # أوردر بلوك جديد تكوّن خلال آخر 3 ساعات
        try:
            t = pd.Timestamp(it["id"].split("_")[1], tz=BAGHDAD)
            return now - t <= pd.Timedelta(hours=3)
        except Exception:
            return False
    return False                       # الدعوم التاريخية والبريكر لها رسائلها الخاصة


def levels_update(cfg: dict, prev, items: list, price: float, now: pd.Timestamp, df) -> str:
    """رسالة عند تغيّر المستويات المهمة (مستوى جديد)، مع لوحة المستويات وصورة."""
    c = _cfg(cfg)
    if prev is None or not c.get("levels_updates", True) or not price:
        return ""
    prev_ids = {i["id"] for i in prev.get("items", [])}
    new = [i for i in items if _is_new(i, prev_ids, now)]
    if not new:
        return ""
    st = _read(STATE, {})
    today = f"{now:%Y-%m-%d}"
    if st.get("date") != today:
        st = {"date": today, "near": [], "hit": [], "n": 0}
    if st.get("upd", 0) >= c.get("max_level_updates", 10):
        return ""
    above = sorted([i for i in items if i["price"] > price], key=lambda i: i["price"])[:5]
    below = sorted([i for i in items if i["price"] < price], key=lambda i: -i["price"])[:5]
    nm = lambda i: f"{i['label']} {i.get('zone') or _f(i['price'])}"
    summ = "، ".join(nm(i) for i in new[:3])
    near = []
    if above:
        near.append(f"أقرب مستوى فوق {nm(above[0])} (بعد {above[0]['price'] - price:.1f}$)")
    if below:
        near.append(f"وأقرب مستوى تحت {nm(below[0])} (بعد {price - below[0]['price']:.1f}$)")
    from agents.simple_report import mt5_time
    from core.glossary import explain
    lines = [f"🗺 تحديث المستويات — الذهب {_f(price)} — {_hm(now)} بغداد ({mt5_time(cfg, now)} على MT5)",
             f"ظهر مستوى جديد: {summ}."]
    w = explain(new[0]["label"])
    if w:
        lines.append(w)
    lines += ["", "ماذا يعني؟ هذه أسعار مهمة قد يرتد السعر منها أو يخترقها. البوت سينبهك عند الاقتراب منها.",
              "، ".join(near) + ".", ""]
    if above:
        lines.append("فوق السعر (مقاومات محتملة):")
        lines += [f"- {nm(i)}" + (" (جديد)" if i in new else "") for i in above]
    if below:
        lines.append("تحت السعر (دعوم محتملة):")
        lines += [f"- {nm(i)}" + (" (جديد)" if i in new else "") for i in below]
    lines += ["", "ماذا أفعل الآن؟ لا شيء. هذه خريطة للمتابعة فقط، وليست إشارة دخول."]
    from agents.snap import snap
    n0 = new[0]
    hl = (n0["price"], n0["price"], "جديد") if not n0.get("zone") else \
        tuple(float(x) for x in n0["zone"].split("-")) + ("جديد",)
    if telegram_send(cfg, "\n".join(lines), snap(df, price, hl)):
        with _LOCK:                                   # نقرأ الحالة من جديد حتى ما نمسح تنبيهات الخيط اللحظي
            st2 = _read(STATE, {})
            if st2.get("date") != today:
                st2 = {"date": today, "near": st2.get("near", []), "hit": st2.get("hit", []), "n": 0,
                       "seen": st2.get("seen", {})}
            st2["upd"] = st2.get("upd", 0) + 1
            _write(STATE, st2)
        return f", levels update sent ({len(new)} new)"
    return ""


# ================================================================ 2. الرسائل
def _zone(it: dict) -> tuple[float, float]:
    if it.get("zone"):
        a, b = (float(x) for x in it["zone"].split("-"))
        return min(a, b), max(a, b)
    return it["price"], it["price"]


def _target_item(lo: float, hi: float, down: bool):
    items = _read(LEVELS, {}).get("items", [])
    if down:
        c = [i for i in items if i["price"] < lo - 1.0]
        return max(c, key=lambda i: i["price"]) if c else None
    c = [i for i in items if i["price"] > hi + 1.0]
    return min(c, key=lambda i: i["price"]) if c else None


def _target(lo: float, hi: float, down: bool) -> str:
    """أقرب مستوى مراقَب بالاتجاه المطلوب (بعد دولار على الأقل من المستوى الحالي)."""
    t = _target_item(lo, hi, down)
    return f"{t['label']} {_f(t['price'])}" if t else "أقرب سيولة لاحقة"


def _record(it: dict, hi: float, lo: float, now) -> None:
    """يسجل تنبيه «تحقق الآن» حتى نعرف لاحقاً أي احتمال تحقق ووصل هدفه."""
    try:
        from agents import scenarios
        zlo, zhi = _zone(it)
        if it["kind"] == "breaker":
            sell = it["role"] == "sell"
            d1, d2 = sell, not sell
        elif it["kind"] == "ob_break":
            bull = it["dir"] == "bull"
            d1, d2 = bull, not bull
        else:
            d1, d2 = it["up"], not it["up"]
        t1, t2 = _target_item(zlo, zhi, d1), _target_item(zlo, zhi, d2)
        scenarios.add(it, zlo, zhi, hi if it["up"] else lo, t1 and t1["price"], t2 and t2["price"], now)
    except Exception:
        pass


def _scenarios(it: dict, ext: float | None = None) -> list[str]:
    """الاحتمالان بعد إغلاق الشمعة (بالتساوي، بدون ترجيح) — بلغة مبسطة للمبتدئين."""
    lo, hi = _zone(it)
    if it["kind"] == "breaker":
        sell = it["role"] == "sell"
        edge = lo if sell else hi
        far = hi if sell else lo
        return [f"1) إذا أُغلقت الشمعة {'تحت' if sell else 'فوق'} {_f(edge)} ← المنطقة صمدت والسعر ارتد منها، "
                f"وقد {'ينزل' if sell else 'يصعد'} إلى {_target(lo, hi, sell)} ({'بيع' if sell else 'شراء'}). "
                f"تبطل الفكرة إذا {'صعد فوق' if sell else 'نزل تحت'} {_f(far)}",
                f"2) إذا أُغلقت {'فوق' if sell else 'تحت'} {_f(far)} بجسم كبير ← المنطقة انكسرت ولم تعد صالحة، "
                f"وقد {'يصعد' if sell else 'ينزل'} إلى {_target(lo, hi, not sell)} ({'شراء' if sell else 'بيع'})"]
    if it["kind"] == "ob_break":
        bull = it["dir"] == "bull"            # أوردر بلوك شرائي (دعم) تحت السعر
        edge = lo if bull else hi
        return [f"1) إذا أُغلقت الشمعة {'تحت' if bull else 'فوق'} {_f(edge)} بجسم كبير ← "
                f"{'الدعم' if bull else 'المقاومة'} انكسر، وقد {'ينزل' if bull else 'يصعد'} السعر إلى "
                f"{_target(lo, hi, bull)} ({'بيع' if bull else 'شراء'})",
                f"2) إذا ارتد السعر وأُغلقت الشمعة {'فوق' if bull else 'تحت'} المنطقة ← "
                f"{'الدعم' if bull else 'المقاومة'} صمد، وقد {'يصعد' if bull else 'ينزل'} إلى "
                f"{_target(lo, hi, not bull)} ({'شراء' if bull else 'بيع'})"]
    up = it["up"]
    lv = it["price"]
    inval = (f". تبطل الفكرة إذا {'صعد فوق' if up else 'نزل تحت'} {_f(ext)}" if ext is not None else "")
    return [f"1) إذا أُغلقت الشمعة {'تحت' if up else 'فوق'} {_f(lv)} ← غالباً كان فخاً "
            f"{'للمشترين' if up else 'للبائعين'} (سحب سيولة)، وقد {'ينزل' if up else 'يصعد'} السعر إلى "
            f"{_target(lv, lv, up)} ({'بيع' if up else 'شراء'}){inval}",
            f"2) إذا أُغلقت {'فوق' if up else 'تحت'} {_f(lv)} بجسم كبير ← اختراق حقيقي، وقد "
            f"{'يصعد' if up else 'ينزل'} إلى {_target(lv, lv, not up)} ({'شراء' if up else 'بيع'})"]


def _why(it: dict) -> str:
    from core.glossary import explain
    return explain(it["label"])


def _name(x: dict) -> str:
    return f"{x['label']} {x.get('zone') or _f(x['price'])}"


def _near_msg(ev: list[dict], price: float) -> str:
    it = ev[0]
    d = abs(it["price"] - price)
    names = "، ".join(_name(x) for x in ev)
    lines = [f"⏳ اقتراب — الذهب {_f(price)}",
             f"السعر يقترب من {names}، وباقي {d:.1f}$ تقريباً."]
    w = _why(it)
    if w:
        lines.append(w)
    lines += ["", "ماذا يعني؟ هذا مستوى مهم، وقد يتحرك السعر بقوة عنده.",
              "", "احتمالان عند الوصول وإغلاق شمعة 15 دقيقة:", *_scenarios(it),
              "", "ماذا أفعل الآن؟ لا شيء. هذا تنبيه مبكر فقط، انتظر الوصول ثم التأكيد."]
    return "\n".join(lines)


def _hit_msg(ev: list[dict], price: float, hi: float, lo: float) -> str:
    it = ev[0]
    names = "، ".join(_name(x) for x in ev)
    if it["kind"] == "breaker":
        head = f"⚡ السعر وصل إلى {names}"
    elif it["kind"] == "ob_break":
        head = f"⚡ السعر يختبر {names}"
    else:
        head = f"⚡ السعر {'تجاوز' if it['up'] else 'نزل تحت'} {names}"
    ext = hi if it["up"] else lo
    lines = [head, f"السعر الآن {_f(price)}، و{'أعلى' if it['up'] else 'أدنى'} سعر وصل إليه {_f(ext)}."]
    w = _why(it)
    if w:
        lines.append(w)
    lines += ["", "ماذا يعني؟ السعر لمس مستوى مهماً، ولم يتضح الاتجاه بعد.",
              "", "احتمالان بعد إغلاق شمعة 15 دقيقة:",
              *_scenarios(it, ext if it["kind"] == "level" else None),
              "", "ماذا أفعل الآن؟ لا شيء. انتظر إغلاق الشمعة وتنبيه التأكيد."]
    return "\n".join(lines)


def _group(ev: list[dict], merge: float) -> list[list[dict]]:
    ev = sorted(ev, key=lambda x: (x["kind"], x["up"], x["price"]))
    groups: list[list[dict]] = []
    for x in ev:
        g = groups[-1] if groups else None
        if g and g[0]["kind"] == x["kind"] and g[0]["up"] == x["up"] and abs(g[-1]["price"] - x["price"]) <= merge:
            g.append(x)
        else:
            groups.append([x])
    return groups


# ================================================================ 3. فحص واحد
def _hl(g: list[dict]):
    it = g[0]
    if it.get("zone"):
        a, b = (float(x) for x in it["zone"].split("-"))
        return (a, b, it["label"])
    return (it["price"], it["price"], it["label"])


def check(cfg: dict, price: float, hi: float, lo: float, now: pd.Timestamp, send: bool = True,
          df: pd.DataFrame | None = None) -> list[str]:
    c = _cfg(cfg)
    lv = _read(LEVELS, {})
    items = lv.get("items", [])
    if not items:
        return []
    near_d = min(c["near_max"], max(c["near_min"], c["near_atr"] * float(lv.get("atr") or 5)))
    today = f"{now:%Y-%m-%d}"
    with _LOCK:
        st = _read(STATE, {})
        # التنبيهات تنحفظ مع وقتها، ونتذكرها 6 ساعات حتى لو تغيّر اليوم (ما نعيد نفس التنبيه بعد نص الليل)
        seen = st.get("seen") or {}
        for k in st.get("hit", []):
            seen.setdefault(f"hit|{k}", f"{now:%Y-%m-%d %H:%M}")
        for k in st.get("near", []):
            seen.setdefault(f"near|{k}", f"{now:%Y-%m-%d %H:%M}")
        cutoff = f"{now - pd.Timedelta(hours=6):%Y-%m-%d %H:%M}"
        if st.get("date") != today:
            st = {"date": today, "n": 0, "upd": 0}
            seen = {k: v for k, v in seen.items() if v >= cutoff}
        hit_done = {k[4:] for k in seen if k.startswith("hit|")}
        near_done = {k[5:] for k in seen if k.startswith("near|")} | hit_done
        st.setdefault("n", 0)
        hits, nears = [], []
        for it in items:
            p, up = it["price"], it["up"]
            touched = (hi >= p) if up else (lo <= p)
            if touched:
                if it["id"] not in hit_done:
                    hits.append(it)
            elif abs(p - price) <= near_d and it["id"] not in near_done:
                nears.append(it)
        msgs = [(_hit_msg(g, price, hi, lo), _hl(g), g[0], g, "hit") for g in _group(hits, c["merge_usd"])]
        msgs += [(_near_msg(g, price), _hl(g), None, g, "near") for g in _group(nears, c["merge_usd"])]
        sent = []
        from agents.snap import snap
        from agents.simple_report import mt5_time
        stamp = f" — {_hm(now)} بغداد ({mt5_time(cfg, now)} على MT5)"
        stamp_t = f"{now:%Y-%m-%d %H:%M}"
        for m, hl, it, g, kind in msgs:
            if st["n"] >= c["max_alerts_per_day"]:
                break
            m = m.split("\n", 1)[0] + stamp + "\n" + m.split("\n", 1)[1]
            if not send or telegram_send(cfg, m, snap(df, price, hl)):
                st["n"] += 1
                sent.append(m)
                for x in g:                              # نعلّمها منتهية بس بعد ما انرسلت فعلاً
                    seen[f"{kind}|{x['id']}"] = stamp_t
                    if kind == "hit":
                        seen[f"near|{x['id']}"] = stamp_t
                if it is not None and send:
                    _record(it, hi, lo, now)
        st["seen"] = seen
        st["hit"] = sorted(k[4:] for k in seen if k.startswith("hit|"))
        st["near"] = sorted(k[5:] for k in seen if k.startswith("near|"))
        _write(STATE, st)
    return sent


# ================================================================ 4. الخيط اللحظي
def _in_hours(now: pd.Timestamp, hours) -> bool:
    a, b = hours
    hm = f"{now:%H:%M}"
    return a <= hm < b if a <= b else (hm >= a or hm < b)


def _near_any(price: float) -> float:
    """أقرب مسافة بالدولار بين السعر وأي مستوى مراقب."""
    items = _read(LEVELS, {}).get("items", [])
    return min((abs(i["price"] - price) for i in items), default=1e9)


def next_interval(c: dict, price: float | None, used: int, now_utc: pd.Timestamp) -> int:
    """سريع إذا السعر قريب من مستوى وميزانية اليوم تسمح، وإلا بطيء."""
    budget = c["daily_limit"] - c["main_reserve"] - c["safety"]
    mins_left = (now_utc.normalize() + pd.Timedelta(days=1) - now_utc).total_seconds() / 60
    # سقف صارم: نوزّع الطلبات الباقية على باقي اليوم حتى ما نتجاوز رصيد Twelve Data أبداً
    fit = int(mins_left * 60 / max(1, budget - used)) if used < budget else int(mins_left * 60) + 90
    if price is None:
        return max(c["slow_sec"], fit)
    lv = _read(LEVELS, {})
    zone = max(6.0, c["fast_zone_atr"] * float(lv.get("atr") or 5))
    if _near_any(price) > zone:
        return max(c["slow_sec"], fit)
    slow_needed = mins_left / (c["slow_sec"] / 60)   # الطلبات اللي يحتاجها الفحص البطيء لباقي اليوم
    return c["fast_sec"] if used + 1 + slow_needed < budget else max(c["slow_sec"], fit)


USAGE = REPORTS / "live_watch_usage.json"


def _usage_load():
    d = _read(USAGE, {})
    today = pd.Timestamp.now(tz="UTC").date()
    return (today, int(d.get("used", 0))) if d.get("day") == f"{today}" else (today, 0)


def _usage_save(day, used: int) -> None:
    try:
        _write(USAGE, {"day": f"{day}", "used": int(used)})
    except Exception:
        pass


def _m5_align(wait: int, now_utc: pd.Timestamp, used: int, c: dict) -> int:
    """وقت لندن ونيويورك (14:00–21:00 بغداد) أو دقائق الماكرو: نفحص بعد إغلاق كل شمعة 5 دقائق بـ 15 ثانية."""
    try:
        from core.ote import in_macro
        b = now_utc.tz_convert(BAGHDAD)
        active = 14 <= b.hour < 21 or in_macro(b, b + pd.Timedelta(minutes=10)) is not None
        if not active or wait > 300 or used >= c["daily_limit"] - c["main_reserve"] - c["safety"]:
            return wait     # الرصيد ضيّق: لا نسرّع
        nxt = now_utc.floor("5min") + pd.Timedelta(minutes=5, seconds=15)
        return max(20, min(wait, int((nxt - now_utc).total_seconds())))
    except Exception:
        return wait


def loop(cfg: dict) -> None:
    c = _cfg(cfg)
    sym, key = cfg["data"]["symbol"], str(cfg["data"].get("twelvedata_api_key", "")).strip()
    price, last_bar = None, None
    day, used = _usage_load()    # عدّاد طلبات اليوم محفوظ بملف (حتى ما يتصفّر إذا انعاد تشغيل البوت)
    while True:
        now_utc = pd.Timestamp.now(tz="UTC")
        if now_utc.date() != day:
            day, used = now_utc.date(), 0
            _usage_save(day, used)
        else:
            fd, fu = _usage_load()             # مكتشف الأنماط يضيف طلباته لنفس الملف: ناخذ الأكبر
            if fd == day and fu > used:
                used = fu
        wait = next_interval(c, price, used, now_utc)
        wait = _m5_align(wait, now_utc, used, c)
        time.sleep(wait)
        now = pd.Timestamp.now(tz=BAGHDAD)
        if is_market_closed(now) or not _in_hours(now, c["hours"]) or not LEVELS.exists():
            price, last_bar = None, None
            continue
        try:
            n = max(int(wait // 60) + 3, 360)          # نفس الكلفة (طلب واحد)، ونبني منها شموع 5 دقائق لـ CISD
            m1 = fetch_twelvedata(sym, "M1", n, key)
            used += 1
            fd, fu = _usage_load()          # طلبات انضافت للملف من برّه (تنزيل تاريخ مثلاً) والخيط نايم: لا نضيّعها
            if fd == day and fu >= used:
                used = fu + 1
            _usage_save(day, used)
            new = m1 if last_bar is None else m1[m1.index >= last_bar]
            if new.empty:
                new = m1.iloc[-1:]
            price = float(m1.close.iloc[-1])
            try:
                from core.rules_report import set_price
                set_price(price)
            except Exception:
                pass
            last_bar = m1.index[-1]                    # الشمعة الحالية (غير المكتملة) تنعاد بالفحص الجاي
            sent = check(cfg, price, float(new.high.max()), float(new.low.min()), now, df=_live_df(m1))
            if sent:
                print(f"[{now:%H:%M}] live watch: {len(sent)} alerts sent (requests today {used})", flush=True)
            try:
                from agents import cisd
                cs = cisd.run(cfg, m1, now, _DF["m15"])
                if cs:
                    print(f"[{now:%H:%M}] cisd: {len(cs)} messages sent", flush=True)
            except Exception as ex:
                print(f"[{now:%H:%M}] cisd error: {type(ex).__name__}: {str(ex)[:100]}", flush=True)
        except Exception as ex:
            print(f"[{now:%H:%M}] live watch error: {type(ex).__name__}: {str(ex)[:100]}", flush=True)
            if "429" in str(ex) or "API credits" in str(ex):
                # خلص رصيد اليوم: لا نكرر الطلب كل دقيقة، ننام لحد تصفير الرصيد (00:00 UTC = 3 الفجر بغداد)
                used = c["daily_limit"]
                _usage_save(day, used)
                reset = pd.Timestamp.now(tz="UTC").normalize() + pd.Timedelta(days=1, minutes=1)
                time.sleep(max(60, (reset - pd.Timestamp.now(tz="UTC")).total_seconds()))


def start_thread(cfg: dict) -> bool:
    c = _cfg(cfg)
    if not c["enabled"] or cfg["data"].get("source") != "twelvedata":
        return False
    threading.Thread(target=loop, args=(cfg,), daemon=True, name="live_watch").start()
    print(f"Live watch: 24h, every {c['slow_sec']}s (far) / {c['fast_sec']}s (near a level)", flush=True)
    return True
