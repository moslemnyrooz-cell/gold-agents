"""
دراسة: ليش السعر يرتد من مناطق ويكسر مناطق ثانية؟

لكل لمسة لمستوى (قمة/قاع اليوم السابق، الجلسات، الأسبوع السابق، ذيول 4 ساعات، قمم/قيعان الهيكل، فجوات FVG)
نقيس من إغلاق شمعة اللمسة: شنو يصير أول، ارتداد 1.5 ATR لو كسر 1.5 ATR؟ (خلال 8 ساعات)
الحواجز متساوية بالاتجاهين، فالسوق العشوائي ينطي 50% مهما كان الوقت أو التذبذب.
(النسخة الأولى كانت تقيس حجم الارتداد من المستوى نفسه بوحدات ATR، وطلع أن فروق «السويب» و«لندن/نيويورك»
 تطلع بنفس الشكل حتى ببيانات عشوائية: خدعة قياس. لذلك تبدل القياس.)
كل الصفات محسوبة من الشموع المغلقة وقت اللمسة فقط.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from core.ote import in_macro
from core.zone_strength import passage, wilson


SESSIONS = {"cbdr": (2, 8), "asia": (9, 12), "london": (14, 17), "ny": (17, 20)}   # بتوقيت بغداد
LIQ = ("pdh", "pdl", "asia", "cbdr", "london", "ny", "pwh", "pwl")                  # مستويات السيولة اللي البوت يراقبها


def _atr(df, n=14):
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n, min_periods=n).mean()


def build_levels(df: pd.DataFrame) -> dict:
    """لكل يوم: المستويات المعروفة ببدايته (+ آسيا بعد 12:00)."""
    day = df.index.normalize()
    dly = df.groupby(day).agg(H=("high", "max"), L=("low", "min"))
    days = list(dly.index)
    out = {}
    for i, d in enumerate(days):
        lv = []
        if i >= 1:
            lv += [("pdh", "high", dly.H.iloc[i - 1], days[i - 1]), ("pdl", "low", dly.L.iloc[i - 1], days[i - 1])]
        for n in (20, 40, 60):
            if i >= n:
                seg = dly.iloc[i - n:i]
                lv += [(f"ipda{n}", "high", seg.H.max(), seg.H.idxmax()), (f"ipda{n}", "low", seg.L.min(), seg.L.idxmin())]
        wk0 = d - pd.Timedelta(days=d.day_of_week + 7)
        pw = dly[(dly.index >= wk0) & (dly.index < wk0 + pd.Timedelta(days=7))]
        if len(pw):
            lv += [("pwh", "high", pw.H.max(), pw.H.idxmax()), ("pwl", "low", pw.L.min(), pw.L.idxmin())]
        out[d] = lv
    return out


def study(df: pd.DataFrame, horizon: int = 32) -> pd.DataFrame:
    df = df[["open", "high", "low", "close"]].astype(float)
    a = _atr(df).values
    o, h, l, c = (df[x].values for x in ("open", "high", "low", "close"))
    n = len(df)
    idx = df.index
    days = idx.normalize()
    daily = build_levels(df)
    e200 = df.close.ewm(span=200).mean().values
    e50 = df.close.ewm(span=50).mean().values
    # قمم/قيعان الهيكل (3 يمين و3 يسار) تتأكد بعد 3 شموع
    sw_hi = (df.high == df.high.rolling(7, center=True).max()).values
    sw_lo = (df.low == df.low.rolling(7, center=True).min()).values
    active = []          # [kind, side, price, born_i, touches]
    rows = []
    cur_day = None
    day_lv = []
    sess_lv = []         # قمم/قيعان الجلسات (تبقى يومين مثل البوت)
    sess_done = set()
    wick_lv = []         # منتصف ذيول شموع 4 ساعات المكتملة (آخر 12 شمعة مثل البوت)
    from core.data import resample
    h4 = resample(df, "H4")
    h4_close = {tt + pd.Timedelta(hours=4): rr for tt, rr in h4.iterrows()}
    for t in range(210, n - horizon):
        if np.isnan(a[t]):
            continue
        A = a[t]
        if days[t] != cur_day:
            cur_day = days[t]
            day_lv = [[k, s, float(p), -1, 0] for k, s, p, _ in daily.get(cur_day, [])]
        for nm, (a0, b0) in SESSIONS.items():
            if idx[t].hour >= b0 and (cur_day, nm) not in sess_done:
                sess_done.add((cur_day, nm))
                m0 = t - 1
                while m0 >= 0 and days[m0] == cur_day and idx[m0].hour >= a0:
                    m0 -= 1
                lo_i = m0 + 1
                hi_i = t
                while hi_i > lo_i and idx[hi_i - 1].hour >= b0:
                    hi_i -= 1
                if hi_i - lo_i >= 8:
                    sess_lv += [[nm, "high", float(h[lo_i:hi_i].max()), t, 0], [nm, "low", float(l[lo_i:hi_i].min()), t, 0]]
        sess_lv = [x for x in sess_lv if t - x[3] < 192]
        rr = h4_close.get(idx[t])
        if rr is not None:               # شمعة 4 ساعات سكّرت هسه
            tb, bb = max(rr.open, rr.close), min(rr.open, rr.close)
            if rr.high - tb > 0.5:
                wick_lv.append(["h4wick", "high", float((tb + rr.high) / 2), t, 0])
            if bb - rr.low > 0.5:
                wick_lv.append(["h4wick", "low", float((bb + rr.low) / 2), t, 0])
        wick_lv = [x for x in wick_lv if t - x[3] < 192]
        # هيكل مؤكد جديد
        j = t - 3
        if sw_hi[j]:
            active.append(["swing", "high", float(h[j]), j, 0])
        if sw_lo[j]:
            active.append(["swing", "low", float(l[j]), j, 0])
        # FVG جديدة (تتكون عند إغلاق t)
        if l[t] - h[t - 2] >= 0.3 * A:
            active.append(["fvg", "low", float(l[t]), t, 0])      # حافة الفجوة الصاعدة = دعم
        if l[t - 2] - h[t] >= 0.3 * A:
            active.append(["fvg", "high", float(h[t]), t, 0])     # حافة الفجوة الهابطة = مقاومة
        active = [x for x in active if t - x[3] < 400][-60:]
        levels = day_lv + sess_lv + wick_lv + active
        prices = np.array([x[2] for x in levels]) if levels else np.array([])
        for lvl in levels:
            kind, side, p = lvl[0], lvl[1], lvl[2]
            tol = 0.1 * A
            if side == "high":
                touched = h[t] >= p - tol and h[t - 1] < p - tol and c[t - 1] < p
            else:
                touched = l[t] <= p + tol and l[t - 1] > p + tol and c[t - 1] > p
            if not touched:
                continue
            lvl[4] += 1
            sgn = -1 if side == "high" else 1            # الاتجاه المتوقع للارتداد
            # القياس يبدأ من إغلاق شمعة اللمسة (وقتها نعرف شنو صار)، وبحواجز متساوية بالاتجاهين:
            # هيج السوق العشوائي ينطي 50% بالضبط، وأي فرق عن 50% هو فرق حقيقي مو خدعة قياس.
            fh, fl = h[t + 1:t + horizon + 1], l[t + 1:t + horizon + 1]
            hold = passage(fh, fl, c[t], A, sgn, 1.5, 1.5)
            big = passage(fh, fl, c[t], A, sgn, 3.0, 1.5)
            if side == "high":
                react = "sweep" if (h[t] > p and c[t] < p) else "close" if c[t] >= p else "tap"
            else:
                react = "sweep" if (l[t] < p and c[t] > p) else "close" if c[t] <= p else "tap"
            near = int(((np.abs(prices - p) <= 0.3 * A)).sum()) - 1
            mom = abs(c[t - 1] - c[t - 5]) / A
            hr = idx[t].hour
            sess = ("cbdr" if 2 <= hr < 8 else "asia" if 9 <= hr < 12 else "london" if 14 <= hr < 17
                    else "ny" if 17 <= hr < 20 else "other")
            trend = 1 if (c[t] > e200[t] and e50[t] > e200[t]) else -1 if (c[t] < e200[t] and e50[t] < e200[t]) else 0
            pdh = next((x[2] for x in day_lv if x[0] == "pdh"), None)
            pdl = next((x[2] for x in day_lv if x[0] == "pdl"), None)
            pd_zone = None
            if pdh and pdl and pdh > pdl:
                pd_zone = "premium" if p > (pdh + pdl) / 2 else "discount"
            rows.append({
                "time": idx[t], "kind": "ipda" if kind.startswith("ipda") else kind,
                "ipda_n": int(kind[4:]) if kind.startswith("ipda") else 0, "side": side,
                "touch": min(lvl[4], 3), "react": react, "momentum": mom,
                "session": sess, "macro": in_macro(idx[t], idx[t] + pd.Timedelta(minutes=15)) is not None,
                "with_trend": (trend == sgn), "against_trend": (trend == -sgn), "confluence": min(near, 3),
                "pd_ok": (pd_zone == "premium" and side == "high") or (pd_zone == "discount" and side == "low"),
                "age_bars": (t - lvl[3]) if lvl[3] >= 0 else 96,
                "hold": {"hold": 1.0, "break": 0.0}.get(hold, np.nan), "big": {"hold": 1.0, "break": 0.0}.get(big, np.nan)})
        # المستويات المكسورة بإغلاق تنشال
        active = [x for x in active if not ((x[1] == "high" and c[t] > x[2] + 0.5 * A) or
                                            (x[1] == "low" and c[t] < x[2] - 0.5 * A))]
    return pd.DataFrame(rows)


REACT_AR = {"sweep": "سحب سيولة (ذيل خلف المستوى ثم إغلاق راجع)", "tap": "لمسة دون تجاوز المستوى",
            "close": "إغلاق خلف المستوى"}


def _stat(s: pd.DataFrame) -> dict:
    """hold = ارتد 1.5 ATR قبل ما يكسر 1.5 ATR (العشوائي 50%) · big = وصل 3 ATR قبل −1.5 ATR (العشوائي 33%)."""
    if "time" in s.columns:
        s = s.drop_duplicates("time")        # أكثر من مستوى بنفس الشمعة = حالة وحدة (حتى العدد ما ينتفخ)
    a, b = s.hold.dropna(), s.big.dropna()
    return {"n": int(len(a)), "hold": round(float(a.mean()), 3) if len(a) else None,
            "nb": int(len(b)), "big": round(float(b.mean()), 3) if len(b) else None}


def _tab(r: pd.DataFrame, col: str, labels: dict | None = None) -> list[str]:
    out = []
    for k, s in r.groupby(col):
        st = _stat(s)
        if st["n"] < 60:
            continue
        lo, hi = wilson(st["hold"], st["n"], 3.0)
        mark = "▲" if lo > 0.5 else "▼" if hi < 0.5 else "•"
        out.append((st["hold"], f"   {mark} {labels.get(k, k) if labels else k}: صمد {st['hold']:.0%} "
                                f"(بين {lo:.0%} و{hi:.0%}) · ارتداد كبير {st['big']:.0%} ({st['n']} لمسة)"))
    return [x[1] for x in sorted(out, reverse=True)]


def report(r: pd.DataFrame) -> str:
    b = _stat(r)
    L = [f"عدد اللمسات: {len(r)} · صمد {b['hold']:.0%} (العشوائي 50%) · ارتداد كبير {b['big']:.0%} (العشوائي 33%)",
         "▲ = أحسن من العشوائي بثقة · ▼ = أسوأ بثقة · • = لا فرق مؤكد", ""]
    r = r.copy()
    r["mom_b"] = pd.cut(r.momentum, [-1, 1, 2, 3, 99], labels=["هادئ <1", "1-2", "2-3", "سريع >3"]).astype(str)
    r["age_b"] = pd.cut(r.age_bars, [-1, 16, 96, 400, 99999], labels=["<4س", "4-24س", "1-4 أيام", "أقدم"]).astype(str)
    r["trend_b"] = np.where(r.with_trend, "مع الاتجاه", np.where(r.against_trend, "ضد الاتجاه", "بدون اتجاه"))
    r["kind2"] = np.where(r.kind == "ipda", "ipda" + r.ipda_n.astype(str), r.kind)
    sec = [("نوع المنطقة", "kind2", {"pdh": "قمة اليوم السابق", "pdl": "قاع اليوم السابق", "asia": "آسيا",
                                     "cbdr": "CBDR", "london": "لندن", "ny": "نيويورك", "h4wick": "منتصف ذيل 4 ساعات",
                                     "pwh": "قمة الأسبوع السابق", "pwl": "قاع الأسبوع السابق", "swing": "قمة/قاع هيكل 15د",
                                     "fvg": "حافة FVG", "ipda20": "IPDA 20", "ipda40": "IPDA 40", "ipda60": "IPDA 60"}),
           ("شكل التفاعل", "react", REACT_AR),
           ("رقم اللمسة", "touch", {1: "أول لمسة", 2: "ثاني لمسة", 3: "ثالث لمسة أو أكثر"}),
           ("سرعة الوصول (آخر ساعة بـ ATR)", "mom_b", None),
           ("الجلسة", "session", {"cbdr": "CBDR", "asia": "آسيا", "london": "لندن", "ny": "نيويورك", "other": "باقي الأوقات"}),
           ("الماكرو", "macro", {True: "ضمن الماكرو", False: "خارج الماكرو"}),
           ("الاتجاه العام", "trend_b", None),
           ("تراكب مناطق", "confluence", {0: "منطقة وحدة", 1: "منطقتين متقاربتين", 2: "3 مناطق", 3: "4 أو أكثر"}),
           ("Premium/Discount", "pd_ok", {True: "بيع من الغلاء / شراء من الرخص", False: "عكسها"}),
           ("عمر المستوى", "age_b", None)]
    for title, col, lab in sec:
        L.append(f"■ {title}:")
        L += _tab(r, col, lab)
        L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------ جدول «قوة المنطقة» للبوت
def build_table(r: pd.DataFrame) -> dict:
    """نسبة الصمود لكل تركيبة صفات (نوع المنطقة، شكل التفاعل، رقم اللمسة، الجلسة)."""
    r = r[r.kind.isin(LIQ + ("h4wick",))].copy()
    if r.empty:
        return {}
    r["grp"] = np.where(r.kind == "h4wick", "h4wick", "liq")
    cells = {}
    for keys in (["grp", "react", "touch", "session"], ["grp", "react", "touch"], ["grp", "react"], ["grp"]):
        for k, s in r.groupby(keys):
            k = k if isinstance(k, tuple) else (k,)
            cells["|".join(str(x) for x in k)] = _stat(s)
    for g, sg in r.groupby("grp"):
        for col, tag in (("session", "s"), ("touch", "t")):
            for k, s in sg.groupby(col):
                cells[f"{g}|{tag}:{k}"] = _stat(s)
    return {"base": _stat(r), "cells": cells}


def validate(r: pd.DataFrame, frac: float = 0.7) -> dict:
    """نبني الجدول على أول 70% من التاريخ ونفحص الدرجات على آخر 30% (بيانات ما شافها الجدول)."""
    from core.zone_strength import grade_of
    r = r[r.kind.isin(LIQ + ("h4wick",))].sort_values("time")
    cut = int(len(r) * frac)
    tab = build_table(r.iloc[:cut])
    test = r.iloc[cut:].copy()
    if not tab or test.empty:
        return {}
    test["grade"] = [grade_of(tab, {"grp": "h4wick" if x.kind == "h4wick" else "liq", "react": x.react,
                                    "touch": int(x.touch), "session": x.session})[0] for x in test.itertuples()]
    out = {g: _stat(s) for g, s in test.groupby("grade")}
    out["from"] = f"{test.time.iloc[0]:%Y-%m-%d}"
    out["to"] = f"{test.time.iloc[-1]:%Y-%m-%d}"
    return out


def save_table(df: pd.DataFrame) -> str:
    import json
    from core.zone_strength import TABLE
    r = study(df)
    tab = build_table(r)
    if not tab:
        return "no touches"
    tab["validation"] = validate(r)
    tab["built"] = f"{pd.Timestamp.now(tz='Asia/Baghdad'):%Y-%m-%d %H:%M}"
    tab["bars"] = int(len(df))
    tab["span"] = f"{df.index[0]:%Y-%m-%d} → {df.index[-1]:%Y-%m-%d}"
    TABLE.parent.mkdir(exist_ok=True)
    tmp = TABLE.with_suffix(".tmp")
    tmp.write_text(json.dumps(tab, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(TABLE)
    return f"zone table: {tab['base']['n']} touches"


def _history():
    from pathlib import Path
    from core.sessions import BAGHDAD
    p = Path(__file__).resolve().parent.parent / "reports" / "history_m15.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True).tz_convert(BAGHDAD)
    return df


def weekly(cfg: dict, now: pd.Timestamp) -> str:
    """بعطلة الأسبوع: نعيد بناء الجدول إذا التاريخ تحدّث (بعد التنقيب الأسبوعي)."""
    from pathlib import Path
    from core.zone_strength import TABLE
    hist = Path(__file__).resolve().parent.parent / "reports" / "history_m15.csv"
    if not hist.exists():
        return "no history"
    if TABLE.exists() and TABLE.stat().st_mtime >= hist.stat().st_mtime:
        return "table fresh"
    return save_table(_history())


if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from core.sessions import BAGHDAD
    p = Path(__file__).resolve().parent.parent / "reports" / "history_m15.csv"
    df = pd.read_csv(p, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True).tz_convert(BAGHDAD)
    if "table" in sys.argv:
        import json
        from core.zone_strength import TABLE
        print(save_table(df))
        t = json.loads(TABLE.read_text(encoding="utf-8"))
        print("BASE", t["base"])
        print("VALID", json.dumps(t["validation"], ensure_ascii=False))
        for k in sorted(t["cells"]):
            if k.count("|") <= 2:
                print(k, t["cells"][k])
        print(report(study(df)))
        sys.exit(0)
    r = study(df)
    r.to_csv(p.parent / "zone_study.csv", index=False)
    print(report(r))
