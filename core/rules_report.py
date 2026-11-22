"""
قسم «قواعدك الآن» في تقرير كل 15 دقيقة ومع كل رسالة معها شارت:
  1) اتجاه اليوم (Daily Bias)
  2) التسعير المؤسسي ومستويات الفيبوناتشي (OTE) على آخر موجة إزاحة كسرت الهيكل
  3) دقائق الماكرو (ICT Macro)
كل جزء مستقل: إذا فشل حساب جزء، نتجاوزه بدون ما نوقف التقرير.
"""
from __future__ import annotations

import pandas as pd

from core import ict
from core.ote import OTE_HI, OTE_LO, OTE_SWEET, fib_price, h4_wicks, in_macro, macro_windows_baghdad
from core.timefmt import hm as _hm


def _f(x: float) -> str:
    return f"{x:.2f}"


def _mins(n: int) -> str:
    return "دقيقة واحدة" if n == 1 else "دقيقتين" if n == 2 else f"{n} دقائق" if 3 <= n <= 10 else f"{n} دقيقة"


# ------------------------------------------------------------------ 1) فيبوناتشي / OTE
def last_leg(df: pd.DataFrame, look: int = 96) -> dict | None:
    """آخر كسر هيكل (إغلاق خلف آخر قمة/قاع مؤكد) وموجة الإزاحة اللي سوّته."""
    seg = df.tail(look + 30)
    sw = ict.find_swings(seg, 3, 3)
    c, h, l = seg.close.values, seg.high.values, seg.low.values
    n = len(seg)
    for k in range(n - 1, max(n - look, 10), -1):
        highs = [s for s in sw if s.kind == "high" and s.confirmed_at < k]
        lows = [s for s in sw if s.kind == "low" and s.confirmed_at < k]
        if highs and c[k] > highs[-1].price >= c[k - 1]:
            j0 = max(0, k - 24)
            lo_i = j0 + int(l[j0:k + 1].argmin())
            return {"side": "buy", "lo": float(l[lo_i]), "hi": float(h[k:].max()), "start": seg.index[lo_i],
                    "mss": seg.index[k], "level": highs[-1].price, "i0": lo_i, "k": k, "seg": seg,
                    "broken": bool(l[k:].min() < l[lo_i])}
        if lows and c[k] < lows[-1].price <= c[k - 1]:
            j0 = max(0, k - 24)
            hi_i = j0 + int(h[j0:k + 1].argmax())
            return {"side": "sell", "lo": float(l[k:].min()), "hi": float(h[hi_i]), "start": seg.index[hi_i],
                    "mss": seg.index[k], "level": lows[-1].price, "i0": hi_i, "k": k, "seg": seg,
                    "broken": bool(h[k:].max() > h[hi_i])}
    return None


