"""
قاعدة السياق الأسبوعي (Weekly Bias) — من قواعدك (11 نوفمبر 2026):
  1) هدف السيولة: قمة/قاع الأسبوع السابق لم يُلمس بعد، أو فجوة أسبوعية (FVG) غير معبأة بالاتجاه.
  2) تلاعب بداية الأسبوع (Judas، الاثنين/الثلاثاء): السعر يتداول عكس الاتجاه خلف افتتاح الأسبوع
     (منتصف ليل نيويورك يوم الاثنين) ويسحب قاع/قمة الأسبوع الماضي.
  3) التأكيد اليومي: إغلاق جسم شمعة يومية يكسر قمة/قاع الشمعة اليومية اللي قبلها بالاتجاه الجديد.
  4) التوسّع: الأربعاء والخميس (للمعلومة).
صاعد/هابط «مؤكد» فقط إذا تحققت 1 + 2 + 3. غير ذلك: مبدئي أو غير محسوم.
"""
from __future__ import annotations

import pandas as pd

from core.daily_bias import _f, _tday
from core.sessions import NEW_YORK

DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def _weekly_fvg(wk: pd.DataFrame, side: str, price: float):
    """فجوة أسبوعية غير معبأة باتجاه الهدف: فوق السعر للصاعد، تحته للهابط."""
    h, l = wk.high.values, wk.low.values
    for i in range(len(wk) - 1, 1, -1):
        if side == "buy" and h[i] < l[i - 2] and h[i] > price:          # فجوة هابطة فوق السعر
            if not len(h[i + 1:]) or h[i + 1:].max() < l[i - 2]:
                return float(h[i]), float(l[i - 2])
        if side == "sell" and l[i] > h[i - 2] and l[i] < price:          # فجوة صاعدة تحت السعر
            if not len(l[i + 1:]) or l[i + 1:].min() > h[i - 2]:
                return float(h[i - 2]), float(l[i])
    return None


def compute(data: dict, now: pd.Timestamp) -> dict:
    df, d1 = data.get("entry"), data.get("d1")
    res = {"status": "none", "side": None, "steps": {}}
    if df is None or len(df) < 200:
        return res
    price = float(data.get("price") or df.close.iloc[-1])
    td = _tday(df.index)
    today = td[-1]
    wk0 = today - pd.Timedelta(days=today.day_of_week)                  # اثنين هذا الأسبوع
    this = df[td >= wk0]
    tdw = td[td >= wk0]
    days = this.groupby(tdw).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"))
    # الأسبوع السابق: من الشموع اليومية إذا متوفرة، وإلا من شموع 15 دقيقة
    src = d1 if d1 is not None and len(d1) >= 10 else None
    if src is not None:
        k = _tday(src.index) if src.index.tz is not None else src.index.normalize()
        prev = src[(k >= wk0 - pd.Timedelta(days=7)) & (k < wk0)]
        wkl = src.groupby(k - pd.to_timedelta(k.dayofweek, unit="D")).agg(high=("high", "max"), low=("low", "min"))
        wkl = wkl[wkl.index < wk0]
    else:
        prev = df[(td >= wk0 - pd.Timedelta(days=7)) & (td < wk0)]
        wkl = pd.DataFrame()
    if not len(prev) or not len(this):
        return res
    pwh, pwl = float(prev.high.max()), float(prev.low.min())
    t_open = pd.Timestamp(f"{wk0:%Y-%m-%d} 00:00", tz=NEW_YORK).tz_convert(df.index.tz)
    after = this[this.index >= t_open]
    w_open = float(after.open.iloc[0]) if len(after) else float(this.open.iloc[0])
    early = this[tdw.dayofweek <= 1]                                    # الاثنين والثلاثاء
    done = days.iloc[:-1] if len(days) > 1 else days.iloc[:0]           # الأيام المكتملة هذا الأسبوع
    res.update(pwh=pwh, pwl=pwl, open=w_open, price=price, weekday=int(today.day_of_week))
    best = None
    for side in ("buy", "sell"):
        up = side == "buy"
        s = {}
        untouched = float(this.high.max()) < pwh if up else float(this.low.min()) > pwl
        fvg = _weekly_fvg(wkl, side, price) if len(wkl) >= 3 else None
        s["target"] = ("level", pwh if up else pwl) if untouched else (("fvg", fvg) if fvg else None)
        j = None
        if len(early):
            ext = float(early.low.min()) if up else float(early.high.max())
            if (ext < w_open and ext < pwl) if up else (ext > w_open and ext > pwh):
                j = {"extreme": ext, "time": early.low.idxmin() if up else early.high.idxmax()}
        s["judas"] = j
        shift = None
        if j is not None and len(done):
            jd = _tday(pd.DatetimeIndex([j["time"]]))[0]
            for i in range(len(done)):
                if done.index[i] < jd:
                    continue
                ref = (done.iloc[i - 1] if i >= 1 else None)
                if ref is None and src is not None and len(prev):
                    ref = prev.iloc[-1]                                  # الاثنين: نقارن مع جمعة الأسبوع السابق
                if ref is None:
                    continue
                c, o = float(done.close.iloc[i]), float(done.open.iloc[i])
                if (c > float(ref.high) and c > o) if up else (c < float(ref.low) and c < o):
                    shift = {"day": done.index[i], "close": c, "level": float(ref.high if up else ref.low)}
                    break
        s["shift"] = shift
        s["status"] = "confirmed" if (s["target"] and j and shift) else "initial" if (s["target"] and j) else "none"
        res["steps"][side] = s
        rank = {"confirmed": 2, "initial": 1, "none": 0}[s["status"]]
        if rank and (best is None or rank > best[0] or (rank == best[0] and j["time"] > best[2])):
            best = (rank, side, j["time"])
    if best:
        res.update(side=best[1], status=res["steps"][best[1]]["status"])
    return res


