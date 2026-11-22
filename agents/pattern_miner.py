"""
مكتشف الأنماط (Pattern Miner) — نظام منفصل تماماً عن قواعد CISD.

الفكرة:
  1) نجيب تاريخ الذهب (فريم 15 دقيقة، حوالي سنتين) من Twelve Data ونحفظه.
  2) لكل شمعة نسجّل «أحداث» صارت وقتها، محسوبة فقط من الشموع المغلقة (بدون نظر للمستقبل):
     شكل الشموع، سحب سيولة، اختراق، فجوات، قرب من قمة/قاع اليوم السابق، الجلسة، الاتجاه، التذبذب...
  3) النموذج = حدث «زناد» يصير على الشمعة الحالية + حدث أو حدثين صاروا خلال آخر ساعتين.
  4) نتيجة كل إشارة = صفقة حقيقية: دخول على إغلاق الشمعة، وقف 1×ATR (≤15$)، هدف 2R خلال 8 ساعات.
     (نسبة التعادل لصفقة 2R = 33%؛ أي شي فوقها بثبات = أفضلية.)
  5) التحقق ضد الصدفة: البيانات تنقسم زمنياً 60% تدريب / 20% تحقق / 20% اختبار نهائي.
     النموذج لازم ينجح بالتدريب بفرق إحصائي قوي، وبعدين يثبت على بيانات ما شافها (التحقق والاختبار).
  6) النماذج الناجحة تنحفظ بـ reports/patterns.json، وكل 15 دقيقة نفحص هل نموذج منها ظهر الآن.
"""
from __future__ import annotations

import json
import math
import os
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from core.sessions import BAGHDAD
from core.timefmt import hm as _hm

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
HIST = REPORTS / "history_m15.csv"
PATTERNS = REPORTS / "patterns.json"
STATE = REPORTS / "patterns_state.json"
USAGE = REPORTS / "live_watch_usage.json"

DEFAULTS = {
    "enabled": True,
    "alerts": True,
    "window": 8,            # السياق = آخر 8 شموع (ساعتين)
    "horizon": 32,          # ننتظر النتيجة 8 ساعات
    "sl_atr": 1.0,
    "max_sl": 15.0,
    "min_sl": 2.0,
    "rr": 2.0,
    "cooldown": 8,          # نفس النموذج ما ينحسب مرتين خلال ساعتين
    "min_train": 60,
    "min_valid": 15,
    "min_test": 15,
    "p_value": 0.001,
    "max_patterns": 15,
    "max_alerts_per_day": 6,
    "history_requests": 12,  # 12 طلب × 5000 شمعة ≈ سنتين ونص
}

EVENT_AR = {
    "bull_big": "شمعة صاعدة قوية (جسم كبير)", "bear_big": "شمعة هابطة قوية (جسم كبير)",
    "pin_low": "شمعة بذيل سفلي طويل (رفض للنزول)", "pin_high": "شمعة بذيل علوي طويل (رفض للصعود)",
    "engulf_bull": "شمعة ابتلاعية صاعدة", "engulf_bear": "شمعة ابتلاعية هابطة",
    "inside": "شمعة داخلية (تجميع)", "doji": "شمعة دوجي (تردد)",
    "three_up": "3 شموع صاعدة متتالية", "three_down": "3 شموع هابطة متتالية",
    "sweep_pdh": "سحب قمة اليوم السابق", "sweep_pdl": "سحب قاع اليوم السابق",
    "sweep_asia_h": "سحب قمة آسيا", "sweep_asia_l": "سحب قاع آسيا",
    "sweep_20h": "سحب قمة آخر 5 ساعات", "sweep_20l": "سحب قاع آخر 5 ساعات",
    "break_20h": "اختراق قمة آخر 5 ساعات بإغلاق", "break_20l": "كسر قاع آخر 5 ساعات بإغلاق",
    "fvg_bull": "فجوة FVG صاعدة", "fvg_bear": "فجوة FVG هابطة",
    "mss_up": "كسر هيكل للأعلى (إغلاق فوق آخر قمة)", "mss_down": "كسر هيكل للأسفل (إغلاق تحت آخر قاع)",
    "near_pdh": "السعر عند قمة اليوم السابق", "near_pdl": "السعر عند قاع اليوم السابق",
    "round": "السعر عند رقم دائري (00 أو 50)",
    "premium": "السعر بمنطقة الغلاء (فوق نص مدى أمس)", "discount": "السعر بمنطقة الرخص (تحت نص مدى أمس)",
    "trend_up": "الاتجاه العام صاعد", "trend_down": "الاتجاه العام هابط",
    "quiet": "السوق هادئ (تذبذب منخفض)", "wild": "السوق متقلب (تذبذب عالي)",
    "s_cbdr": "وقت CBDR", "s_asia": "وقت آسيا", "s_london": "وقت لندن", "s_ny": "وقت نيويورك",
    "s_late": "بعد جلسة نيويورك",
}
# أحداث «حالة» (تنفع كسياق بس، مو كزناد)
STATE_EV = {"premium", "discount", "trend_up", "trend_down", "quiet", "wild",
            "s_cbdr", "s_asia", "s_london", "s_ny", "s_late"}


