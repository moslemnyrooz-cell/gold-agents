"""
مراقب قمم وقيعان الجلسات + قاعدتين من استراتيجيتك:

  الجلسات (بتوقيت بغداد — ثابت لأن بغداد ما تغيّر ساعتها، وتنعدّل من config: session_watch.sessions)
      CBDR    02:00 - 08:00
      آسيا    09:00 - 12:00
      لندن    14:00 - 17:00
      نيويورك 17:00 - 19:00
  + قمة وقاع اليوم السابق (PDH / PDL)

  1) تنبيه فوري: إذا السعر عبر قمة أو قاع أي جلسة خلصت (أو اليوم السابق) → رسالة «سحب سيولة».
  2) قاعدة Judas Swing: سحب قمة/قاع CBDR أو آسيا ببداية لندن، ثم شمعة دافعة بالعكس تكسر الهيكل (MSS).
  3) قاعدة سحب سيولة الجلسات/الأيام + تفاعل OB/FVG: بعد السحب السعر يحترم أوردر بلوك بكر أو FVG
     ما انختبرت قرب المستوى، ثم يرتد بعنف ويكسر الهيكل.
  → إذا اكتمل التأكيد (شمعة دافعة + كسر هيكل) توصل رسالة «✅ تأكيد» مع فكرة دخول ووقف وهدف.

كل شي هنا حسابات ثابتة على الشموع المغلقة فقط (بدون ذكاء اصطناعي = بدون كلفة).
"""
from __future__ import annotations

from core.timefmt import hm as _hm

import json
from pathlib import Path

import pandas as pd

from core import ict
from core.notify import telegram_send
from core.sessions import BAGHDAD, NEW_YORK

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
STATE = REPORTS / "session_watch.json"
LEVELS_JSON = REPORTS / "session_levels.json"

DEFAULT_SESSIONS = {"cbdr": ["02:00", "08:00"], "asia": ["09:00", "12:00"],
                    "london": ["14:00", "17:00"], "ny": ["17:00", "19:00"]}
NAME_AR = {"cbdr": "CBDR", "asia": "آسيا", "london": "لندن", "ny": "نيويورك", "pd": "اليوم السابق"}
DEFAULTS = {
    "enabled": True,
    "alerts": True,
    "judas_hours": 2,          # «بداية لندن» = أول ساعتين من جلسة لندن
    "confirm_within": 8,       # التأكيد لازم يجي خلال 8 شموع (ساعتين على M15)
    "disp_body_atr": 1.0,      # الشمعة الدافعة: جسم ≥ 1 × ATR
    "disp_min_body_ratio": 0.55,
    "zone_lookback": 120,      # ندور على OB/FVG بكر خلال آخر 120 شمعة قبل السحب (30 ساعة)
    "zone_near_atr": 1.0,      # المنطقة لازم تكون قريبة من المستوى المسحوب (≤ 1 × ATR)
    "narrow_range_ratio": 0.5, # رينج آسيا/CBDR «ضيق» إذا أقل من نص معدل مدى اليوم
    "max_alerts_per_day": 14,
    "recent_hours": 2,         # لا ننبه على سحب أقدم من ساعتين (مثلًا بعد إعادة تشغيل)
}


def _cfg(cfg: dict) -> dict:
    sw = cfg.get("session_watch") or {}
    out = {**DEFAULTS, **{k: v for k, v in sw.items() if k != "sessions"}}
    out["sessions"] = {**DEFAULT_SESSIONS, **(sw.get("sessions") or {})}
    return out


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(st: dict) -> None:
    REPORTS.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _at(day: pd.Timestamp, hm: str) -> pd.Timestamp:
    h, m = hm.split(":")
    return day + pd.Timedelta(hours=int(h), minutes=int(m))


def _f(x: float) -> str:
    return f"{x:.2f}"


# ================================================================ 1. قمم وقيعان الجلسات
def _atomic_write(p, text: str, encoding: str = "utf-8") -> None:
    import os
    import threading
    tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, p)


