"""
محرك ICT — يحوّل كل مفهوم في التشيك ليست إلى حساب رقمي دقيق.

لماذا كود ثابت وليس ذكاء اصطناعي هنا؟ لأن تحديد القمم والقيعان والفجوات عملية حسابية؛
الكود يعطي نفس النتيجة كل مرة وبدون "تخمين"، والذكاء الاصطناعي يأتي بعده ليشرح ويربط مع الأخبار.

كل الدوال تعمل فقط على الشموع المغلقة (لا تنظر للمستقبل) حتى يكون الباك تست صادقًا.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

import numpy as np
import pandas as pd


# ---------------------------------------------------------------- أدوات عامة
def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n, min_periods=1).mean()


@dataclass
class Swing:
    kind: str          # "high" أو "low"
    i: int             # رقم الشمعة
    time: pd.Timestamp
    price: float
    confirmed_at: int  # رقم الشمعة التي تأكدت عندها القمة/القاع (i + right)


def find_swings(df: pd.DataFrame, left: int = 3, right: int = 3) -> list[Swing]:
    """قمة = أعلى من left شمعة قبلها و right شمعة بعدها (والعكس للقاع)."""
    h, l = df.high.values, df.low.values
    out: list[Swing] = []
    for i in range(left, len(df) - right):
        if h[i] > h[i - left:i].max() and h[i] >= h[i + 1:i + right + 1].max():
            out.append(Swing("high", i, df.index[i], float(h[i]), i + right))
        if l[i] < l[i - left:i].min() and l[i] <= l[i + 1:i + right + 1].min():
            out.append(Swing("low", i, df.index[i], float(l[i]), i + right))
    return out


# ---------------------------------------------------------------- الخطوة 1: الاتجاه (BOS / CHoCH)
@dataclass
class StructureEvent:
    kind: str       # "BOS" أو "CHoCH"
    direction: str  # "bull" أو "bear"
    i: int
    time: pd.Timestamp
    level: float


def market_structure(df: pd.DataFrame, swings: list[Swing]) -> dict:
    """
    BOS  = كسر بنية مع الاتجاه (استمرار).
    CHoCH = أول كسر عكس الاتجاه (تغيّر محتمل).
    الكسر يُحسب بإغلاق الشمعة فقط، لا بالفتيل.
    """
    c = df.close.values
    by_conf: dict[int, list[Swing]] = {}
    for s in swings:
        by_conf.setdefault(s.confirmed_at, []).append(s)

    trend = "range"
    last_high = last_low = None
    high_broken = low_broken = True
    events: list[StructureEvent] = []
    for j in range(len(df)):
        for s in by_conf.get(j, []):
            if s.kind == "high":
                last_high, high_broken = s, False
            else:
                last_low, low_broken = s, False
        if last_high is not None and not high_broken and c[j] > last_high.price:
            kind = "CHoCH" if trend == "bear" else "BOS"
            events.append(StructureEvent(kind, "bull", j, df.index[j], last_high.price))
            trend, high_broken = "bull", True
        if last_low is not None and not low_broken and c[j] < last_low.price:
            kind = "CHoCH" if trend == "bull" else "BOS"
            events.append(StructureEvent(kind, "bear", j, df.index[j], last_low.price))
            trend, low_broken = "bear", True

    highs = [s for s in swings if s.kind == "high"][-3:]
    lows = [s for s in swings if s.kind == "low"][-3:]
    hh = len(highs) >= 2 and highs[-1].price > highs[-2].price
    hl = len(lows) >= 2 and lows[-1].price > lows[-2].price
    lh = len(highs) >= 2 and highs[-1].price < highs[-2].price
    ll = len(lows) >= 2 and lows[-1].price < lows[-2].price
    if hh and hl:
        seq = "قمم وقيعان مرتفعة (HH/HL)"
    elif lh and ll:
        seq = "قمم وقيعان منخفضة (LH/LL)"
    else:
        seq = "قمم وقيعان متداخلة"
    return {"trend": trend, "events": events, "last_event": events[-1] if events else None,
            "sequence": seq, "last_high": last_high, "last_low": last_low}


# ---------------------------------------------------------------- الخطوة 2: السيولة (Equal Highs/Lows)
@dataclass
class LiquidityPool:
    side: str                 # "high" (سيولة فوق) أو "low" (سيولة تحت)
    level: float
    touches: int
    first_i: int
    last_i: int
    source: str               # EQH / EQL / swing / asia / PDH / PDL / range
    status: str = "intact"    # intact / swept / broken
    status_i: int | None = None
    scope: str = "internal"   # internal / external
    times: list = field(default_factory=list)


def equal_levels(df: pd.DataFrame, swings: list[Swing], tol: float, upto: int | None = None) -> list[LiquidityPool]:
    """
    قمم/قيعان متساوية = لمستين أو أكثر عند نفس المستوى تقريبًا (ضمن tol دولار) بدون كسر بينها.
    هنا تتجمع أوامر وقف الخسارة = سيولة يستهدفها السعر.
    """
    upto = len(df) if upto is None else upto
    pools: list[LiquidityPool] = []
    for kind in ("high", "low"):
        pts = [s for s in swings if s.kind == kind and s.confirmed_at < upto]
        used: set[int] = set()
        for a_idx in range(len(pts) - 1, -1, -1):  # من الأحدث للأقدم
            if a_idx in used:
                continue
            group = [pts[a_idx]]
            for b_idx in range(a_idx - 1, -1, -1):
                if b_idx in used:
                    continue
                b = pts[b_idx]
                ref = np.mean([g.price for g in group])
                if abs(b.price - ref) <= tol:
                    # يجب ألا يكون السعر أغلق خلف المستوى بين اللمستين
                    seg = df.close.values[b.i:group[-1].i + 1]
                    lvl = max(g.price for g in group + [b]) if kind == "high" else min(g.price for g in group + [b])
                    if (kind == "high" and seg.max() <= lvl + tol) or (kind == "low" and seg.min() >= lvl - tol):
                        group.append(b)
                        used.add(b_idx)
            if len(group) >= 2:
                used.add(a_idx)
                lvl = max(g.price for g in group) if kind == "high" else min(g.price for g in group)
                pools.append(LiquidityPool(kind, round(lvl, 2), len(group), min(g.i for g in group),
                                           max(g.i for g in group), "EQH" if kind == "high" else "EQL",
                                           times=sorted(g.time for g in group)))
    return pools


def single_swing_pools(swings: list[Swing], upto: int, last_n: int = 4) -> list[LiquidityPool]:
    out = []
    for kind in ("high", "low"):
        pts = [s for s in swings if s.kind == kind and s.confirmed_at < upto][-last_n:]
        for s in pts:
            out.append(LiquidityPool(kind, round(s.price, 2), 1, s.i, s.i, "swing", times=[s.time]))
    return out


def update_pool_status(df: pd.DataFrame, pool: LiquidityPool, tol: float, upto: int | None = None) -> None:
    """هل السيولة ما زالت موجودة، أم سُحبت (فتيل ثم رجوع)، أم كُسرت فعليًا (إغلاق خلفها)؟"""
    upto = len(df) if upto is None else upto
    h, l, c = df.high.values, df.low.values, df.close.values
    pool.status, pool.status_i = "intact", None
    for j in range(pool.last_i + 1, upto):
        if pool.side == "high":
            if c[j] > pool.level + tol:
                pool.status, pool.status_i = "broken", j
                return
            if h[j] > pool.level and pool.status == "intact":
                pool.status, pool.status_i = "swept", j
        else:
            if c[j] < pool.level - tol:
                pool.status, pool.status_i = "broken", j
                return
            if l[j] < pool.level and pool.status == "intact":
                pool.status, pool.status_i = "swept", j


# ---------------------------------------------------------------- الخطوة 3: دعم ومقاومة تاريخية
def historical_sr(frames: list[tuple[pd.DataFrame, int]], tol: float) -> list[dict]:
    """
    مستويات تكرر عليها رد فعل (قمة أو قاع) أكثر من مرة خلال أسابيع/أشهر.
    frames = [(D1, 1), (H4, 3)] → قمم وقيعان اليومي والأربع ساعات مع قوة كل واحد.
    """
    pts = []
    for df, n in frames:
        if df is not None and len(df) > 2 * n + 1:
            pts += find_swings(df, n, n)
    pts.sort(key=lambda s: s.price)
    levels: list[dict] = []
    for s in pts:
        if levels and abs(s.price - levels[-1]["level"]) <= tol:
            L = levels[-1]
            L["prices"].append(s.price)
            L["times"].append(s.time)
            L["level"] = float(np.mean(L["prices"]))
        else:
            levels.append({"level": s.price, "prices": [s.price], "times": [s.time]})
    out = []
    for L in levels:
        # لمستان بنفس اليوم لا تُحسبان مرتين
        days = {t.date() for t in L["times"]}
        out.append({"level": round(L["level"], 2), "touches": len(days),
                    "last_time": max(L["times"]), "first_time": min(L["times"]),
                    "days": sorted(days)})
    return [x for x in out if x["touches"] >= 2]


def nearest_sr(sr: list[dict], price: float, max_dist: float, before: pd.Timestamp | None = None) -> dict | None:
    """before = لا نحسب إلا اللمسات التي حصلت قبل هذا الوقت (حتى لا يرى الباك تست المستقبل)."""
    if before is not None:
        lim = (before - pd.Timedelta(days=1)).date()
        sr = [{**x, "touches": sum(1 for d in x["days"] if d < lim)} for x in sr]
        sr = [x for x in sr if x["touches"] >= 2]
    cands = [x for x in sr if abs(x["level"] - price) <= max_dist]
    return min(cands, key=lambda x: abs(x["level"] - price)) if cands else None


# ---------------------------------------------------------------- مفاهيم: FVG و Order Block و Premium/Discount
@dataclass
class FVG:
    direction: str  # bull / bear
    i: int          # الشمعة الوسطى
    top: float
    bottom: float
    time: pd.Timestamp
    filled: bool = False


def find_fvgs(df: pd.DataFrame, start: int, end: int, min_size: float) -> list[FVG]:
    """فجوة بين فتيل الشمعة 1 وفتيل الشمعة 3 بدون أي تداخل (وحجمها ≥ min_size حتى لا نعدّ الفراغات الصغيرة)."""
    h, l = df.high.values, df.low.values
    out = []
    for i in range(max(start, 1), min(end, len(df) - 1)):
        if l[i + 1] > h[i - 1] and l[i + 1] - h[i - 1] >= min_size:
            out.append(FVG("bull", i, float(l[i + 1]), float(h[i - 1]), df.index[i]))
        if h[i + 1] < l[i - 1] and l[i - 1] - h[i + 1] >= min_size:
            out.append(FVG("bear", i, float(l[i - 1]), float(h[i + 1]), df.index[i]))
    return out


def fvg_filled(df: pd.DataFrame, g: FVG, upto: int) -> bool:
    seg = df.iloc[g.i + 2:upto]
    if seg.empty:
        return False
    return bool(seg.low.min() <= g.bottom) if g.direction == "bull" else bool(seg.high.max() >= g.top)


def find_order_block(df: pd.DataFrame, disp_start: int, direction: str, search_back: int = 6) -> dict | None:
    """آخر شمعة عكسية قبل الحركة الاندفاعية مباشرة."""
    o, c = df.open.values, df.close.values
    for k in range(disp_start - 1, max(disp_start - 1 - search_back, -1), -1):
        if (direction == "bull" and c[k] < o[k]) or (direction == "bear" and c[k] > o[k]):
            return {"i": k, "time": df.index[k], "top": float(df.high.values[k]),
                    "bottom": float(df.low.values[k]), "direction": direction}
    return None


def premium_discount(range_high: float, range_low: float, price: float) -> dict:
    eq = (range_high + range_low) / 2
    pct = (price - range_low) / (range_high - range_low) * 100 if range_high > range_low else 50
    zone = "premium" if price > eq else "discount"
    return {"high": round(range_high, 2), "low": round(range_low, 2), "eq": round(eq, 2),
            "pct": round(pct, 1), "zone": zone}


def dealing_range(swings: list[Swing], df: pd.DataFrame, upto: int) -> tuple[float, float]:
    """نطاق التداول الحالي = آخر قمة وقاع مؤكدين على فريم الاتجاه (يتمدد إذا تجاوزهما السعر)."""
    hs = [s for s in swings if s.kind == "high" and s.confirmed_at < upto]
    ls = [s for s in swings if s.kind == "low" and s.confirmed_at < upto]
    seg = df.iloc[:upto]
    hi = hs[-1].price if hs else seg.high.max()
    lo = ls[-1].price if ls else seg.low.min()
    if hs and ls:
        since = min(hs[-1].i, ls[-1].i)
        hi = max(hi, seg.high.values[since:].max())
        lo = min(lo, seg.low.values[since:].min())
    return float(hi), float(lo)


# ---------------------------------------------------------------- الخطوة 5 و 6: الكسر الوهمي + شمعة التأكيد
@dataclass
class Sweep:
    pool: LiquidityPool
    i: int
    time: pd.Timestamp
    extreme: float     # أعلى فتيل (للبيع) أو أدنى فتيل (للشراء) — مكان الوقف
    excess: float      # كم تجاوز المستوى بالدولار
    trade_side: str    # sell إذا سُحبت سيولة علوية، buy إذا سُحبت سفلية


def detect_sweep_at(df: pd.DataFrame, j: int, pool: LiquidityPool, atr_j: float, max_excess_atr: float) -> Sweep | None:
    """
    كسر وهمي = فتيل يتجاوز المستوى بفارق بسيط ثم يُغلق داخله (نفس الشمعة أو التي بعدها).
    إذا أغلقت شمعتان خارج المستوى بقوة = كسر حقيقي وليس وهمي.
    """
    h, l, c = df.high.values, df.low.values, df.close.values
    if pool.side == "high" and h[j] > pool.level:
        excess = h[j] - pool.level
        closed_back = c[j] < pool.level
        if closed_back and excess <= max_excess_atr * atr_j:
            return Sweep(pool, j, df.index[j], float(h[j]), round(float(excess), 2), "sell")
    if pool.side == "low" and l[j] < pool.level:
        excess = pool.level - l[j]
        closed_back = c[j] > pool.level
        if closed_back and excess <= max_excess_atr * atr_j:
            return Sweep(pool, j, df.index[j], float(l[j]), round(float(excess), 2), "buy")
    return None


def two_candle_sweep(df: pd.DataFrame, j: int, pool: LiquidityPool, atr_j: float, max_excess_atr: float) -> Sweep | None:
    """شمعة تغلق خارج المستوى بفارق بسيط، والتي بعدها مباشرة تغلق داخله = كسر وهمي أيضًا."""
    if j < 1:
        return None
    h, l, c = df.high.values, df.low.values, df.close.values
    p = j - 1
    if pool.side == "high" and c[p] > pool.level and c[j] < pool.level:
        ext = max(h[p], h[j])
        if ext - pool.level <= max_excess_atr * atr_j:
            return Sweep(pool, j, df.index[j], float(ext), round(float(ext - pool.level), 2), "sell")
    if pool.side == "low" and c[p] < pool.level and c[j] > pool.level:
        ext = min(l[p], l[j])
        if pool.level - ext <= max_excess_atr * atr_j:
            return Sweep(pool, j, df.index[j], float(ext), round(float(pool.level - ext), 2), "buy")
    return None


@dataclass
class Displacement:
    start: int
    end: int
    time: pd.Timestamp
    move: float
    broke_level: float
    candles: int


def find_displacement(df: pd.DataFrame, sweep_i: int, side: str, atr_s: pd.Series, base_level: float,
                      within: int, body_atr: float, min_body_ratio: float, upto: int) -> Displacement | None:
    """
    شمعة تأكيد = شمعة جسم كبير (≥ body_atr × ATR) أو سلسلة 2-3 شموع قوية باتجاه الصفقة،
    تُغلق بوضوح خلف هيكل القاعدة (base_level = آخر قاع داخلي للبيع / آخر قمة داخلية للشراء).
    """
    o, h, l, c = df.open.values, df.high.values, df.low.values, df.close.values
    last = min(sweep_i + within, upto - 1)
    for k in range(sweep_i, last + 1):
        a = atr_s.values[k]
        for n in (1, 2, 3):
            s = k - n + 1
            if s < sweep_i:
                continue
            bodies = c[s:k + 1] - o[s:k + 1]
            ranges = np.maximum(h[s:k + 1] - l[s:k + 1], 1e-9)
            dir_ok = (bodies < 0).all() if side == "sell" else (bodies > 0).all()
            ratio_ok = (np.abs(bodies) / ranges >= min_body_ratio).all()
            move = abs(c[k] - o[s])
            need = body_atr * a * (1 if n == 1 else 1.4)
            breaks = c[k] < base_level if side == "sell" else c[k] > base_level
            if dir_ok and ratio_ok and move >= need and breaks:
                return Displacement(s, k, df.index[k], round(float(move), 2), round(float(base_level), 2), n)
    return None


def to_dict(obj) -> dict:
    d = asdict(obj)
    for k, v in list(d.items()):
        if isinstance(v, pd.Timestamp):
            d[k] = v.isoformat()
    return d