def _cfg(cfg: dict) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("patterns") or {})}


def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(p: Path, obj) -> None:
    REPORTS.mkdir(exist_ok=True)
    tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, p)


# ================================================================== 1. التاريخ
def _count_credits(n: int) -> None:
    """نضيف طلباتنا لعدّاد المراقبة اللحظية حتى ما يتجاوز البوت رصيد اليوم."""
    try:
        d = _read(USAGE, {})
        today = f"{pd.Timestamp.now(tz='UTC').date()}"
        used = int(d.get("used", 0)) if d.get("day") == today else 0
        _write(USAGE, {"day": today, "used": used + n})
    except Exception:
        pass


def fetch_history(cfg: dict, requests_max: int | None = None) -> pd.DataFrame:
    import requests
    from core.data import TD_URL, _clean
    c = _cfg(cfg)
    sym, key = cfg["data"]["symbol"], str(cfg["data"].get("twelvedata_api_key", "")).strip()
    old = load_history()
    n_max = requests_max or (2 if old is not None and len(old) > 20000 else c["history_requests"])
    parts, end, used = [], None, 0
    while used < n_max:
        params = {"symbol": sym, "interval": "15min", "outputsize": 5000, "apikey": key,
                  "timezone": "Asia/Baghdad", "order": "ASC", "format": "JSON"}
        if used:
            import time
            time.sleep(9)                           # الخطة المجانية: 8 طلبات بالدقيقة كحد أقصى
        if end is not None:
            params["end_date"] = f"{end:%Y-%m-%d %H:%M:%S}"
        r = requests.get(TD_URL, params=params, timeout=60)
        used += 1
        j = r.json() if r.content else {}
        if r.status_code != 200 or j.get("status") == "error":
            if parts:
                break
            raise RuntimeError(f"Twelve Data error {j.get('code', r.status_code)}: {str(j.get('message', ''))[:100]}")
        df = pd.DataFrame(j["values"])
        df.index = pd.to_datetime(df.pop("datetime")).dt.tz_localize(BAGHDAD)
        df = _clean(df, intraday=True)
        if df.empty:
            break
        parts.append(df)
        if old is not None and df.index[0] <= old.index[-1]:
            break                                   # وصلنا للمحفوظ: يكفي
        end = df.index[0] - pd.Timedelta(minutes=15)
    _count_credits(used)
    allp = parts + ([old] if old is not None else [])
    hist = pd.concat(allp).sort_index()
    hist = hist[~hist.index.duplicated(keep="last")][["open", "high", "low", "close"]].astype(float)
    REPORTS.mkdir(exist_ok=True)
    hist.to_csv(HIST)
    return hist


def load_history() -> pd.DataFrame | None:
    if not HIST.exists():
        return None
    df = pd.read_csv(HIST, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True).tz_convert(BAGHDAD)
    return df[["open", "high", "low", "close"]].astype(float)


# ================================================================== 2. الأحداث (بدون نظر للمستقبل)
def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n, min_periods=n).mean()


