"""
فحص فكرة «النتيجة الكلية» (Master Score 0-100) المبنية على المؤشرات الفنية الجاهزة
(RSI + MACD + بولينجر + المتوسطات EMA على فريم الساعة واليومي) على تاريخ الذهب المحفوظ (شموع 5 دقائق).

  النتيجة ≥ 65 = إشارة شراء · ≤ 35 = إشارة بيع · بينهما انتظار.
  الإشارة = لحظة دخول النتيجة للمنطقة (شمعة ساعة مغلقة)، والدخول على افتتاح الشمعة التالية (بدون نظر للمستقبل).
  المؤشرات اليومية تُحسب من الأيام المكتملة فقط.

نسختان من النتيجة (لأن الفيديو لا يذكر الأوزان):
  trend  = كل المؤشرات «مع الزخم» (RSI فوق 50 صاعد، السعر أعلى البولينجر صاعد...)
  mixed  = المتوسطات والماكد مع الاتجاه، و RSI/بولينجر عكسية (تشبع بيع = شراء) — الأشهر في بوتات المؤشرات.

المقياسان:
  1) الاتجاه: هل تحرك السعر 1.5×ATR باتجاه الإشارة قبل 1.5×ATR عكسها (خلال 48 ساعة)؟ العشوائي = 50%.
  2) صفقة: وقف 1.5×ATR، هدف 2R، مهلة 48 ساعة (تُغلق على السعر عند انتهاء المهلة)، مع كلفة السبريد.
المقارنة («العادي»): نفس الصفقة بنفس الجهة لو دخلناها بأي ساعة من نفس الفترة (كل الساعات، بدون مؤشر) — حتى نفصل
فائدة المؤشر عن صعود الذهب العام. إذا المؤشر ما يفوق العادي بفرق مؤكد (z ≥ 3) وبالنصفين الزمنيين، فما عنده أفضلية.
الصفقات غير متداخلة: ما تنفتح إشارة جديدة وصفقة سابقة بعدها مفتوحة (مثل بوت يمسك صفقة وحدة).

التشغيل:  python -m agents.score_backtest [synthetic]
بدون أي طلب بيانات وبدون أي رسالة تيليجرام.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

REPORTS = ROOT / "reports"
OUT_TXT, OUT_CSV = REPORTS / "score_backtest.txt", REPORTS / "score_backtest.csv"
HORIZON = 576             # 48 ساعة على M5
K_ATR = 1.5
SPREAD = 0.3
BUY, SELL = 65.0, 35.0


# ------------------------------------------------------------------ المؤشرات
def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(c: pd.Series, n: int = 14) -> pd.Series:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def components(df: pd.DataFrame, long_ema: int | None) -> pd.DataFrame:
    """كل مكوّن بين −1 (هابط) و +1 (صاعد). نسختان لـ RSI والبولينجر: زخم (m) وعكسي (c)."""
    c = df.close
    r = rsi(c)
    macd = ema(c, 12) - ema(c, 26)
    hist = macd - macd.ewm(span=9, adjust=False, min_periods=9).mean()
    mid, sd = c.rolling(20).mean(), c.rolling(20).std(ddof=0)
    pb = (c - (mid - 2 * sd)) / (4 * sd).replace(0, np.nan)          # %B: 0 = الحد السفلي، 1 = العلوي
    e20, e50 = ema(c, 20), ema(c, 50)
    tr = np.where((c > e20) & (e20 > e50), 1.0, np.where((c < e20) & (e20 < e50), -1.0, 0.0))
    if long_ema:
        eL = ema(c, long_ema)
        tr = (tr + np.where(c > eL, 1.0, -1.0)) / 2
        tr = np.where(eL.isna(), np.nan, tr)
    out = pd.DataFrame({
        "rsi_m": ((r - 50) / 20).clip(-1, 1),
        "rsi_c": np.where(r < 30, 1.0, np.where(r > 70, -1.0, 0.0)),
        "macd": np.sign(hist) * (0.5 + 0.5 * (np.sign(macd) == np.sign(hist))),
        "bb_m": ((pb - 0.5) * 2).clip(-1, 1),
        "bb_c": np.where(pb < 0, 1.0, np.where(pb > 1, -1.0, 0.0)),
        "ema": tr,
    }, index=df.index)
    out.loc[r.isna() | hist.isna() | pb.isna() | e50.isna(), :] = np.nan
    return out


def frames(m5: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    h1 = m5.resample("1h").agg(agg).dropna()
    ny = m5.index.tz_convert("America/New_York").tz_localize(None)
    day = (ny - pd.Timedelta(hours=17)).normalize()                  # يوم التداول يبدأ 5 مساءً نيويورك
    d1 = m5.groupby(day).agg(agg).dropna()
    return h1, d1


def scores(m5: pd.DataFrame) -> pd.DataFrame:
    """جدول على إغلاق كل شمعة ساعة: النتيجتان + ATR الساعة. اليومي من الأيام المكتملة فقط."""
    h1, d1 = frames(m5)
    ch = components(h1, 200)
    cd = components(d1, None)
    close_t = h1.index + pd.Timedelta(hours=1)                       # لحظة إغلاق شمعة الساعة
    key = (close_t.tz_convert("America/New_York").tz_localize(None) - pd.Timedelta(hours=17)).normalize()
    pos = np.searchsorted(d1.index.values, key.values, side="left") - 1   # آخر يوم مكتمل قبل يوم الإشارة
    cdv = np.where((pos >= 0)[:, None], cd.values[np.clip(pos, 0, len(cd) - 1)], np.nan)
    cdf = pd.DataFrame(cdv, index=h1.index, columns=cd.columns)
    res = pd.DataFrame(index=h1.index)
    res["t"] = close_t
    res["atr"] = atr(h1).values
    for name, cols in (("trend", ["rsi_m", "macd", "bb_m", "ema"]), ("mixed", ["rsi_c", "macd", "bb_c", "ema"])):
        res[name] = 50 + 50 * (0.5 * ch[cols].mean(axis=1, skipna=False) + 0.5 * cdf[cols].mean(axis=1, skipna=False))
    return res.dropna()


# ------------------------------------------------------------------ الإشارات والنتائج
def signals(sc: pd.DataFrame, col: str, gap_h: int = 4) -> pd.DataFrame:
    s = sc[col].values
    state = np.where(s >= BUY, 1, np.where(s <= SELL, -1, 0))
    rows, last = [], {1: None, -1: None}
    for i in range(1, len(state)):
        st = state[i]
        if st != 0 and state[i - 1] != st:
            t = sc["t"].iloc[i]
            if last[st] is None or (t - last[st]) >= pd.Timedelta(hours=gap_h):
                rows.append((t, st, sc["atr"].iloc[i], s[i]))
            last[st] = t
    return pd.DataFrame(rows, columns=["t", "side", "atr", "score"])


class Sim:
    def __init__(self, m5: pd.DataFrame):
        self.ns = m5.index.as_unit("ns").asi8
        self.o, self.h, self.l, self.c = (m5[k].values for k in ("open", "high", "low", "close"))

    def entry_idx(self, t: pd.Timestamp) -> int:
        i = int(np.searchsorted(self.ns, pd.Timestamp(t).as_unit("ns").value, side="left"))
        if i >= len(self.ns) - 2 or self.ns[i] - pd.Timestamp(t).as_unit("ns").value > 15 * 60 * 10 ** 9:
            return -1                                                 # السوق مسكّر بعد الإشارة
        return i

    def run(self, t, side: int, a: float) -> dict | None:
        i = self.entry_idx(t)
        if i < 0 or not a > 0:
            return None
        e = self.o[i]
        j = min(len(self.h), i + HORIZON)
        hh, ll = self.h[i:j], self.l[i:j]
        d = K_ATR * a

        def first(mask):
            k = np.argmax(mask)
            return int(k) if mask[k] else 10 ** 9

        fav = first(hh >= e + d) if side > 0 else first(ll <= e - d)          # 1.5×ATR مع الإشارة
        adv = first(ll <= e - d) if side > 0 else first(hh >= e + d)          # 1.5×ATR ضدها (= الوقف)
        tp = first(hh >= e + 2 * d) if side > 0 else first(ll <= e - 2 * d)   # الهدف 2R
        direction = None if fav == adv == 10 ** 9 else bool(fav < adv)        # بنفس الشمعة = خطأ (تحفظاً)
        if adv <= tp and adv < 10 ** 9:
            R, x = -1.0, i + adv
        elif tp < 10 ** 9:
            R, x = 2.0, i + tp
        else:
            R, x = side * (self.c[j - 1] - e) / d, j - 1                      # انتهت المهلة: إغلاق على السعر
        return {"dir": direction, "R": R - SPREAD / d, "win": R == 2.0, "loss": R == -1.0, "i": i, "x": x}


def evaluate(sim: Sim, sig: pd.DataFrame, overlap: bool = False) -> pd.DataFrame:
    rows, busy = [], -1
    for t, side, a, s in sig.itertuples(index=False):
        r = sim.run(t, int(side), float(a))
        if r and (overlap or r["i"] > busy):
            busy = r["x"]
            rows.append({"t": t, "side": int(side), "atr": a, "score": s, **r})
    return pd.DataFrame(rows)


def base_all(sim: Sim, sc: pd.DataFrame) -> pd.DataFrame:
    """«العادي»: نفس الصفقة عند كل إغلاق ساعة، مرة شراء ومرة بيع (بدون أي مؤشر)."""
    rows = []
    for t, a, s1, s2 in sc[["t", "atr", "trend", "mixed"]].itertuples(index=False):
        for side in (1, -1):
            r = sim.run(t, side, float(a))
            if r:
                rows.append({"t": t, "side": side, "trend": s1, "mixed": s2, **r})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ الإحصاء والتقرير
def stat(d: pd.DataFrame) -> dict:
    if d is None or len(d) == 0:
        return {"n": 0}
    dd = d[d["dir"].notna()]
    return {"n": int(len(d)), "nd": int(len(dd)), "dir": float(dd["dir"].astype(float).mean()) if len(dd) else float("nan"),
            "win": float(d["win"].mean()), "loss": float(d["loss"].mean()), "R": float(d["R"].mean()),
            "sumR": float(d["R"].sum()), "sdR": float(d["R"].std(ddof=1)) if len(d) > 1 else float("nan")}


def baseline(ev: pd.DataFrame, base: pd.DataFrame) -> dict:
    """العادي بنفس خلطة الشراء/البيع مال الإشارات."""
    out, n = {"dir": 0.0, "R": 0.0, "win": 0.0}, 0
    for side in (1, -1):
        k = int((ev.side == side).sum())
        b = stat(base[base.side == side])
        if k and b.get("n"):
            n += k
            for key in out:
                out[key] += k * b[key]
    return {"n": n, "nd": n, **{k: (v / n if n else float("nan")) for k, v in out.items()}}


def z_dir(a: dict, b: dict) -> float:
    if not a.get("nd") or not b.get("nd"):
        return float("nan")
    p0 = b["dir"]
    return (a["dir"] - p0) / np.sqrt(max(p0 * (1 - p0), 1e-9) / a["nd"])


def z_R(a: dict, b: dict) -> float:
    if not a.get("n") or not b.get("n") or not a["sdR"] > 0:
        return float("nan")
    return (a["R"] - b["R"]) / (a["sdR"] / np.sqrt(a["n"]))


def _row(name: str, a: dict, b: dict) -> str:
    if not a.get("n"):
        return f"- {name}: لا توجد إشارات."
    return (f"- {name}: {a['n']} صفقة · الاتجاه صح {a['dir']:.0%} (العادي {b['dir']:.0%}، z={z_dir(a, b):+.1f}) · "
            f"ربح {a['win']:.0%} (العادي {b['win']:.0%}) · المعدل {a['R']:+.2f}R للصفقة "
            f"(العادي {b['R']:+.2f}R، z={z_R(a, b):+.1f}) · المجموع {a['sumR']:+.0f}R")


def buckets(base: pd.DataFrame, col: str) -> list[str]:
    """هل كلما ارتفعت النتيجة زاد احتمال الصعود؟ (كل الساعات، صفقة شراء افتراضية)"""
    b = base[(base.side == 1) & base["dir"].notna()]
    out = []
    for lo, hi in ((0, 20), (20, 35), (35, 50), (50, 65), (65, 80), (80, 101)):
        d = b[(b[col] >= lo) & (b[col] < hi)]
        if len(d) >= 30:
            out.append(f"  النتيجة {lo}-{min(hi, 100)}: {len(d)} ساعة · صعد أولاً {d['dir'].astype(float).mean():.0%} · "
                       f"معدل صفقة الشراء {d['R'].mean():+.2f}R")
        else:
            out.append(f"  النتيجة {lo}-{min(hi, 100)}: {len(d)} ساعة (قليل)")
    return out


def analyse(m5: pd.DataFrame, log=print) -> tuple[str, pd.DataFrame]:
    sc = scores(m5)
    sim = Sim(m5)
    L = ["فحص «النتيجة الكلية» (مؤشرات RSI + MACD + بولينجر + EMA على الساعة واليومي)",
         f"الفترة: {sc['t'].iloc[0]:%Y-%m-%d} إلى {sc['t'].iloc[-1]:%Y-%m-%d} · {len(sc)} شمعة ساعة · "
         f"السعر من {m5.close.iloc[0]:.0f} إلى {m5.close.iloc[-1]:.0f}", ""]
    base = base_all(sim, sc)
    cut = sc["t"].quantile(0.7)
    bb = base[base.side == 1]
    L += [f"العادي (شراء بأي ساعة): صعد أولاً {stat(bb)['dir']:.0%} · ربح {stat(bb)['win']:.0%} · المعدل {stat(bb)['R']:+.2f}R"
          f" — هذا صعود الذهب العام، وأي مؤشر لازم يفوقه.", ""]
    allrows = []
    for col, title in (("trend", "النسخة 1 — كل المؤشرات مع الزخم"),
                       ("mixed", "النسخة 2 — المتوسطات والماكد مع الاتجاه، RSI والبولينجر عكسية")):
        sig = signals(sc, col)
        ev = evaluate(sim, sig)
        log(f"{col}: {len(sig)} signals, {len(ev)} trades")
        share = float(((sc[col] >= BUY) | (sc[col] <= SELL)).mean())
        L += [title, f"(النتيجة خارج 35-65 في {share:.0%} من الوقت · {len(sig)} إشارة، منها {len(ev)} صفقة غير متداخلة)"]
        if len(ev) == 0:
            L += ["- لا توجد إشارات.", ""]
            continue
        for name, e, p in (("الكل", ev, base), ("شراء", ev[ev.side > 0], base), ("بيع", ev[ev.side < 0], base),
                           ("أول 70% من الفترة", ev[ev.t <= cut], base[base.t <= cut]),
                           ("آخر 30% من الفترة", ev[ev.t > cut], base[base.t > cut])):
            L.append(_row(name, stat(e), baseline(e, p)) if len(e) else f"- {name}: لا توجد صفقات.")
        L += ["هل النتيجة الأعلى = صعود أكثر؟"] + buckets(base, col) + [""]
        allrows.append(ev.assign(version=col))
    L += ["كيف أقرأ؟",
          "• «الاتجاه صح» = السعر تحرك 1.5×ATR مع الإشارة قبل ما يتحرك مثلها ضدها. «العادي» = نفس الصفقة بأي ساعة بدون مؤشر.",
          "• z = قوة الفرق عن العادي. أقل من 3 = ممكن يكون صدفة (خصوصاً أننا فحصنا أكثر من نسخة).",
          "• صفقة بهدف 2R تحتاج ربح أكثر من 33% حتى تتعادل."]
    return "\n".join(L), (pd.concat(allrows) if allrows else pd.DataFrame())


if __name__ == "__main__":
    from agents import cisd_backtest as bt
    if len(sys.argv) > 1 and sys.argv[1] == "synthetic":
        m5 = bt.synthetic(days=int(sys.argv[2]) if len(sys.argv) > 2 else 400, seed=3)
    else:
        m5 = bt.load_m5()
        if m5 is None:
            sys.exit("no history: run python -m agents.cisd_backtest fetch")
    txt, df = analyse(m5)
    if not (len(sys.argv) > 1 and sys.argv[1] == "synthetic"):
        REPORTS.mkdir(exist_ok=True)
        OUT_TXT.write_text(txt, encoding="utf-8")
        df.to_csv(OUT_CSV, index=False)
    print(txt)
