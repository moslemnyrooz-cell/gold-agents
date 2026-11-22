"""
موديل الدخول المعتمد (قواعدك من 9 نوفمبر 2026) — CISD على فريم 5 دقائق.

الخطوات:
  1) المكان أولاً: السعر يتفاعل مع منطقة اهتمام رئيسية:
       - سحب قمة/قاع جلسة (CBDR / آسيا / لندن / نيويورك) أو اليوم السابق
       - أو دخول ذيل شمعة 4 ساعات (لحد منتصف الذيل 50% أو أعمق)
  2) CISD على 5 دقائق: شمعة عكسية تغلق بجسمها خلف افتتاح آخر سلسلة شموع اندفاعية (تحول توصيل السعر).
  3) الفجوة (FVG) الناتجة عن حركة الـ CISD.
  4) الدخول عند منتصف الفجوة FVG. (قاعدة الفيبوناتشي/OTE انحذفت بطلبك يوم 13 نوفمبر 2026؛ تنحسب بصمت للسجل فقط.)
  5) الحركة ضمن دقائق الماكرو.
  6) الوقف خلف ذيل السحب · الهدف الأول 1R (بقدر المخاطرة، منذ 16 نوفمبر 2026؛ كان 2R) · الهدف الثاني أقرب سيولة معاكسة · الوقف ≤ 15$.
إذا شرط ما تحقق، الرسالة تنرسل «للمتابعة فقط» مع السبب.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core import ict
from core.notify import telegram_send
from core.ote import h4_wicks, in_macro, ote_check
from core.sessions import BAGHDAD
from core.timefmt import hm as _hm

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
STATE = REPORTS / "cisd_state.json"
DEFAULTS = {
    "enabled": True,
    "poi_lookback": 12,        # التفاعل مع المنطقة خلال آخر ساعة (12 شمعة 5 دقائق)
    "cisd_within": 8,          # الـ CISD لازم يجي خلال 40 دقيقة من التفاعل
    "fvg_within": 3,           # الفجوة تتكون خلال 3 شموع بعد الـ CISD
    "sl_buffer": 0.5,
    "max_sl": 15.0,
    "tp1_r": 1.0,            # هدف قريب بقدر المخاطرة: نسبة ربح أعلى (46% بدل 31% تاريخياً) لكن المحصلة لا تتحسن وصفقات أقل
    "max_alerts_per_day": 12,  # توصيات كاملة
    "max_watch_per_day": 4,    # رسائل «للمتابعة فقط» (وقت لندن ونيويورك بس)
    "news_blackout_min": 30,
}


def _cfg(cfg: dict) -> dict:
    return {**DEFAULTS, **(cfg.get("cisd") or {})}


def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(p: Path, obj) -> None:
    import os
    import threading
    REPORTS.mkdir(exist_ok=True)
    tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, p)


def _f(x: float) -> str:
    return f"{x:.2f}"


# ------------------------------------------------------------------ البيانات
def m5_closed(m1: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """شموع 5 دقائق المكتملة فقط، مبنية من شموع الدقيقة المكتملة."""
    m1 = m1[m1.index + pd.Timedelta(minutes=1) <= now]
    if m1.empty:
        return m1
    m5 = m1.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return m5[m5.index + pd.Timedelta(minutes=5) <= now]


def _levels() -> list[dict]:
    """مستويات السيولة: قمم وقيعان الجلسات واليوم السابق (حتى المسحوبة اليوم)."""
    from agents.session_watch import LEVELS_JSON
    out = []
    for x in _read(LEVELS_JSON, {}).get("raw", []):
        out.append({"label": x["label"], "price": float(x["price"]), "side": x["side"],
                    "intact": x.get("status") == "intact", "born": x.get("born")})
    return out


# ------------------------------------------------------------------ الخطوات
def _poi(m5: pd.DataFrame, k: int, levels: list[dict], h4) -> list[dict]:
    """تفاعلات الشمعة k مع مناطق الاهتمام. كل تفاعل: الاتجاه + الوصف."""
    h, l, c = m5.high.values, m5.low.values, m5.close.values
    nxt = c[k + 1] if k + 1 < len(m5) else c[k]
    out = []
    for lv in levels:
        p = lv["price"]
        if lv["side"] == "high" and h[k] > p and min(c[k], nxt) < p and (k == 0 or h[:k][-12:].max(initial=0) <= p):
            out.append({"side": "sell", "what": f"سحب {lv['label']} {_f(p)}", "label": lv["label"],
                        "grp": "liq", "level": p, "lside": "high", "born": lv.get("born"), "react": "sweep"})
        if lv["side"] == "low" and l[k] < p and max(c[k], nxt) > p and (k == 0 or l[:k][-12:].min(initial=1e9) >= p):
            out.append({"side": "buy", "what": f"سحب {lv['label']} {_f(p)}", "label": lv["label"],
                        "grp": "liq", "level": p, "lside": "low", "born": lv.get("born"), "react": "sweep"})
    for side in ("sell", "buy"):
        for lo_, hi_, name in h4_wicks(h4, side, m5.index[k], n=12, fresh=True):
            mid = (lo_ + hi_) / 2
            prev_in = (h[max(0, k - 48):k].max(initial=0) >= mid) if side == "sell" else \
                      (l[max(0, k - 48):k].min(initial=1e9) <= mid)
            if prev_in:
                continue        # السعر أصلاً دخل الذيل قبل: نحسب أول دخول بس
            if side == "sell" and h[k] >= mid and c[k] < hi_ and hi_ - lo_ > 0.5:
                out.append({"side": "sell", "what": f"دخول {name} (لحد منتصف الذيل {_f(mid)} أو أعمق)", "label": name,
                            "grp": "h4wick", "level": float(mid), "lside": "high",
                            "react": "sweep" if (h[k] > mid and c[k] < mid) else "close" if c[k] >= mid else "tap"})
            if side == "buy" and l[k] <= mid and c[k] > lo_ and hi_ - lo_ > 0.5:
                out.append({"side": "buy", "what": f"دخول {name} (لحد منتصف الذيل {_f(mid)} أو أعمق)", "label": name,
                            "grp": "h4wick", "level": float(mid), "lside": "low",
                            "react": "sweep" if (l[k] < mid and c[k] > mid) else "close" if c[k] <= mid else "tap"})
    return out


def find_cisd(m5: pd.DataFrame, k: int, side: str, within: int) -> dict | None:
    """CISD: شمعة عكسية تغلق بجسمها خلف افتتاح آخر سلسلة شموع اندفاعية لحد التفاعل k."""
    o, c = m5.open.values, m5.close.values
    want_up = side == "sell"           # للبيع: نبحث عن آخر سلسلة صاعدة
    j = k
    while j >= 0 and not ((c[j] > o[j]) if want_up else (c[j] < o[j])):
        j -= 1                          # آخر شمعة اندفاعية بنفس اتجاه السحب
    if j < 0:
        return None
    s = j
    while s - 1 >= 0 and ((c[s - 1] > o[s - 1]) if want_up else (c[s - 1] < o[s - 1])):
        s -= 1                          # بداية السلسلة
    ref = float(o[s])                   # افتتاح السلسلة = الحد اللي لازم ينكسر بالجسم
    for m in range(k, min(len(m5), k + within + 1)):
        if side == "sell" and c[m] < o[m] and c[m] < ref:
            return {"i": m, "ref": ref, "run_start": s}
        if side == "buy" and c[m] > o[m] and c[m] > ref:
            return {"i": m, "ref": ref, "run_start": s}
    return None


def _fvgs(m5: pd.DataFrame, a: int, b: int, side: str) -> list[tuple]:
    h, l = m5.high.values, m5.low.values
    out = []
    for i in range(max(a, 1), min(b, len(m5) - 1)):
        if side == "sell" and l[i - 1] > h[i + 1]:
            out.append((float(h[i + 1]), float(l[i - 1]), "FVG"))
        if side == "buy" and h[i - 1] < l[i + 1]:
            out.append((float(h[i - 1]), float(l[i + 1]), "FVG"))
    return out


def evaluate(m5: pd.DataFrame, k: int, poi: dict, c: dict, h4, levels: list[dict], spread: float) -> dict | None:
    side = poi["side"]
    cs = find_cisd(m5, k, side, c["cisd_within"])
    if cs is None:
        return None
    m = cs["i"]
    fv = _fvgs(m5, k, m + 1 + c["fvg_within"], side)
    if not fv:
        return {"state": "wait_fvg", "cisd": cs} if m + c["fvg_within"] >= len(m5) - 1 else None
    h, l = m5.high.values, m5.low.values
    last = min(len(m5) - 1, m + c["fvg_within"])
    if side == "sell":
        extreme = float(h[cs["run_start"]:m + 1].max())
        leg_hi, leg_lo = extreme, float(l[k:last + 1].min())
    else:
        extreme = float(l[cs["run_start"]:m + 1].min())
        leg_lo, leg_hi = extreme, float(h[k:last + 1].max())
    # أوردر بلوك = آخر شمعة من السلسلة اللي انعكست
    ob = (min(m5.open.values[m - 1], m5.close.values[m - 1]), max(m5.open.values[m - 1], m5.close.values[m - 1]),
          "أوردر بلوك") if m >= 1 else None
    zones = fv + ([ob] if ob else []) + h4_wicks(h4, side, m5.index[k], n=12)
    a5 = float(ict.atr(m5).iloc[m])
    ote = ote_check(side, leg_hi, leg_lo, zones, tol=0.1 * a5)
    win = next((w for i in range(k, m + 1) for w in [in_macro(m5.index[i], m5.index[i] + pd.Timedelta(minutes=5))]
                if w), None)
    entry = (fv[0][0] + fv[0][1]) / 2
    sl = extreme + c["sl_buffer"] + spread if side == "sell" else extreme - c["sl_buffer"] - spread
    risk = abs(entry - sl)
    tp1 = entry - c["tp1_r"] * risk if side == "sell" else entry + c["tp1_r"] * risk
    opp = [x for x in levels if x["intact"] and ((x["side"] == "low" and x["price"] < tp1) if side == "sell"
                                                  else (x["side"] == "high" and x["price"] > tp1))]
    tp2 = (max(opp, key=lambda x: x["price"]) if side == "sell" else min(opp, key=lambda x: x["price"])) if opp else None
    return {"state": "ready", "side": side, "poi": poi, "k": k, "cisd": cs, "fvg": fv[0], "ote": ote, "macro": win,
            "entry": round(entry, 2), "sl": round(sl, 2), "risk": round(risk, 2), "tp1": round(tp1, 2),
            "tp2": tp2, "extreme": round(extreme, 2)}


def _rr_note(s: dict) -> str:
    """وصف بسيط لبعد الهدف الأول عن الدخول مقارنة بالوقف."""
    rr = abs(s["tp1"] - s["entry"]) / s["risk"] if s.get("risk") else 0.0
    if abs(rr - 1) < 0.06:
        return "بقدر المخاطرة 1R: الربح يساوي الخسارة"
    if abs(rr - 2) < 0.06:
        return "ضعف المخاطرة 2R"
    return f"{rr:.1f} ضعف المخاطرة"


def zone_of(poi: dict, t: pd.Timestamp, m15: pd.DataFrame | None) -> dict | None:
    """قوة المنطقة (نسب تاريخية) حسب: شكل التفاعل، رقم اللمسة، الجلسة."""
    try:
        from core import zone_strength as zs
        if "grp" not in poi:
            return None
        touch = 1 if poi["grp"] == "h4wick" else zs.touch_count(m15, poi["level"], poi["lside"], poi.get("born"), t)
        return zs.describe({"grp": poi["grp"], "react": poi.get("react", "sweep"), "touch": touch,
                            "session": zs.session_of(t.hour)})
    except Exception:
        return None


# ------------------------------------------------------------------ الرسالة
def message(cfg: dict, s: dict, m5: pd.DataFrame, blockers: list[str], lot) -> str:
    sell = s["side"] == "sell"
    side_ar = "بيع" if sell else "شراء"
    tk, tm = m5.index[s["k"]], m5.index[s["cisd"]["i"]]
    judas = (any(x in s["poi"]["label"] for x in ("آسيا", "CBDR")) and 14 <= tk.hour < 17)
    head = (f"⚡ توصية {side_ar} — CISD على 5 دقائق" if not blockers else
            f"👀 نمط {side_ar} — CISD على 5 دقائق (للمتابعة فقط)")
    L = [head + (" · Judas Swing" if judas else ""),
         "(CISD = شمعة عكسية أُغلقت بجسمها خلف بداية آخر حركة قوية، أي أن الخوارزمية غيّرت اتجاه توصيل السعر)",
         "",
         f"ماذا حدث؟ الساعة {_hm(tk)}: {s['poi']['what']}. "
         f"ثم الساعة {_hm(tm)} أُغلقت شمعة {'هابطة' if sell else 'صاعدة'} {'تحت' if sell else 'فوق'} {_f(s['cisd']['ref'])}، "
         f"وتركت فجوة FVG {_f(s['fvg'][0])}-{_f(s['fvg'][1])}."]
    if judas:
        L.append("(Judas Swing = حركة خادعة في بداية لندن تكسر نطاق آسيا ثم تعود؛ والاتجاه الحقيقي عكسها)")
    w = s["macro"]
    L.append(f"الماكرو: {'ضمن ' + _hm(w[0]) + ' - ' + _hm(w[1]) if w else 'الحركة خارج دقائق الماكرو'}")
    if s.get("zone"):
        from core.zone_strength import lines as _zl
        L += [""] + _zl(s["zone"])
    if blockers:
        L += ["", "⛔ لا دخول: " + "؛ ".join(blockers) + ".", "هذا تنبيه للمتابعة والتعلم فقط، وليس توصية."]
        return "\n".join(L)
    L += ["", f"📌 الصفقة: {side_ar} ({'نتوقع نزول السعر' if sell else 'نتوقع صعود السعر'}) — أمر معلّق",
          f"- الدخول: {s['entry']} (منتصف الفجوة FVG)",
          f"- وقف الخسارة: {s['sl']} (خلف ذيل السحب، خسارة {s['risk']:.1f}$ للأونصة إذا وصل إليه)",
          f"- الهدف الأول: {s['tp1']} ({_rr_note(s)})"]
    if s["tp2"]:
        L.append(f"- الهدف الثاني: {s['tp2']['label']} {_f(s['tp2']['price'])} (أقرب سيولة معاكسة)")
    if lot:
        L.append(f"- حجم الصفقة المقترح: {lot} لوت")
    try:
        from agents.bias import alignment, load as load_bias
        al = alignment(s["side"], load_bias())
        if al:
            L.append(al)
    except Exception:
        pass
    L += ["", "إذا لم يعد السعر إلى الدخول خلال 4 ساعات تُلغى التوصية.", "مهم: ضع وقف الخسارة دائماً، والقرار لك."]
    return "\n".join(L)


# ------------------------------------------------------------------ التشغيل (من الخيط اللحظي)
def run(cfg: dict, m1: pd.DataFrame | None, now: pd.Timestamp, m15: pd.DataFrame | None = None,
        send: bool = True) -> list[str]:
    c = _cfg(cfg)
    if not c["enabled"] or m1 is None or len(m1) < 60:
        return []
    m5 = m5_closed(m1, now)
    if len(m5) < 30:
        return []
    st = _read(STATE, {})
    last = st.get("last_bar")
    if last == f"{m5.index[-1]}":
        return []                       # ما سكّرت شمعة 5 دقائق جديدة
    st["last_bar"] = f"{m5.index[-1]}"
    today = f"{now:%Y-%m-%d}"
    if st.get("date") != today:
        st.update(date=today, n_ready=0, n_watch=0)
    done = set(st.get("done", []))
    first = "done" not in st
    from core.data import resample
    h4 = resample(m15, "H4").iloc[1:] if m15 is not None and len(m15) > 40 else None   # أول شمعة ممكن ناقصة
    levels = _levels()
    spread = float((cfg.get("risk") or {}).get("assumed_spread", 0.3))
    sent = []
    n = len(m5)
    if send:
        try:                    # السجل الصامت لنموذج ICT الحرفي: متابعة الأوامر على شموع 5 دقائق
            from agents import ict_log
            ict_log.update(m5, 5)
        except Exception:
            pass
    for k in range(max(1, n - c["poi_lookback"]), n):
        for poi in _poi(m5, k, levels, h4):
            key = f"{poi['side']}|{m5.index[k]:%Y-%m-%d %H:%M}"
            if key in done:
                continue
            s = evaluate(m5, k, poi, c, h4, levels, spread)
            if s is None or s["state"] != "ready":
                continue
            done.add(key)
            ckey = f"c|{s['side']}|{m5.index[s['cisd']['i']]:%Y-%m-%d %H:%M}"
            if ckey in done:
                continue        # نفس شمعة الـ CISD جت من أكثر من منطقة: رسالة وحدة
            done.add(ckey)
            if first:
                continue
            s["zone"] = zone_of(poi, m5.index[k], m15)
            if send:
                try:            # نفس الفرصة بقواعد ICT الحرفية (سجل صامت، لا يرسل شيئاً)
                    from agents import ict_log
                    ict_log.consider(s, m5, levels)
                except Exception:
                    pass

            def log(sent_as: str, skip: str = "", bl=(), s=s, k=k):
                if not send:
                    return      # التجارب الجافة ما تكتب بالسجل
                try:
                    from agents import setup_log
                    a15 = (float(ict.atr(m15[m15.index <= m5.index[k]]).iloc[-1])
                           if m15 is not None and len(m15) else None)
                    setup_log.add(s, m5.index[k], m5.index[s["cisd"]["i"]], s["zone"], list(bl), sent_as, skip, a15)
                except Exception:
                    pass
            blockers = []
            if s["macro"] is None:
                blockers.append("خارج دقائق الماكرو")
            if s["risk"] > c["max_sl"]:
                blockers.append(f"الوقف {s['risk']:.1f}$ أكبر من {c['max_sl']:.0f}$")
            # السعر أصلاً وصل الهدف أو الوقف بعد تكوّن الفجوة؟
            after = m5.iloc[s["cisd"]["i"] + 1:]
            sell = s["side"] == "sell"
            if len(after) and ((after.low.min() <= s["tp1"] or after.high.max() >= s["sl"]) if sell else
                               (after.high.max() >= s["tp1"] or after.low.min() <= s["sl"])):
                log("none", "late", blockers)
                continue
            try:
                from core.news import economic_calendar, news_blackout
                nb = news_blackout(economic_calendar(tuple((cfg.get("news") or {}).get("currencies", ["USD"]))),
                                   now, c["news_blackout_min"])
                if nb:
                    blockers.append(f"خبر قوي {nb['title']} الساعة {_hm(nb['time'])}")
            except Exception:
                pass
            lot = None
            try:
                from core.risk import lot_size
                r = cfg.get("risk") or {}
                lot = lot_size(r["balance"], r["risk_pct"], s["risk"], r.get("contract_size", 100),
                               r.get("lot_step", 0.01), r.get("min_lot", 0.01))["lot"] or None
            except Exception:
                pass
            if blockers:
                hr = now.hour
                if not (14 <= hr < 20) or st.get("n_watch", 0) >= c["max_watch_per_day"]:
                    log("none", "hours" if not (14 <= hr < 20) else "cap", blockers)
                    continue    # «للمتابعة فقط» بس وقت لندن ونيويورك، وبحد يومي صغير
            elif st.get("n_ready", 0) >= c["max_alerts_per_day"]:
                log("none", "cap", blockers)
                continue
            txt = message(cfg, s, m5, blockers, lot)
            img = None
            try:
                from agents.snap import snap
                img = snap(m15 if m15 is not None else m5, s["entry"],
                           (min(s["fvg"][0], s["fvg"][1]), max(s["fvg"][0], s["fvg"][1]), "الفجوة"))
            except Exception:
                img = None
            if not send or telegram_send(cfg, txt, img):
                cnt = "n_watch" if blockers else "n_ready"
                st[cnt] = st.get(cnt, 0) + 1
                sent.append(txt)
                if not blockers and send:
                    from agents import outcomes
                    outcomes.add("cisd", s["side"], s["entry"], s["sl"], s["tp1"], m5.index[s["cisd"]["i"]],
                                 s["poi"]["label"])
                log("watch" if blockers else "ready", "", blockers)
            else:
                log("none", "send_failed", blockers)
    st["done"] = sorted(done)[-300:]
    _write(STATE, st)
    return sent