def events(df: pd.DataFrame) -> pd.DataFrame:
    o, h, l, c = df.open, df.high, df.low, df.close
    a = _atr(df)
    a100 = _atr(df, 100)
    body = (c - o).abs()
    rng = (h - l).replace(0, np.nan)
    up_w = h - np.maximum(o, c)
    lo_w = np.minimum(o, c) - l
    E = pd.DataFrame(index=df.index)
    E["bull_big"] = (c > o) & (body >= 1.2 * a)
    E["bear_big"] = (c < o) & (body >= 1.2 * a)
    E["pin_low"] = (lo_w >= 2 * body) & (lo_w >= 0.6 * rng) & (rng >= 0.8 * a)
    E["pin_high"] = (up_w >= 2 * body) & (up_w >= 0.6 * rng) & (rng >= 0.8 * a)
    E["engulf_bull"] = (c > o) & (o.shift(1) > c.shift(1)) & (c >= o.shift(1)) & (o <= c.shift(1))
    E["engulf_bear"] = (c < o) & (o.shift(1) < c.shift(1)) & (c <= o.shift(1)) & (o >= c.shift(1))
    E["inside"] = (h < h.shift(1)) & (l > l.shift(1))
    E["doji"] = body <= 0.1 * rng
    bull, bear = c > o, c < o
    E["three_up"] = bull & bull.shift(1, fill_value=False) & bull.shift(2, fill_value=False)
    E["three_down"] = bear & bear.shift(1, fill_value=False) & bear.shift(2, fill_value=False)
    # قمة/قاع اليوم السابق (يوم بتوقيت بغداد)
    from core.daily_bias import _tday
    tday = _tday(df.index)                      # يوم التداول (يبدي 17:00 نيويورك) لقمة/قاع اليوم السابق
    day = df.index.normalize()
    dly = df.groupby(tday).agg(H=("high", "max"), L=("low", "min"))
    prev = dly.shift(1)
    pdh = pd.Series(prev.H.reindex(tday).values, index=df.index)
    pdl = pd.Series(prev.L.reindex(tday).values, index=df.index)
    E["sweep_pdh"] = (h > pdh) & (c < pdh)
    E["sweep_pdl"] = (l < pdl) & (c > pdl)
    E["near_pdh"] = (h >= pdh - 0.3 * a) & (h <= pdh + 0.3 * a)
    E["near_pdl"] = (l <= pdl + 0.3 * a) & (l >= pdl - 0.3 * a)
    mid = (pdh + pdl) / 2
    E["premium"] = c > mid
    E["discount"] = c < mid
    # نطاق آسيا (9:00-12:00 بغداد) — يُستخدم فقط بعد انتهائه
    hr = df.index.hour
    asia = df[(hr >= 9) & (hr < 12)]
    ah = asia.groupby(asia.index.normalize()).high.max().reindex(day).values
    al = asia.groupby(asia.index.normalize()).low.min().reindex(day).values
    after = hr >= 12
    E["sweep_asia_h"] = after & (h > ah) & (c < ah)
    E["sweep_asia_l"] = after & (l < al) & (c > al)
    hh20 = h.shift(1).rolling(20).max()
    ll20 = l.shift(1).rolling(20).min()
    E["sweep_20h"] = (h > hh20) & (c < hh20)
    E["sweep_20l"] = (l < ll20) & (c > ll20)
    E["break_20h"] = c > hh20
    E["break_20l"] = c < ll20
    E["fvg_bull"] = (l - h.shift(2)) >= 0.2 * a
    E["fvg_bear"] = (l.shift(2) - h) >= 0.2 * a
    # آخر قمة/قاع مؤكدة (3 شموع يمين ويسار) — تتأكد بعد 3 شموع، فنزيحها 3
    sh = (h == h.rolling(7, center=True).max())
    sl_ = (l == l.rolling(7, center=True).min())
    last_sh = h.where(sh).shift(3).ffill()
    last_sl = l.where(sl_).shift(3).ffill()
    E["mss_up"] = (c > last_sh) & (c.shift(1) <= last_sh)
    E["mss_down"] = (c < last_sl) & (c.shift(1) >= last_sl)
    r50 = (np.round(c / 50) * 50)
    E["round"] = (l <= r50) & (h >= r50)
    e50, e200 = c.ewm(span=50).mean(), c.ewm(span=200).mean()
    E["trend_up"] = (c > e200) & (e50 > e200)
    E["trend_down"] = (c < e200) & (e50 < e200)
    E["quiet"] = a < 0.7 * a100
    E["wild"] = a > 1.5 * a100
    E["s_cbdr"] = (hr >= 2) & (hr < 8)
    E["s_asia"] = (hr >= 9) & (hr < 12)
    E["s_london"] = (hr >= 14) & (hr < 17)
    E["s_ny"] = (hr >= 17) & (hr < 20)
    E["s_late"] = ~(E.s_cbdr | E.s_asia | E.s_london | E.s_ny)
    return E.fillna(False).astype(bool)


