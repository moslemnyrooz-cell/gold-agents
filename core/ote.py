"""
قواعد ICT الإضافية (من استراتيجيتك):
  2) فيبوناتشي OTE على موجة الإزاحة: الدخول بين 0.62 و 0.79، و 0.705 لازم يطابق أوردر بلوك أو FVG أو ذيل 4 ساعات.
  3) دقائق الماكرو (ICT): أوقات نيويورك الثابتة، تتحول لبغداد تلقائياً (تتغير ساعة بالصيف).
"""
from __future__ import annotations

import pandas as pd

from core.sessions import BAGHDAD, NEW_YORK

OTE_LO, OTE_SWEET, OTE_HI = 0.62, 0.705, 0.79

# ماكرو ICT بتوقيت نيويورك (بغداد بالشتاء = نيويورك + 8 ساعات)
MACROS_NY = [("02:33", "03:00"), ("04:03", "04:30"), ("08:50", "09:10"), ("09:50", "10:10"),
             ("10:50", "11:10"), ("11:50", "12:10"), ("13:10", "13:40"), ("15:15", "15:45")]


# ------------------------------------------------------------------ 2) OTE
def fib_price(side: str, leg_hi: float, leg_lo: float, r: float) -> float:
    """نسبة الارتداد r من موجة الإزاحة. البيع: الموجة نازلة والارتداد يصعد من القاع."""
    rng = leg_hi - leg_lo
    return leg_lo + r * rng if side == "sell" else leg_hi - r * rng


def h4_wicks(h4: pd.DataFrame | None, side: str, before, n: int = 30, fresh: bool = False) -> list[tuple]:
    """
    ذيول شموع 4 ساعات المكتملة فقط (الشمعة الحالية ذيلها بعده يتغير): البيع = الذيل العلوي، الشراء = السفلي.
    fresh=True: نرجع بس الذيول اللي منتصفها (50%) ما انلمس بشموع 4 ساعات اللي بعدها.
    """
    if h4 is None or not len(h4):
        return []
    seg = h4[h4.index + pd.Timedelta(hours=4) <= pd.Timestamp(before)].tail(n)
    hi, lo = seg.high.values, seg.low.values
    out = []
    for i, (t, r) in enumerate(seg.iterrows()):
        top_body, bot_body = max(r.open, r.close), min(r.open, r.close)
        if side == "sell" and r.high > top_body:
            if fresh and i + 1 < len(seg) and hi[i + 1:].max() >= (top_body + r.high) / 2:
                continue
            out.append((float(top_body), float(r.high), f"ذيل 4 ساعات {t:%m-%d}"))
        elif side == "buy" and r.low < bot_body:
            if fresh and i + 1 < len(seg) and lo[i + 1:].min() <= (r.low + bot_body) / 2:
                continue
            out.append((float(r.low), float(bot_body), f"ذيل 4 ساعات {t:%m-%d}"))
    return out


def ote_check(side: str, leg_hi: float, leg_lo: float, zones: list[tuple], tol: float = 0.5) -> dict:
    """zones = [(bottom, top, name)]. يرجع ok + سعر 0.705 + حدود OTE + المنطقة المطابقة."""
    if leg_hi - leg_lo <= 0:
        return {"ok": False, "why": "موجة الإزاحة غير واضحة"}
    p62, p705, p79 = (fib_price(side, leg_hi, leg_lo, r) for r in (OTE_LO, OTE_SWEET, OTE_HI))
    lo, hi = min(p62, p79), max(p62, p79)
    match = next((z for z in zones if z[0] - tol <= p705 <= z[1] + tol), None)
    res = {"ok": match is not None, "entry": round(p705, 2), "zone": (round(lo, 2), round(hi, 2)),
           "eq": round((leg_hi + leg_lo) / 2, 2), "leg": (round(leg_lo, 2), round(leg_hi, 2)),
           "match": match[2] if match else None}
    res["why"] = (f"0.705 ({res['entry']}) يطابق {match[2]}" if match else
                  f"0.705 ({res['entry']}) لا يطابق أوردر بلوك أو FVG أو ذيل 4 ساعات")
    return res


# ------------------------------------------------------------------ 3) الماكرو
@__import__("functools").lru_cache(maxsize=64)
def _windows_for(day_key: str) -> tuple:
    return tuple(_macro_windows(pd.Timestamp(day_key, tz=NEW_YORK)))


def macro_windows_baghdad(day: pd.Timestamp) -> list[tuple]:
    return list(_windows_for(f"{pd.Timestamp(day).tz_convert(NEW_YORK):%Y-%m-%d}"))


def _macro_windows(day: pd.Timestamp) -> list[tuple]:
    """نوافذ الماكرو لليوم (بتوقيت بغداد) — تتحول من نيويورك فتتبع التوقيت الصيفي."""
    d = pd.Timestamp(day).tz_convert(NEW_YORK).normalize()
    out = []
    for a, b in MACROS_NY:
        for dd in (d - pd.Timedelta(days=1), d, d + pd.Timedelta(days=1)):
            # يوم تغيير التوقيت الصيفي: الساعة 2:33 ما موجودة بنيويورك → نزحفها للأمام بدل ما يطيح البوت
            s = pd.Timestamp(f"{dd:%Y-%m-%d} {a}").tz_localize(NEW_YORK, nonexistent="shift_forward",
                                                               ambiguous=True).tz_convert(BAGHDAD)
            e = pd.Timestamp(f"{dd:%Y-%m-%d} {b}").tz_localize(NEW_YORK, nonexistent="shift_forward",
                                                               ambiguous=True).tz_convert(BAGHDAD)
            out.append((s, e))
    return sorted(set(out))


def in_macro(t_start, t_end=None) -> tuple | None:
    """هل الفترة [t_start, t_end) تتقاطع مع ماكرو؟ (شمعة 15 دقيقة تُمرر ببدايتها ونهايتها)."""
    t_start = pd.Timestamp(t_start)
    t_end = pd.Timestamp(t_end) if t_end is not None else t_start + pd.Timedelta(minutes=1)
    for s, e in macro_windows_baghdad(t_start):
        if t_start < e and t_end > s:
            return (s, e)
    return None
