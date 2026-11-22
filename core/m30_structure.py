"""
قاعدة كسر الهيكل على فريم النصف ساعة (M30 MSS) — من قواعدك (13 نوفمبر 2026):
  1) الكسر يُحسب حصراً بإغلاق جسم شمعة 30 دقيقة خلف آخر قمة/قاع مؤكد. الكسر بالذيل فقط = سحب سيولة وليس كسر هيكل.
  2) المستوى المحمي: القاع (للصاعد) أو القمة (للهابط) التي انطلقت منها حركة الكسر. إذا رجع السعر لاختباره
     (ضمن الماكرو وفي منطقة Discount/Premium) تتوقع القاعدة ارتداده. إذا انكسر فالقاعدة فشلت هنا.
قسم مستقل يعمل طوال اليوم، حتى بدون سحب سيولة.
"""
from __future__ import annotations

import pandas as pd

from core import ict
from core.ote import in_macro
from core.timefmt import hm as _hm


def compute(df: pd.DataFrame, price: float | None = None) -> dict | None:
    m30 = df.resample("30min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    if len(m30) and df.index[-1] < m30.index[-1] + pd.Timedelta(minutes=15):
        m30 = m30.iloc[:-1]                    # الشمعة اللي بعدها ما سكّرت ما تنحسب
    if len(m30) < 20:
        return None
    o, c, h, l = m30.open.values, m30.close.values, m30.high.values, m30.low.values
    sws = sorted(ict.find_swings(m30, 2, 2), key=lambda x: x.confirmed_at)
    ptr, hi_s, lo_s, last, wick = 0, None, None, None, None
    for k in range(len(m30)):
        while ptr < len(sws) and sws[ptr].confirmed_at < k:
            if sws[ptr].kind == "high":
                hi_s = sws[ptr]
            else:
                lo_s = sws[ptr]
            ptr += 1
        if hi_s is not None and c[k] > hi_s.price and c[k] > o[k]:
            last = {"dir": "bull", "k": k, "time": m30.index[k], "level": hi_s.price, "prot": float(l[hi_s.i:k + 1].min())}
            hi_s, wick = None, None
        elif lo_s is not None and c[k] < lo_s.price and c[k] < o[k]:
            last = {"dir": "bear", "k": k, "time": m30.index[k], "level": lo_s.price, "prot": float(h[lo_s.i:k + 1].max())}
            lo_s, wick = None, None
        elif hi_s is not None and h[k] > hi_s.price:
            wick = {"side": "high", "time": m30.index[k], "level": hi_s.price}
        elif lo_s is not None and l[k] < lo_s.price:
            wick = {"side": "low", "time": m30.index[k], "level": lo_s.price}
    if last is None:
        return {"last": None, "wick": wick}
    k, bull = last["k"], last["dir"] == "bull"
    price = float(price if price is not None else c[-1])
    la, ha = l[k + 1:], h[k + 1:]
    after_l = min(float(la.min()), price) if len(la) else price
    after_h = max(float(ha.max()), price) if len(ha) else price
    broken = (after_l < last["prot"]) if bull else (after_h > last["prot"])
    ext = max(float(h[k:].max()), price) if bull else min(float(l[k:].min()), price)
    eq = (last["prot"] + ext) / 2
    a = float(ict.atr(m30).iloc[-1])
    dist = (price - last["prot"]) if bull else (last["prot"] - price)
    return {"last": last, "wick": wick, "broken": bool(broken), "eq": eq, "dist": dist, "price": price,
            "near": bool(0 <= dist <= max(1.5, 0.5 * a)), "pd_ok": bool(price < eq if bull else price > eq)}


def lines(data: dict, now: pd.Timestamp) -> list[str]:
    df = data.get("entry")
    r = compute(df, data.get("price"))
    if r is None:
        return []
    L = []
    m = r["last"]
    if m is None:
        L.append("🧱 هيكل 30 دقيقة: لا يوجد كسر بإغلاق جسم في البيانات الحالية.")
    else:
        bull = m["dir"] == "bull"
        t = _hm(m["time"] + pd.Timedelta(minutes=30))
        day = "" if f"{m['time']:%Y-%m-%d}" == f"{now:%Y-%m-%d}" else f" ({m['time']:%m-%d})"
        L.append(f"🧱 هيكل 30 دقيقة: {'صاعد' if bull else 'هابط'} — آخر كسر بإغلاق جسم {'فوق' if bull else 'تحت'} "
                 f"{m['level']:.2f} الساعة {t}{day} ✅")
        name = "القاع المحمي" if bull else "القمة المحمية"
        if r["broken"]:
            L.append(f"   {name} {m['prot']:.2f}: انكسر ❌ — القاعدة لم تصمد هنا، وننتظر كسراً جديداً بإغلاق جسم.")
        else:
            L.append(f"   {name} {m['prot']:.2f}: ثابت ✅ · السعر يبعد عنه {r['dist']:.1f}$")
            if r["near"]:
                mac = in_macro(now, now + pd.Timedelta(minutes=1)) is not None
                L.append(f"   إعادة اختبار الآن: السعر عند المستوى المحمي · الماكرو {'✅' if mac else '❌'} · "
                         f"منطقة {'Discount' if bull else 'Premium'} {'✅' if r['pd_ok'] else '❌'} "
                         "(القاعدة تتوقع ارتداداً إذا تحقق الاثنان).")
            else:
                L.append("   إعادة الاختبار: السعر لم يرجع للمستوى المحمي بعد.")
    w = r["wick"]
    if w:
        L.append(f"   ملاحظة: الساعة {_hm(w['time'] + pd.Timedelta(minutes=30))} ذيل تجاوز {'القمة' if w['side'] == 'high' else 'القاع'} "
                 f"{w['level']:.2f} بدون إغلاق جسم: يُعتبر سحب سيولة وليس كسر هيكل.")
    return L