# ================================================================== 3. النتيجة (صفقة 2R)
def outcomes(df: pd.DataFrame, c: dict) -> dict:
    """لكل شمعة: لو دخلنا شراء/بيع على إغلاقها، هل يوصل الهدف 2R قبل الوقف خلال المهلة؟ (1 ربح، 0 خسارة)"""
    a = _atr(df).values
    cl, hi, lo = df.close.values, df.high.values, df.low.values
    n = len(df)
    risk = np.clip(c["sl_atr"] * a, c["min_sl"], c["max_sl"])
    res = {}
    for side in ("buy", "sell"):
        sgn = 1 if side == "buy" else -1
        tp = cl + sgn * c["rr"] * risk
        sl = cl - sgn * risk
        out = np.full(n, np.nan)
        done = np.zeros(n, bool)
        for k in range(1, c["horizon"] + 1):
            hk = np.full(n, np.nan)
            lk = np.full(n, np.nan)
            hk[:n - k] = hi[k:]
            lk[:n - k] = lo[k:]
            if side == "buy":
                hit_sl, hit_tp = lk <= sl, hk >= tp
            else:
                hit_sl, hit_tp = hk >= sl, lk <= tp
            new_sl = ~done & hit_sl            # لو الاثنين بنفس الشمعة نحسبها خسارة (تحفّظ)
            new_tp = ~done & ~hit_sl & hit_tp
            out[new_sl] = 0
            out[new_tp] = 1
            done |= new_sl | new_tp
        out[(~done) & (np.arange(n) < n - c["horizon"])] = 0     # ما وصل الهدف = نحسبها مو ناجحة
        out[np.isnan(a)] = np.nan
        res[side] = out
    return res


# ================================================================== 4. الإحصاء
def _binom_p(k: int, n: int, p: float) -> float:
    """احتمال الحصول على k نجاح أو أكثر بالصدفة إذا النسبة الحقيقية p."""
    if n == 0:
        return 1.0
    if k <= n * p:
        return 1.0
    lp, lq = math.log(max(p, 1e-12)), math.log(max(1 - p, 1e-12))
    tot = 0.0
    for i in range(k, n + 1):
        tot += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
    return min(1.0, tot)


def _wilson_low(k: int, n: int, z: float = 1.64) -> float:
    if n == 0:
        return 0.0
    ph = k / n
    d = 1 + z * z / n
    return (ph + z * z / (2 * n) - z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n))) / d


def _thin(idx: np.ndarray, cooldown: int) -> np.ndarray:
    out, last = [], -10 ** 9
    for i in idx:
        if i - last >= cooldown:
            out.append(i)
            last = i
    return np.array(out, dtype=int)


def _stats(mask: np.ndarray, res: np.ndarray, lo: int, hi: int, cooldown: int) -> tuple[int, int]:
    idx = np.flatnonzero(mask[lo:hi]) + lo
    idx = idx[~np.isnan(res[idx])]
    idx = _thin(idx, cooldown)
    if len(idx) == 0:
        return 0, 0
    return int(res[idx].sum()), int(len(idx))


