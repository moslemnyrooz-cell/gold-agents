"""
قاعدة اتجاه اليوم (Daily Bias) — نسخة قواعدك في 11 نوفمبر 2026. اليوم صاعد/هابط «مؤكد» حصراً إذا تحققت السلسلة:
  1) السحب الأول: في جلسة لندن أو نيويورك وضمن دقائق الماكرو، سحب قاع/قمة اليوم السابق أو آسيا.
  2) التفاعل: السعر وصل منطقة ذاكرة مؤسسية على 4 ساعات (ذيل شمعة 4H أو منتصفه 50%)، أو منطقة Discount/Premium.
  3) التأكيد القاطع: إغلاق جسم شمعة 30 دقيقة خلف آخر قمة/قاع قبل السحب. الكسر بالذيل لا يُحسب (يُعتبر سحب سيولة).
  4) الحماية: القاع/القمة التي انطلقت منها الحركة لا تُكسر بعد التأكيد. إذا انكسرت يُلغى الاتجاه.
  5) تأكيد إضافي SMT (ذهب/فضة): غير متاح حالياً لأن بيانات الفضة تحتاج خطة مدفوعة، فلا يُفحص.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core import ict
from core.ote import in_macro
from core.timefmt import hm as _hm

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "reports" / "daily_bias.json"
SESSIONS = (("لندن", 14, 17), ("نيويورك", 17, 20))


def _f(x: float) -> str:
    return f"{x:.2f}"


def _tday(index):
    """يوم التداول: يبدي 17:00 نيويورك (حوالي 1:00 فجراً بغداد). كذا ساعة السبت الأخيرة تنحسب ويّا الجمعة."""
    from core.sessions import NEW_YORK
    return (index.tz_convert(NEW_YORK) + pd.Timedelta(hours=7)).normalize().tz_localize(None)


def _levels(df: pd.DataFrame, today: pd.Timestamp) -> dict:
    key = _tday(df.index)
    tk = pd.Timestamp(today.date())
    days = sorted(set(key[key < tk]))
    out = {}
    if days:
        pd_ = df[key == days[-1]]
        out["pdh"], out["pdl"] = float(pd_.high.max()), float(pd_.low.min())
    asia = df[(df.index.normalize() == today) & (df.index.hour >= 9) & (df.index.hour < 12)]
    if len(asia) >= 8:
        out["ah"], out["al"] = float(asia.high.max()), float(asia.low.min())
    wk = tk - pd.Timedelta(days=tk.day_of_week + 7)
    pw = df[(key >= wk) & (key < wk + pd.Timedelta(days=7))]
    if len(pw):
        out["pwh"], out["pwl"] = float(pw.high.max()), float(pw.low.min())
    return out


NAMES = {"pdh": "قمة اليوم السابق", "pdl": "قاع اليوم السابق", "ah": "قمة آسيا", "al": "قاع آسيا",
         "pwh": "قمة الأسبوع السابق", "pwl": "قاع الأسبوع السابق"}


def find_sweep(df: pd.DataFrame, today: pd.Timestamp, lv: dict) -> dict | None:
    """آخر سويب صار خلال جلسة لندن أو نيويورك اليوم (ذيل خلف المستوى + إغلاق رجع خلفه خلال شمعتين)."""
    seg = df[_tday(df.index) == pd.Timestamp(today.date())]      # شموع يوم التداول الحالي
    best, best_sess = None, None
    for k in range(len(seg)):
        t = seg.index[k]
        sess = next((n for n, a, b in SESSIONS if a <= t.hour < b), None)
        if not sess or (best is not None and best_sess == sess):
            continue        # أول سويب بكل جلسة هو التلاعب؛ سويب نيويورك يحدّث سويب لندن
        h, l = float(seg.high.iloc[k]), float(seg.low.iloc[k])
        back = seg.close.iloc[k:k + 2]
        for key in ("pdh", "ah"):
            p = lv.get(key)
            if p and h > p and float(back.min()) < p and float(seg.high.values[:k].max(initial=0)) <= p:
                best_sess = sess
                best = {"side": "sell", "key": key, "price": p, "time": t, "i": k, "session": sess,
                        "extreme": float(seg.high.iloc[k:].max()), "macro": in_macro(t, t + pd.Timedelta(minutes=15))}
        for key in ("pdl", "al"):
            p = lv.get(key)
            if p and l < p and float(back.max()) > p and float(seg.low.values[:k].min(initial=1e9)) >= p:
                best_sess = sess
                best = {"side": "buy", "key": key, "price": p, "time": t, "i": k, "session": sess,
                        "extreme": float(seg.low.iloc[k:].min()), "macro": in_macro(t, t + pd.Timedelta(minutes=15))}
    return best


def reaction(df: pd.DataFrame, sw: dict) -> dict | None:
    """الخطوة 2: هل السحب وصل ذيل 4 ساعات (أو منتصفه)، أو منطقة Premium/Discount؟"""
    from core.data import resample
    from core.ote import h4_wicks
    h4 = resample(df, "H4").iloc[1:]
    sell = sw["side"] == "sell"
    bar = df.loc[sw["time"]]
    hi, lo = float(bar.high), float(bar.low)
    for z_lo, z_hi, name in reversed(h4_wicks(h4, sw["side"], sw["time"], n=30)):
        # طرف السحب نفسه لازم يوقف داخل الذيل (بسماح 1$ خلف طرفه)؛ إذا السعر اخترق الذيل كله فهذا مو تفاعل
        if (z_lo <= hi <= z_hi + 1.0) if sell else (z_lo - 1.0 <= lo <= z_hi):
            mid = (z_lo + z_hi) / 2
            return {"kind": "wick", "name": name, "lo": z_lo, "hi": z_hi, "mid": mid,
                    "mid_ok": (hi >= mid) if sell else (lo <= mid)}
    seg = h4[h4.index + pd.Timedelta(hours=4) <= sw["time"]].tail(20)
    if len(seg) >= 5:
        eq = (float(seg.high.max()) + float(seg.low.min())) / 2
        if (hi > eq) if sell else (lo < eq):
            return {"kind": "pd", "eq": eq}
    return None


def m30_mss(df: pd.DataFrame, sw: dict) -> dict | None:
    """الخطوة 3: إغلاق جسم شمعة 30 دقيقة مكتملة خلف آخر قاع/قمة تكوّن قبل السحب. الذيل وحده لا يُحسب."""
    m30 = df.resample("30min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    if len(m30) and df.index[-1] < m30.index[-1] + pd.Timedelta(minutes=15):
        m30 = m30.iloc[:-1]          # آخر شمعة 30 دقيقة بعدها ما سكّرت
    start = int(m30.index.searchsorted(sw["time"].floor("30min")))
    sell = sw["side"] == "sell"
    sws = [x for x in ict.find_swings(m30, 2, 2) if x.kind == ("low" if sell else "high") and x.i < start]
    if sws:
        level = sws[-1].price
    elif start >= 4:
        level = float(m30.low.values[start - 6:start].min() if sell else m30.high.values[start - 6:start].max())
    else:
        return None
    a = ict.atr(m30)
    o, c, h, l = m30.open.values, m30.close.values, m30.high.values, m30.low.values
    for k in range(start, len(m30)):
        if (c[k] < level and c[k] < o[k]) if sell else (c[k] > level and c[k] > o[k]):
            body = abs(c[k] - o[k])
            return {"time": m30.index[k], "level": level, "close": float(c[k]),
                    "strong": bool(body >= float(a.iloc[k] or 0) and body >= 0.6 * (h[k] - l[k]))}
    return None


def target(side: str, price: float, lv: dict, d1) -> tuple | None:
    """أقرب سيولة لم تُسحب بالاتجاه المتوقع (الهدف المؤسسي)."""
    cands = []
    keys = ("pdl", "al", "pwl") if side == "sell" else ("pdh", "ah", "pwh")
    for k in keys:
        if k in lv:
            cands.append((NAMES[k], lv[k]))
    cands = [c for c in cands if (c[1] < price if side == "sell" else c[1] > price)]
    if not cands:
        return None
    return max(cands, key=lambda c: c[1]) if side == "sell" else min(cands, key=lambda c: c[1])


def compute(data: dict, now: pd.Timestamp) -> dict:
    df = data.get("entry")
    today = now.normalize()
    lv = _levels(df, today)
    price = float(data.get("price") or df.close.iloc[-1])
    sw = find_sweep(df, today, lv)
    res = {"levels": lv, "price": price, "sweep": sw, "mss": None, "status": "none", "reaction": None, "protected": None}
    if not sw:
        res["targets"] = (target("buy", price, lv, data.get("d1")), target("sell", price, lv, data.get("d1")))
        return res
    res["status"] = "initial"
    res["target"] = target(sw["side"], price, lv, data.get("d1"))
    try:
        res["reaction"] = reaction(df, sw)
    except Exception:
        res["reaction"] = None
    ms = m30_mss(df, sw)
    res["mss"] = ms
    if ms:
        sell = sw["side"] == "sell"
        t_end = ms["time"] + pd.Timedelta(minutes=30)
        leg = df[(df.index >= sw["time"]) & (df.index < t_end)]
        prot = float(leg.high.max() if sell else leg.low.min())
        aft = df[df.index >= t_end]
        broken = bool(len(aft) and ((aft.high.max() > prot) if sell else (aft.low.min() < prot)))
        res["protected"] = {"price": prot, "broken": broken}
        if broken:
            res["status"] = "broken"
        elif sw["macro"] and res["reaction"]:
            res["status"] = "confirmed"
    return res


def lines(data: dict, now: pd.Timestamp) -> list[str]:
    r = compute(data, now)
    sw = r["sweep"]
    if not sw:
        L = ["🧭 اتجاه اليوم: غير محسوم — لم يحدث سحب لقمة/قاع اليوم السابق أو آسيا في لندن أو نيويورك."]
        up, dn = r.get("targets", (None, None))
        if up or dn:
            L.append("   السيولة المستهدفة: " + " · ".join(
                x for x in ((f"فوق {up[0]} {_f(up[1])}" if up else ""), (f"تحت {dn[0]} {_f(dn[1])}" if dn else "")) if x))
        return L
    down = sw["side"] == "sell"
    d_ar = "هابط" if down else "صاعد"
    head = {"confirmed": f"🧭 اتجاه اليوم: {d_ar} — مؤكد ✅ (الشروط 1 إلى 4 متحققة).",
            "broken": f"🧭 اتجاه اليوم: أُلغي — {'القمة' if down else 'القاع'} المحمي انكسر بعد التأكيد.",
            "initial": f"🧭 اتجاه اليوم: {d_ar} مبدئياً فقط — غير مؤكد (الشروط لم تكتمل)."}[r["status"]]
    L = [head,
         f"   1) السحب: {NAMES[sw['key']]} {_f(sw['price'])} في جلسة {sw['session']} الساعة {_hm(sw['time'])} ✅ · "
         + ("ضمن الماكرو ✅" if sw["macro"] else "خارج دقائق الماكرو ❌")]
    rc = r["reaction"]
    if rc and rc["kind"] == "wick":
        L.append(f"   2) التفاعل: وصل {rc['name']} ({_f(rc['lo'])}-{_f(rc['hi'])}) ✅ · منتصفه 50% ({_f(rc['mid'])}) "
                 + ("لُمس ✅" if rc["mid_ok"] else "لم يُلمس"))
    elif rc:
        L.append(f"   2) التفاعل: ضمن منطقة {'Premium (غالي)' if down else 'Discount (رخيص)'} فوق/تحت المنتصف {_f(rc['eq'])} ✅ (بدون ذيل 4 ساعات)")
    else:
        L.append("   2) التفاعل: السحب لم يصل ذيل 4 ساعات ولا منطقة " + ("Premium" if down else "Discount") + " ❌")
    m = r["mss"]
    if m:
        L.append(f"   3) كسر الهيكل 30 دقيقة: شمعة {'هابطة' if down else 'صاعدة'} أُغلقت بجسمها {'تحت' if down else 'فوق'} "
                 f"{_f(m['level'])} الساعة {_hm(m['time'] + pd.Timedelta(minutes=30))} ✅" + (" (شمعة إزاحة قوية)" if m["strong"] else ""))
        p = r["protected"]
        L.append(f"   4) {'القمة' if down else 'القاع'} المحمي {_f(p['price'])}: " + ("انكسر ❌" if p["broken"] else "ثابت ✅"))
    else:
        L.append(f"   3) كسر الهيكل 30 دقيقة: لم تُغلق شمعة بجسمها {'تحت' if down else 'فوق'} آخر {'قاع' if down else 'قمة'} بعد ❌ "
                 "(الكسر بالذيل لا يُحسب)")
        L.append(f"   4) {'القمة' if down else 'القاع'} المحمي: يتحدد بعد كسر الهيكل.")
    L.append("   5) SMT ذهب/فضة: غير مفحوص (بيانات الفضة غير متاحة).")
    amd = "تجميع (آسيا) ← تلاعب (السحب) ✅ ← توزيع " + ("✅ (بدأ بعد كسر الهيكل)" if r["status"] == "confirmed" else "لم يبدأ بعد")
    L.append(f"   قوة الثلاثة AMD: {amd}")
    t = r.get("target")
    if t:
        L.append(f"   الهدف (السيولة المستهدفة): {t[0]} {_f(t[1])}")
    return L


def alert(cfg: dict, data: dict, now: pd.Timestamp, send: bool = True) -> str:
    """رسالة واحدة باليوم لما يتأكد الاتجاه."""
    try:
        r = compute(data, now)
    except Exception as ex:
        return f"bias error {type(ex).__name__}"
    if r["status"] != "confirmed":
        return f"bias {r['status']}"
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    day = f"{now:%Y-%m-%d}"
    if st.get("day") != day:
        st = {"day": day, "sent": []}
    key = f"{r['sweep']['side']}|{r['status']}"
    if key in st["sent"]:
        return "bias already sent"
    txt = "\n".join(["🧭 تأكيد اتجاه اليوم", "(اتجاه اليوم = الجهة اللي نتوقع الخوارزمية تأخذ السعر لها اليوم؛ "
                     "نتداول معها فقط)", ""] + lines(data, now))
    ok = True
    if send:
        from core.notify import telegram_send
        ok = telegram_send(cfg, txt)
    if ok:
        st["sent"].append(key)
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    return f"bias {r['status']} sent"