def fib_lines(df: pd.DataFrame, h4: pd.DataFrame | None, price: float) -> list[str]:
    lg = last_leg(df)
    if not lg:
        return ["📐 فيبوناتشي (OTE): لا توجد موجة إزاحة كسرت الهيكل مؤخراً."]
    if lg["broken"]:
        return [f"📐 فيبوناتشي (OTE): آخر موجة {'صاعدة' if lg['side'] == 'buy' else 'هابطة'} انكسر أصلها "
                f"({_f(lg['lo'] if lg['side'] == 'buy' else lg['hi'])})، فلا توجد منطقة OTE صالحة الآن. ننتظر موجة جديدة تكسر الهيكل."]
    side, hi, lo = lg["side"], lg["hi"], lg["lo"]
    eq = (hi + lo) / 2
    p62, p705, p79 = (fib_price(side, hi, lo, r) for r in (OTE_LO, OTE_SWEET, OTE_HI))
    zlo, zhi = min(p62, p79), max(p62, p79)
    seg = lg["seg"]
    a = float(ict.atr(seg).iloc[-1])
    d = "bull" if side == "buy" else "bear"
    zones = [(g.bottom, g.top, "FVG") for g in ict.find_fvgs(seg, lg["i0"], min(len(seg), lg["k"] + 3), 0.15 * a) if g.direction == d]
    ob = ict.find_order_block(seg, lg["i0"] + 1, d)
    if ob:
        zones.append((ob["bottom"], ob["top"], "أوردر بلوك"))
    zones += h4_wicks(h4, side, lg["mss"], n=12)
    match = next((z for z in zones if z[0] - 0.1 * a <= p705 <= z[1] + 0.1 * a), None)
    up = side == "buy"
    where = ("داخل منطقة OTE الآن" if zlo <= price <= zhi else
             ("فوق التوازن (منطقة الغلاء Premium)" if price > eq else "تحت التوازن (منطقة الرخص Discount)"))
    allowed = "شراء فقط من الرخص" if up else "بيع فقط من الغلاء"
    L = [f"📐 فيبوناتشي (OTE): آخر موجة {'صاعدة' if up else 'هابطة'} من {_f(lo if up else hi)} إلى {_f(hi if up else lo)} "
         f"كسرت الهيكل الساعة {_hm(lg['mss'] + pd.Timedelta(minutes=15))}.",
         f"   التوازن 0.5 = {_f(eq)} · منطقة OTE {_f(zlo)}-{_f(zhi)} · الدخول الأدق 0.705 = {_f(p705)}",
         f"   السعر {where}. القاعدة: {allowed}، "
         + (f"و0.705 يطابق {match[2]} ✅" if match else "و0.705 لا يطابق أوردر بلوك أو FVG أو ذيل 4 ساعات ❌")]
    return L


# ------------------------------------------------------------------ 3) الماكرو
def macro_lines(now: pd.Timestamp) -> list[str]:
    cur = in_macro(now)
    if cur:
        left = int((cur[1] - now).total_seconds() // 60)
        return [f"🕐 الماكرو: نحن الآن داخل دقائق الماكرو ({_hm(cur[0])} - {_hm(cur[1])})، متبقي {_mins(left)}. "
                "هذه الدقائق تتحرك فيها الخوارزمية بقوة، والدخول مسموح فيها فقط."]
    nxt = next((w for w in macro_windows_baghdad(now) if w[0] > now), None)
    if not nxt:
        return []
    mins = int((nxt[0] - now).total_seconds() // 60)
    hh, mm = divmod(mins, 60)
    hs = {0: "", 1: "ساعة", 2: "ساعتين"}.get(hh, f"{hh} ساعات")
    wait = f"بعد {_mins(mins)}" if hh == 0 else f"بعد {hs}" + (f" و{_mins(mm)}" if mm else "")
    return [f"🕐 الماكرو: خارج دقائق الماكرو الآن. الماكرو القادم {_hm(nxt[0])} - {_hm(nxt[1])} ({wait})، "
            "ولا دخول خارج هذه الدقائق."]


# ------------------------------------------------------------------ التجميع
CTX: dict = {}      # آخر بيانات من التحليل (كل 15 دقيقة) + آخر سعر لحظي — للتنبيهات اللي معها شارت


def set_data(data: dict) -> None:
    CTX.update({k: data.get(k) for k in ("entry", "h4", "d1")})


def set_price(price: float) -> None:
    CTX["price"] = float(price)


def footer() -> str:
    """قسم «قواعدك الآن» يُضاف لكل رسالة معها شارت."""
    if CTX.get("entry") is None:
        return ""
    from core.sessions import BAGHDAD
    return section(CTX, pd.Timestamp.now(tz=BAGHDAD))


def section(data: dict, now: pd.Timestamp) -> str:
    df = data.get("entry")
    if df is None or len(df) < 60:
        return ""
    price = float(data.get("price") or df.close.iloc[-1])
    out = ["", "قواعدك الآن:"]
    for fn in (lambda: __import__("core.weekly_bias", fromlist=["lines"]).lines(data, now),
               lambda: __import__("core.daily_bias", fromlist=["lines"]).lines(data, now),
               lambda: __import__("core.m30_structure", fromlist=["lines"]).lines({**data, "price": price}, now),
               lambda: macro_lines(now)):
        try:
            out += fn()
        except Exception:
            pass
    return "\n".join(out) if len(out) > 2 else ""