# ================================================================== 5. الاكتشاف
def mine(df: pd.DataFrame, cfg: dict | None = None, log=print) -> dict:
    c = _cfg(cfg or {})
    E = events(df)
    R = outcomes(df, c)
    n = len(df)
    t1, t2 = int(n * 0.6), int(n * 0.8)
    W = c["window"]
    names = list(E.columns)
    now_m = {e: E[e].values for e in names}
    ctx_m = {e: E[e].astype(int).rolling(W, min_periods=1).max().astype(bool).values for e in names}
    triggers = [e for e in names if e not in STATE_EV]
    found = []
    tested = 0
    for side in ("buy", "sell"):
        res = R[side]
        valid = ~np.isnan(res)
        p0 = float(np.nanmean(res[:t1][valid[:t1]]))   # النسبة العادية لأي دخول عشوائي بهذا الاتجاه
        log(f"{side}: base win rate {p0:.1%}")
        # مرحلة 1: زناد + سياق واحد
        pairs = []
        for tg in triggers:
            for cx in names:
                if cx == tg:
                    continue
                m = now_m[tg] & ctx_m[cx]
                k, nn = _stats(m, res, 0, t1, c["cooldown"])
                tested += 1
                if nn >= c["min_train"] and k / nn >= p0 + 0.05:
                    pairs.append((tg, cx, m, k, nn))
        # مرحلة 2: نضيف سياق ثاني للأزواج الواعدة
        cands = [((tg, cx), m, k, nn) for tg, cx, m, k, nn in pairs]
        for tg, cx, m, _, _ in pairs:
            for cx2 in names:
                if cx2 in (tg, cx) or cx2 < cx:
                    continue
                m2 = m & ctx_m[cx2]
                k, nn = _stats(m2, res, 0, t1, c["cooldown"])
                tested += 1
                if nn >= c["min_train"]:
                    cands.append(((tg, cx, cx2), m2, k, nn))
        for evs, m, k, nn in cands:
            wr = k / nn
            pv = _binom_p(k, nn, p0)
            if pv > c["p_value"] or wr < max(p0 + 0.08, 0.40):
                continue
            kv, nv = _stats(m, res, t1, t2, c["cooldown"])
            if nv < c["min_valid"] or kv / nv < max(0.38, p0 + 0.03):
                continue
            kt, nt = _stats(m, res, t2, n, c["cooldown"])
            if nt < c["min_test"] or kt / nt < 0.36:
                continue
            oos_k, oos_n = kv + kt, nv + nt
            if _wilson_low(oos_k, oos_n) < p0 + 0.05:
                continue      # على البيانات الجديدة لازم الحد الأدنى المضمون إحصائياً أعلى من العشوائي
            found.append({"side": side, "events": list(evs), "p0": round(p0, 3),
                          "train": [k, nn], "valid": [kv, nv], "test": [kt, nt],
                          "oos_rate": round(oos_k / oos_n, 3), "oos_low": round(_wilson_low(oos_k, oos_n), 3),
                          "p_value": float(f"{pv:.2e}"), "_mask": m})
    # نشيل النماذج المتشابهة (نفس الإشارات تقريباً) ونخلي الأقوى
    found.sort(key=lambda x: (-x["oos_low"], -x["test"][1]))
    keep = []
    for f in found:
        dup = False
        for g in keep:
            if g["side"] == f["side"]:
                inter = (f["_mask"] & g["_mask"]).sum()
                if inter >= 0.6 * min(f["_mask"].sum(), g["_mask"].sum()):
                    dup = True
                    break
        if not dup:
            keep.append(f)
        if len(keep) >= c["max_patterns"]:
            break
    for i, f in enumerate(keep):
        f.pop("_mask")
        f["id"] = f"P{i + 1:02d}_{f['side']}_" + "+".join(f["events"])
        f["name"] = " + ".join(EVENT_AR.get(e, e) for e in f["events"])
        f["expectancy_r"] = round(f["oos_rate"] * c["rr"] - (1 - f["oos_rate"]), 2)
    info = {"mined_at": f"{pd.Timestamp.now(tz=BAGHDAD):%Y-%m-%d %H:%M}",
            "data_from": f"{df.index[0]:%Y-%m-%d}", "data_to": f"{df.index[-1]:%Y-%m-%d}", "bars": n,
            "split": [f"{df.index[t1]:%Y-%m-%d}", f"{df.index[t2]:%Y-%m-%d}"], "tested": tested,
            "rules": {"sl_atr": c["sl_atr"], "rr": c["rr"], "horizon_h": c["horizon"] / 4, "window_h": W / 4},
            "patterns": keep}
    return info


def mine_and_save(cfg: dict, fetch: bool = True, log=print) -> str:
    df = fetch_history(cfg) if fetch else load_history()
    if df is None or len(df) < 5000:
        return "not enough history"
    info = mine(df, cfg, log)
    _write(PATTERNS, info)
    return f"{len(info['patterns'])} patterns from {info['bars']} bars ({info['tested']} combinations tested)"