def closed_bars(df: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """نشيل الشمعة اللي بعدها ما سكّرت."""
    if len(df) < 2:
        return df
    delta = pd.Series(df.index[-20:]).diff().dropna().median()   # طول الشمعة (فجوة الويكند ما تأثر)
    return df[df.index + delta <= now]


def session_ranges(df: pd.DataFrame, now: pd.Timestamp, sessions: dict, days: int = 2) -> list[dict]:
    """قمة وقاع كل جلسة لآخر يومين تداول فيهم شموع (يعني الإثنين يشوف جلسات الجمعة)، مع حالة: خلصت لو بعدها شغالة."""
    if df.empty:
        return []
    delta = (pd.Series(df.index).diff().dropna().mode().iloc[0] if len(df) > 2 else pd.Timedelta("15min"))
    dates = sorted(set(df.index[df.index >= now - pd.Timedelta(days=6)].normalize()))
    out = []
    for day in dates[-(days + 1):]:
        for name, (a, b) in sessions.items():
            s, e = _at(day, a), _at(day, b)
            if e <= s:
                e += pd.Timedelta(days=1)
            seg = df[(df.index >= s) & (df.index < e)]
            if seg.empty:
                continue
            out.append({
                "key": f"{day:%Y-%m-%d}_{name}", "name": name, "date": f"{day:%Y-%m-%d}",
                "start": s, "end": e, "complete": bool(seg.index[-1] + delta >= e and now >= e),
                "high": float(seg.high.max()), "low": float(seg.low.min()),
                "high_time": seg.high.idxmax(), "low_time": seg.low.idxmin(),
                "end_i": int(df.index.get_loc(seg.index[-1])),
            })
    return out


def previous_day(df: pd.DataFrame, now: pd.Timestamp) -> dict | None:
    """اليوم السابق = آخر يوم تداول كامل (اليوم يبدي 17:00 نيويورك = أول ما يفتح السوق بالليل ببغداد)."""
    key = (df.index.tz_convert(NEW_YORK) + pd.Timedelta(hours=7)).date
    days = list(df.groupby(key))
    today_key = (now.tz_convert(NEW_YORK) + pd.Timedelta(hours=7)).date()
    if days and days[-1][0] != today_key:  # يوم جديد بدا وبعد ما وصلت شموعه (مثلًا فتح الإثنين)
        d, g = days[-1]
    elif len(days) >= 2:
        d, g = days[-2]
    else:
        return None
    return {"key": f"{d}_pd", "name": "pd", "date": str(d), "start": g.index[0], "end": g.index[-1],
            "complete": True, "high": float(g.high.max()), "low": float(g.low.min()),
            "high_time": g.high.idxmax(), "low_time": g.low.idxmin(),
            "end_i": int(df.index.get_loc(g.index[-1]))}


def avg_day_range(df: pd.DataFrame, n: int = 10) -> float:
    key = (df.index.tz_convert(NEW_YORK) + pd.Timedelta(hours=7)).date
    rng = df.groupby(key).apply(lambda g: g.high.max() - g.low.min())
    return float(rng.iloc[-n - 1:-1].mean()) if len(rng) > 1 else float(rng.mean())


def _label(r: dict, side: str, today: str) -> str:
    if r["name"] == "pd":
        return "قمة اليوم السابق" if side == "high" else "قاع اليوم السابق"
    yday = f"{pd.Timestamp(today) - pd.Timedelta(days=1):%Y-%m-%d}"
    days_ar = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    when = ("" if r["date"] == today else " (أمس)" if r["date"] == yday
            else f" ({days_ar[pd.Timestamp(r['date']).weekday()]})")
    return f"{'قمة' if side == 'high' else 'قاع'} {NAME_AR[r['name']]}{when}"


def build_levels(df: pd.DataFrame, now: pd.Timestamp, c: dict) -> tuple[list[dict], list[dict]]:
    """يرجع (ranges, levels). المستوى = قمة أو قاع جلسة خلصت، مع حالته: سليم أو انسحب ومتى."""
    ranges = session_ranges(df, now, c["sessions"])
    done_dates = sorted({r["date"] for r in ranges if r["complete"]})[-2:]
    ranges = [r for r in ranges if r["date"] in done_dates or not r["complete"]]
    pdr = previous_day(df, now)
    today = f"{now.tz_convert(BAGHDAD):%Y-%m-%d}"
    h, l, cl = df.high.values, df.low.values, df.close.values
    levels = []
    for r in ranges + ([pdr] if pdr else []):
        if not r["complete"]:
            continue
        for side in ("high", "low"):
            price = r[side]
            lv = {"id": f"{r['key']}_{side}", "session": r["name"], "date": r["date"], "side": side,
                  "price": round(price, 2), "label": _label(r, side, today), "end_i": r["end_i"],
                  "born": r["end"],
                  "status": "intact", "swept_i": None}
            for k in range(r["end_i"] + 1, len(df)):
                if (side == "high" and h[k] > price) or (side == "low" and l[k] < price):
                    lv.update(status="swept", swept_i=k, swept_time=df.index[k],
                              extreme=float(h[k] if side == "high" else l[k]),
                              closed_beyond=bool(cl[k] > price if side == "high" else cl[k] < price))
                    break
            levels.append(lv)
    return ranges, levels


# ================================================================ 2. مناطق بكر (OB / FVG) قرب المستوى
def virgin_zones(df: pd.DataFrame, j: int, trade: str, level: float, extreme: float, a: float, c: dict) -> list[dict]:
    """
    FVG أو أوردر بلوك تكوّن «قبل» السحب بنفس اتجاه الصفقة، وما انختبر لحد السحب، وقريب من المستوى.
    للبيع (سحب قمة): منطقة هابطة فوق/حول المستوى. للشراء (سحب قاع): منطقة صاعدة تحت/حول المستوى.
    """
    d = "bear" if trade == "sell" else "bull"
    lo_i = max(1, j - c["zone_lookback"])
    near = c["zone_near_atr"] * a
    h, l, o, cl = df.high.values, df.low.values, df.open.values, df.close.values
    zones = []
    for g in ict.find_fvgs(df, lo_i, j - 1, 0.15 * a):
        if g.direction != d or g.i + 2 > j - 1:
            continue
        seg_h, seg_l = h[g.i + 2:j], l[g.i + 2:j]
        tested = (len(seg_h) and seg_h.max() >= g.bottom) if d == "bear" else (len(seg_l) and seg_l.min() <= g.top)
        if not tested:
            zones.append({"kind": "FVG", "top": g.top, "bottom": g.bottom, "time": g.time, "i": g.i})
    seen = set()
    for k in range(lo_i, j - 1):
        body = cl[k] - o[k]
        rng = max(h[k] - l[k], 1e-9)
        impulsive = abs(body) >= c["disp_body_atr"] * a and abs(body) / rng >= c["disp_min_body_ratio"]
        if not impulsive or (d == "bear") != (body < 0):
            continue
        ob = ict.find_order_block(df, k, d)
        if not ob or ob["i"] in seen:
            continue
        seen.add(ob["i"])
        after_h, after_l = h[k + 1:j], l[k + 1:j]
        tested = (len(after_h) and after_h.max() >= ob["bottom"]) if d == "bear" else \
                 (len(after_l) and after_l.min() <= ob["top"])
        if not tested:
            zones.append({"kind": "OB", "top": ob["top"], "bottom": ob["bottom"], "time": ob["time"], "i": ob["i"]})
    out = []
    for z in zones:
        if trade == "sell":
            ok = z["bottom"] <= extreme + 0.3 * a and z["top"] >= level - near
        else:
            ok = z["top"] >= extreme - 0.3 * a and z["bottom"] <= level + near
        if ok:
            z["dist"] = abs((z["top"] + z["bottom"]) / 2 - level)
            out.append(z)
    out.sort(key=lambda z: z["dist"])
    return out[:2]


def _base_level(df: pd.DataFrame, minors: list, j: int, trade: str, a: float) -> float:
    """الهيكل اللي لازم ينكسر (MSS): آخر قاع داخلي قبل السحب (للبيع) أو آخر قمة داخلية (للشراء).
    إذا بعيد كلش (حركة سحب عنيفة) نستخدم بداية شمعة السحب نفسها."""
    kind = "low" if trade == "sell" else "high"
    ms = [s for s in minors if s.kind == kind and s.confirmed_at <= j and s.i >= j - 20]
    if ms:
        base = float(ms[-1].price)
    else:
        seg = df.iloc[max(0, j - 10):j]
        base = float(seg.low.min() if trade == "sell" else seg.high.max())
    ext = float(df.high.values[j] if trade == "sell" else df.low.values[j])
    if abs(ext - base) > 3 * a:
        base = float(df.low.values[j]) if trade == "sell" else float(df.high.values[j])
    return base


# ================================================================ 3. الرسائل
def sweep_message(group: list[dict], df: pd.DataFrame, info: dict) -> str:
    from core.glossary import explain
    lv = group[0]
    trade = "sell" if lv["side"] == "high" else "buy"
    k = lv["swept_i"]
    names = " + ".join(x["label"] for x in group)
    ext = info["extreme"]
    excess = abs(ext - lv["price"])
    strong = lv["closed_beyond"] and excess > info.get("atr", 1e9)
    up = lv["side"] == "high"
    if strong:
        kind = f"الشمعة أُغلقت بعيداً {'فوق' if up else 'تحت'} المستوى، وقد يكون اختراقاً حقيقياً وليس فخاً"
    elif lv["closed_beyond"]:
        kind = f"الشمعة أُغلقت {'فوق' if up else 'تحت'} المستوى، وننتظر هل يعود السعر"
    else:
        kind = "السعر تجاوز المستوى بذيل الشمعة فقط ثم عاد، وهذا يشير إلى فخ محتمل"
    trade_ar = "بيع" if trade == "sell" else "شراء"
    lines = [f"🎯 سحب سيولة: {names} ({_f(lv['price'])}) — {_hm(df.index[k])}"]
    w = explain(lv["label"])
    if w:
        lines.append(w)
    lines += ["(سحب سيولة = السعر يتجاوز قمة أو قاعاً ليضرب أوامر الوقف ثم يعود)",
              "", f"ماذا حدث؟ {kind}."]
    try:        # قوة المنطقة من تاريخ سنتين: شكل التفاعل، رقم اللمسة، الجلسة
        from core import zone_strength as zs
        t = df.index[k]
        z = zs.describe({"grp": "liq", "react": "close" if lv["closed_beyond"] else "sweep",
                         "session": zs.session_of(t.hour),
                         "touch": zs.touch_count(df, lv["price"], lv["side"], lv.get("born"), t)})
        if z:
            lines += [""] + zs.lines(z)
    except Exception:
        pass
    lines += [
              "", f"ماذا أفعل الآن؟ لا دخول بعد. ننتظر CISD على فريم 5 دقائق: شمعة {'هابطة' if trade == 'sell' else 'صاعدة'} "
                  f"تُغلق بجسمها {'تحت' if trade == 'sell' else 'فوق'} بداية آخر حركة {'صاعدة' if trade == 'sell' else 'هابطة'}، "
                  f"ثم رجوع السعر لفجوة FVG. عندها يصلك تأكيد ال{trade_ar}."]
    extra = []
    if info.get("judas"):
        extra.append("نمط Judas Swing محتمل (حركة خادعة في بداية لندن ثم انعكاس)"
                     + (" ونطاق آسيا كان ضيقاً" if info.get("narrow") else ""))
    for z in info.get("zones", [])[:1]:
        extra.append(f"{'أوردر بلوك' if z['kind'] == 'OB' else 'فجوة FVG'} لم يُختبر بعد عند "
                     f"{_f(z['bottom'])}-{_f(z['top'])}، وقد يرتد السعر منه")
    if extra:
        lines.append("ملاحظة: " + "؛ ".join(extra) + ".")
    return "\n".join(lines)


def confirm_message(p: dict, disp, df: pd.DataFrame, plan: dict | None, reacted: dict | None, disp_zone: dict | None,
                    block: str | None = None, ote: dict | None = None, macro=None) -> str:
    from core.glossary import trade_lines
    trade = p["trade"]
    trade_ar = "بيع" if trade == "sell" else "شراء"
    rule = ("Judas Swing" if p.get("judas") else
            ("تفاعل مع " + ("أوردر بلوك" if reacted["kind"] == "OB" else "FVG")) if reacted else "كسر هيكل")
    lines = [(f"👀 نمط {trade_ar} — {rule} (للمتابعة فقط)" if block else f"✅ تأكيد {trade_ar} — {rule}"),
             f"ماذا حدث؟ السعر سحب {p['names']} (ضرب أوامر الوقف)، ثم جاءت شمعة قوية بالعكس "
             f"وكسرت {_f(disp.broke_level)} الساعة {_hm(disp.time)}. هذا يعني أن الحركة السابقة كانت فخاً "
             f"وأن السعر قد {'ينزل' if trade == 'sell' else 'يصعد'} الآن."]
    if ote and ote.get("zone"):
        lines.append(f"فيبوناتشي OTE: المنطقة {ote['zone'][0]}-{ote['zone'][1]}"
                     + (f"، و0.705 ({ote['entry']}) يطابق {ote['match']}" if ote.get("match") else "")
                     + (f" · ضمن ماكرو {_hm(macro[0])}-{_hm(macro[1])}" if macro else ""))
        lines.append("(OTE = منطقة الدخول المثالية بين 0.62 و0.79 من الحركة القوية؛ "
                     "الماكرو = دقائق محددة تتحرك بيها الخوارزمية بقوة)")
    if block:
        lines += ["", f"⛔ لا دخول: {block}.", "هذا تنبيه للمتابعة والتعلم فقط، وليس توصية."]
    if plan:
        tp = plan["targets"][0]
        lines += [""] + trade_lines(trade, plan["entry"], plan["sl"], tp["price"], tp["rr"],
                                    plan["size"]["lot"] if plan["size"]["lot"] > 0 else None)
        if not plan["rr_ok"]:
            lines.append(f"⚠️ الربح المتوقع أقل من {plan['min_rr']} أضعاف المخاطرة، والأفضل ترك هذه الصفقة.")
    try:
        from agents.bias import alignment, load as load_bias
        al = alignment(trade, load_bias())
        if al:
            lines.append(al)
    except Exception:
        pass
    if plan:
        lines += ["", "مهم: ضع وقف الخسارة دائماً، والقرار لك."]
    return "\n".join(lines)


def run(cfg: dict, df: pd.DataFrame | None, now: pd.Timestamp | None = None, send: bool = True) -> str:
    c = _cfg(cfg)
    if not c["enabled"] or df is None or len(df) < 50:
        return "off"
    now = (now or pd.Timestamp.now(tz=BAGHDAD)).tz_convert(BAGHDAD)
    df = closed_bars(df, now)
    ranges, levels = build_levels(df, now, c)
    A = ict.atr(df)
    minors = ict.find_swings(df, 2, 2)
    today = f"{now:%Y-%m-%d}"
    st = _load()
    first_run = "alerted" not in st
    alerted = set(st.get("alerted", []))
    pending = st.get("pending", [])
    count = st.get("count", {}) if st.get("count", {}).get("date") == today else {"date": today, "n": 0}
    msgs = []

    # --- متابعة التأكيد (الضربة الحقيقية: شمعة دافعة + كسر هيكل)
    still, confirms = [], {}
    done = set(st.get("confirmed", []))
    for p in pending:
        t = pd.Timestamp(p["sweep_time"])
        if t not in df.index:
            continue
        j = int(df.index.get_loc(t))
        trade = p["trade"]
        sl_side = df.high.values[j:] if trade == "sell" else df.low.values[j:]
        extreme = float(sl_side.max() if trade == "sell" else sl_side.min())
        disp = ict.find_displacement(df, j, trade, A, p["base"], c["confirm_within"], c["disp_body_atr"],
                                     c["disp_min_body_ratio"], len(df))
        if disp is None:
            if len(df) - 1 - j < c["confirm_within"]:
                still.append(p)
            continue  # انتهى الوقت بدون تأكيد → نشيلها بهدوء
        extreme = float(df.high.values[j:disp.end + 1].max() if trade == "sell" else df.low.values[j:disp.end + 1].min())
        reacted = None
        for z in p["zones"]:
            seg = df.iloc[j:disp.end + 1]
            if (trade == "sell" and seg.high.max() >= z["bottom"]) or (trade == "buy" and seg.low.min() <= z["top"]):
                reacted = z
                break
        d = "bear" if trade == "sell" else "bull"
        fv = [g for g in ict.find_fvgs(df, j, disp.end + 1, 0.15 * float(A.iloc[disp.end])) if g.direction == d]
        ob = ict.find_order_block(df, disp.start, d)
        disp_zone = ({"kind": "FVG", "top": fv[0].top, "bottom": fv[0].bottom} if fv else
                     {"kind": "OB", "top": ob["top"], "bottom": ob["bottom"]} if ob else None)
        entry = ((disp_zone["top"] + disp_zone["bottom"]) / 2 if disp_zone else float(df.close.values[disp.end]))
        # قواعدك الإلزامية: OTE على موجة الإزاحة (0.705 يطابق OB/FVG/ذيل 4 ساعات) + دقائق الماكرو
        from core.data import resample
        from core.ote import h4_wicks, in_macro, ote_check
        seg_hi = float(df.high.values[j:disp.end + 1].max())
        seg_lo = float(df.low.values[j:disp.end + 1].min())
        zl = [(g.bottom, g.top, "FVG") for g in fv] + ([(ob["bottom"], ob["top"], "أوردر بلوك")] if ob else [])
        try:
            zl += h4_wicks(resample(df, "H4"), trade, df.index[j])
        except Exception:
            pass
        ote = ote_check(trade, seg_hi, seg_lo, zl, tol=0.1 * float(A.iloc[disp.end]))
        delta15 = pd.Timedelta(minutes=15)
        macro = next((w for k in [j] + list(range(disp.start, disp.end + 1))
                      for w in [in_macro(df.index[k], df.index[k] + delta15)] if w), None)
        block = None
        if not ote["ok"]:
            block = f"شرط OTE غير متحقق: {ote['why']}"
        elif macro is None:
            block = "الحركة صارت خارج دقائق الماكرو"
        else:
            entry = ote["entry"]
        tside = "low" if trade == "sell" else "high"
        targets = [(x["label"], x["price"]) for x in levels if x["side"] == tside and x["status"] == "intact"]
        plan = None
        try:
            from core.risk import build_trade_plan
            spread = (cfg.get("risk") or {}).get("assumed_spread", 0.3)
            plan = None if block else build_trade_plan(trade, entry, extreme, 1.0 + spread, targets, cfg["risk"])
        except Exception:
            plan = None
        key = f"{trade}_{disp.time}"
        if key in done:
            continue  # نفس الشمعة الدافعة أكدت سحب ثاني قبل
        if key in confirms:  # سحبين (مثلًا قاع CBDR وقاع آسيا) أكدتهم نفس الشمعة → رسالة وحدة
            c0 = confirms[key]
            c0["p"]["names"] += " + " + p["names"]
            c0["p"]["judas"] = c0["p"]["judas"] or p["judas"]
            c0["reacted"] = c0["reacted"] or reacted
            continue
        confirms[key] = {"p": dict(p), "disp": disp, "plan": plan, "reacted": reacted, "zone": disp_zone,
                         "block": block, "ote": ote, "macro": macro}
    conf_idx, hls = {}, {}
    legacy = (cfg.get("strategy") or {}).get("legacy_7step", False)
    for key, x in confirms.items():
        if not legacy:
            done.add(key)   # التأكيد القديم مؤرشف؛ الدخول الآن من نموذج CISD (agents/cisd.py)
            continue
        msgs.append(confirm_message(x["p"], x["disp"], df, x["plan"], x["reacted"], x["zone"],
                                    x.get("block"), x.get("ote"), x.get("macro")))
        if x["plan"] and not first_run:
            from agents import outcomes
            pl = x["plan"]
            outcomes.add("confirm", x["p"]["trade"], pl["entry"], pl["sl"], pl["targets"][0]["price"],
                         df.index[-1], x["p"]["names"])
        conf_idx[x["p"]["trade"]] = len(msgs) - 1
        z = x["zone"]
        hls[len(msgs) - 1] = ((z["bottom"], z["top"], "منطقة الدخول") if z else
                              (x["plan"]["entry"], x["plan"]["entry"], "الدخول") if x["plan"] else None)
        done.add(key)
    pending = still
    disp_bars = {(x["p"]["trade"], i) for x in confirms.values() for i in range(x["disp"].start, x["disp"].end + 1)}

    # --- السحوبات الجديدة (نجمع المستويات اللي انسحبت بنفس الشمعة بنفس الجهة برسالة وحدة)
    groups: dict = {}
    for lv in levels:
        if lv["status"] != "swept" or lv["id"] in alerted:
            continue
        alerted.add(lv["id"])
        if first_run or now - lv["swept_time"] > pd.Timedelta(hours=c["recent_hours"]):
            continue  # أول تشغيل أو سحب قديم: نسجله بس بدون رسالة
        groups.setdefault((lv["side"], lv["swept_i"]), []).append(lv)

    for (side, k), grp in sorted(groups.items(), key=lambda x: x[0][1]):
        trade = "sell" if side == "high" else "buy"
        a = float(A.iloc[k])
        if ("buy" if trade == "sell" else "sell", k) in disp_bars and ("buy" if trade == "sell" else "sell") in conf_idx:
            # نفس الشمعة الدافعة اللي أكدت الفكرة المعاكسة → هذا استمرار للحركة، مو سحب جديد
            i0 = conf_idx["buy" if trade == "sell" else "sell"]
            parts = msgs[i0].rsplit("\n", 1)
            msgs[i0] = parts[0] + (f"\nالشمعة نفسها عبرت {' + '.join(x['label'] for x in grp)} ({_f(grp[0]['price'])})؛ "
                         f"هذا استمرار للحركة وليس فخًا جديدًا.") + "\n" + parts[1]
            continue
        lv = max(grp, key=lambda x: x["price"]) if side == "low" else min(grp, key=lambda x: x["price"])
        grp.sort(key=lambda x: x["session"] != lv["session"])
        ext = float(df.high.values[k] if side == "high" else df.low.values[k])
        lon_s = _at(now.normalize(), c["sessions"]["london"][0])
        judas = (any(x["session"] in ("cbdr", "asia") and x["date"] == today for x in grp)
                 and lon_s <= df.index[k] < lon_s + pd.Timedelta(hours=c["judas_hours"]))
        narrow = False
        if judas:
            r = next((r for r in ranges if r["date"] == today and r["name"] in [x["session"] for x in grp]), None)
            if r:
                narrow = (r["high"] - r["low"]) <= c["narrow_range_ratio"] * avg_day_range(df)
        zones = virgin_zones(df, k, trade, lv["price"], ext, a, c)
        base = _base_level(df, minors, k, trade, a)
        info = {"extreme": ext, "judas": judas, "narrow": narrow, "zones": zones, "base": base, "atr": a}
        msgs.append(sweep_message(grp, df, info))
        hls[len(msgs) - 1] = (lv["price"], lv["price"], lv["label"])
        pending.append({"id": grp[0]["id"], "names": " + ".join(x["label"] for x in grp), "trade": trade,
                        "level": lv["price"], "sweep_time": str(df.index[k]), "judas": judas,
                        "zones": [{kk: (str(vv) if kk == "time" else vv) for kk, vv in z.items()} for z in zones],
                        "base": base})

    # --- حفظ المستويات (للخطة والبوت واللوحة)
    REPORTS.mkdir(exist_ok=True)
    _atomic_write(LEVELS_JSON, json.dumps({
        "updated": f"{now:%Y-%m-%d %H:%M}",
        "sessions_baghdad": {k: f"{v[0]}-{v[1]}" for k, v in c["sessions"].items()},
        "raw": [{"label": x["label"], "price": x["price"], "side": x["side"], "status": x["status"],
                 "born": str(x.get("born") or "")} for x in levels],
        "levels": [{"label": x["label"], "price": x["price"],
                    "status": "لم يُسحب" if x["status"] == "intact" else
                              f"سُحب الساعة {_hm(x['swept_time'])}"
                              + ("" if f"{x['swept_time']:%Y-%m-%d}" == today else f" ({x['swept_time']:%m-%d})")} for x in levels],
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    sent = 0
    if send and c["alerts"]:
        from agents.snap import snap
        price = float(df.close.iloc[-1])
        for i, m in enumerate(msgs):
            if count["n"] >= c["max_alerts_per_day"]:
                break
            if telegram_send(cfg, m, snap(df, price, hls.get(i))):
                count["n"] += 1
                sent += 1
    keep = {lv["id"] for lv in levels}
    st = {"alerted": sorted(a for a in alerted if a in keep or a.split("_")[0] >= f"{now - pd.Timedelta(days=3):%Y-%m-%d}"),
          "pending": pending, "count": count, "confirmed": sorted(done)[-30:]}
    _save(st)
    if send:
        return f"{len(levels)} levels, {sent} alerts sent" if sent else f"{len(levels)} levels, no new sweep"
    return "\n\n".join(msgs) if msgs else f"{len(levels)} levels, no new sweep"


def levels_text() -> str:
    """نص قصير لقمم وقيعان الجلسات (للبوت والخطة)."""
    try:
        j = json.loads(LEVELS_JSON.read_text(encoding="utf-8"))
    except Exception:
        return ""
    return "\n".join(f"- {x['label']}: {x['price']} — {x['status']}" for x in j["levels"])