def lines(data: dict, now: pd.Timestamp) -> list[str]:
    r = compute(data, now)
    if "pwh" not in r:
        return []
    if r["status"] == "none":
        return [f"📅 اتجاه الأسبوع: غير محسوم — لم يحدث تلاعب بداية الأسبوع (سحب قمة {_f(r['pwh'])} أو قاع {_f(r['pwl'])} "
                f"الأسبوع السابق يوم الاثنين/الثلاثاء)، أو أن الهدف المقابل لُمس."]
    up = r["side"] == "buy"
    s = r["steps"][r["side"]]
    d_ar = "صاعد" if up else "هابط"
    L = [f"📅 اتجاه الأسبوع: {d_ar} — " + ("مؤكد ✅" if r["status"] == "confirmed" else "مبدئي فقط (بانتظار التأكيد اليومي)")]
    t = s["target"]
    L.append("   1) هدف السيولة: " + (f"{'قمة' if up else 'قاع'} الأسبوع السابق {_f(t[1])} لم {'تُلمس' if up else 'يُلمس'} ✅"
                                      if t[0] == "level" else f"فجوة أسبوعية غير معبأة {_f(t[1][0])}-{_f(t[1][1])} ✅"))
    j = s["judas"]
    L.append(f"   2) تلاعب بداية الأسبوع: السعر {'نزل تحت' if up else 'صعد فوق'} افتتاح الأسبوع {_f(r['open'])} وسحب "
             f"{'قاع' if up else 'قمة'} الأسبوع السابق {_f(r['pwl'] if up else r['pwh'])} يوم {DAYS[j['time'].day_of_week]} ✅")
    sh = s["shift"]
    L.append(f"   3) التأكيد اليومي: شمعة يوم {DAYS[sh['day'].day_of_week]} أُغلقت بجسمها {'فوق' if up else 'تحت'} {_f(sh['level'])} ✅"
             if sh else f"   3) التأكيد اليومي: لم تُغلق بعد شمعة يومية بجسمها {'فوق قمة' if up else 'تحت قاع'} اليوم الذي قبلها ❌")
    if r["weekday"] in (2, 3):
        L.append("   4) اليوم من أيام التوسّع المتوقعة (الأربعاء/الخميس).")
    return L