def weekly_mine(cfg: dict, now: pd.Timestamp) -> str:
    """تنعاد كل عطلة أسبوع (مرة وحدة) حتى النماذج تتحدث ببيانات الأسبوع الجديد."""
    c = _cfg(cfg)
    if not c["enabled"]:
        return "off"
    st = _read(STATE, {})
    wk = f"{now:%G-W%V}"
    if st.get("mined_week") == wk:
        return "already mined this week"
    slot = f"{now:%Y-%m-%d}-{now.hour // 6}"
    if st.get("mine_try") == slot:
        return "mine retry later"
    st["mine_try"] = slot
    _write(STATE, st)
    out = mine_and_save(cfg, fetch=True, log=lambda *_: None)
    st["mined_week"] = wk
    _write(STATE, st)
    return out


# ================================================================== 6. المراقبة الحية
def _plan(df: pd.DataFrame, side: str, c: dict) -> dict:
    a = float(_atr(df).iloc[-1])
    entry = float(df.close.iloc[-1])
    risk = min(max(c["sl_atr"] * a, c["min_sl"]), c["max_sl"])
    sgn = 1 if side == "buy" else -1
    return {"entry": round(entry, 2), "sl": round(entry - sgn * risk, 2), "risk": round(risk, 2),
            "tp1": round(entry + sgn * c["rr"] * risk, 2), "tp2": round(entry + sgn * 3 * risk, 2)}


def message(p: dict, df: pd.DataFrame, E: pd.DataFrame, plan: dict, lot, block: str | None, info: dict) -> str:
    buy = p["side"] == "buy"
    side_ar = "شراء" if buy else "بيع"
    W = int(info.get("rules", {}).get("window_h", 2) * 4)
    tail = E.iloc[-W:]
    why = []
    for e in p["events"]:
        hits = tail.index[tail[e].values]
        when = _hm(hits[-1]) if len(hits) and e not in STATE_EV else ""
        why.append(f"• {EVENT_AR.get(e, e)}" + (f" (الساعة {when})" if when else ""))
    oos_k = p["valid"][0] + p["test"][0]
    oos_n = p["valid"][1] + p["test"][1]
    L = [(f"🧪 نموذج مكتشف (تجريبي) — {side_ar}" if not block else f"🧪 نموذج مكتشف — {side_ar} (للمتابعة فقط)"),
         "(نموذج اكتشفه البوت من تاريخ الذهب، وهو منفصل عن توصيات CISD)",
         "", "لماذا ظهرت الإشارة؟ اجتمعت هذه الأحداث خلال آخر ساعتين:"] + why
    L += ["", f"الحركة المتوقعة: {'صعود' if buy else 'هبوط'} يصل إلى ضعف المخاطرة (2R) خلال 8 ساعات.",
          f"نسبة النجاح في الاختبار على بيانات لم يتدرّب عليها البوت: {p['oos_rate']:.0%} ({oos_k} من {oos_n} مرة)",
          f"(في التدريب: {p['train'][0]} من {p['train'][1]}؛ أي دخول عشوائي {'شراء' if buy else 'بيع'} ينجح {p['p0']:.0%} فقط، "
          f"والتعادل لصفقة 2R = 33%)"]
    if block:
        L += ["", f"⛔ لا دخول: {block}.", "هذا تنبيه للمتابعة فقط، وليس توصية."]
        return "\n".join(L)
    L += ["", f"📌 الصفقة: {side_ar} — دخول بالسعر الحالي (أو قريب منه)",
          f"- الدخول: {plan['entry']}",
          f"- وقف الخسارة: {plan['sl']} (خسارة {plan['risk']:.1f}$ للأونصة)",
          f"- الهدف الأول: {plan['tp1']} (2R)",
          f"- الهدف الثاني: {plan['tp2']} (3R)"]
    if lot:
        L.append(f"- حجم الصفقة المقترح: {lot} لوت")
    L += ["", "تنبيه: نسبة النجاح محسوبة من الماضي ولا تضمن المستقبل. النموذج تجريبي، فاستخدم حجماً صغيراً.",
          "مهم: ضع وقف الخسارة دائماً، والقرار لك."]
    return "\n".join(L)


def scan(cfg: dict, df: pd.DataFrame | None, now: pd.Timestamp, send: bool = True) -> str:
    c = _cfg(cfg)
    if not c["enabled"] or df is None or len(df) < 300:
        return "off"
    info = _read(PATTERNS, {})
    pats = info.get("patterns") or []
    if not pats:
        return "no patterns yet"
    df = df[df.index + pd.Timedelta(minutes=15) <= now]          # الشموع المغلقة بس
    E = events(df)
    W = int(info.get("rules", {}).get("window_h", 2) * 4)
    ctx = E.iloc[-W:].any()
    last = E.iloc[-1]
    st = _read(STATE, {})
    today = f"{now:%Y-%m-%d}"
    if st.get("date") != today:
        st.update(date=today, n=0)
    seen = st.get("seen", {})
    bar = f"{df.index[-1]:%Y-%m-%d %H:%M}"
    first = "seen" not in st
    sent = 0
    for p in pats:
        evs = p["events"]
        if not (last[evs[0]] and all(ctx[e] for e in evs[1:])):
            continue
        # ما نعيد نفس النموذج خلال ساعتين
        prev = seen.get(p["id"])
        if prev and pd.Timestamp(bar, tz=BAGHDAD) - pd.Timestamp(prev, tz=BAGHDAD) < pd.Timedelta(minutes=15 * c["cooldown"]):
            continue
        seen[p["id"]] = bar
        if first or not send or not c["alerts"] or st["n"] >= c["max_alerts_per_day"]:
            continue
        plan = _plan(df, p["side"], c)
        block = None
        try:
            from core.news import economic_calendar, news_blackout
            nb = news_blackout(economic_calendar(tuple((cfg.get("news") or {}).get("currencies", ["USD"]))), now, 30)
            if nb:
                block = f"خبر قوي {nb['title']} الساعة {_hm(nb['time'])}"
        except Exception:
            pass
        lot = None
        try:
            from core.risk import lot_size
            r = cfg.get("risk") or {}
            lot = lot_size(r["balance"], r["risk_pct"], plan["risk"], r.get("contract_size", 100),
                           r.get("lot_step", 0.01), r.get("min_lot", 0.01))["lot"] or None
        except Exception:
            pass
        txt = message(p, df, E, plan, lot, block, info)
        img = None
        try:
            from agents.snap import snap
            seg = df.iloc[-W:]
            img = snap(df, plan["entry"], (float(seg.low.min()), float(seg.high.max()), "النموذج"))
        except Exception:
            pass
        from core.notify import telegram_send
        if telegram_send(cfg, txt, img):
            st["n"] += 1
            sent += 1
            if not block:
                from agents import outcomes
                outcomes.add("pattern", p["side"], plan["entry"], plan["sl"], plan["tp1"], df.index[-1], p["id"])
    st["seen"] = {k: v for k, v in seen.items() if v[:10] >= f"{now - pd.Timedelta(days=2):%Y-%m-%d}"}
    _write(STATE, st)
    return f"{sent} pattern alerts" if sent else "no pattern now"


def summary_text() -> str:
    info = _read(PATTERNS, {})
    pats = info.get("patterns") or []
    if not info:
        return "لم يكتمل اكتشاف الأنماط بعد."
    L = [f"🧪 النماذج المكتشفة: {len(pats)} (من أصل {info.get('tested')} تركيبة اختبرها البوت)",
         f"البيانات: {info.get('data_from')} إلى {info.get('data_to')} ({info.get('bars')} شمعة 15 دقيقة)", ""]
    for p in pats:
        L.append(f"{'🟢 شراء' if p['side'] == 'buy' else '🔴 بيع'}: {p['name']}")
        L.append(f"   نجاح على بيانات جديدة {p['oos_rate']:.0%} ({p['valid'][0] + p['test'][0]}/{p['valid'][1] + p['test'][1]}) "
                 f"· عشوائي {p['p0']:.0%} · ربح متوقع {p['expectancy_r']:+.2f}R للصفقة")
    return "\n".join(L)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(ROOT))
    from run import load_cfg
    cfg = load_cfg("config.yaml")
    what = sys.argv[1] if len(sys.argv) > 1 else "summary"
    if what == "mine":
        print(mine_and_save(cfg, fetch="--no-fetch" not in sys.argv))
        print(summary_text())
    else:
        print(summary_text())
