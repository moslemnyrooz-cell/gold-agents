"""
اختبار نموذج CISD على التاريخ (سنتين، شموع 5 دقائق).

يعيد تشغيل نفس كود البوت الحي (cisd._poi و cisd.evaluate و session_watch.session_ranges) شمعة بشمعة،
وكل قرار ينبني فقط على الشموع المغلقة لحد لحظته (بدون نظر للمستقبل). بعدها نتابع كل فرصة:
  الدخول أمر معلّق عند 0.705 (أو منتصف الفجوة إذا OTE ما متحقق)، الوقف خلف ذيل السحب، الهدف 2R، والمهلة 4 ساعات.
  الوقف والهدف بنفس الشمعة = خسارة (تحفظاً).
المقياس: بهدف 2R، نقطة التعادل = ربح 33.3% من الصفقات. السوق العشوائي ينطي 33% بالضبط (نفحصه بأمر null)،
فأي نموذج لازم يفوق 33% بفرق مؤكد حتى نكول عنده أفضلية.
ما ينحسب هنا: حظر الأخبار (ماكو تقويم تاريخي) وحدود عدد الرسائل اليومية.

التشغيل:  python -m agents.cisd_backtest fetch | run | null
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from agents import cisd, session_watch as sw          # noqa: E402
from core import ote                                   # noqa: E402
from core.sessions import BAGHDAD                      # noqa: E402
from core.zone_strength import wilson                  # noqa: E402

REPORTS = ROOT / "reports"
HIST5 = REPORTS / "history_m5.csv"
OUT_CSV, OUT_TXT, OUT_JSON = REPORTS / "cisd_backtest.csv", REPORTS / "cisd_backtest.txt", REPORTS / "cisd_backtest.json"
EXPIRE = 48               # مهلة الدخول: 4 ساعات على M5
BREAKEVEN = 1 / 3         # هدف 2R


# ------------------------------------------------------------------ البيانات
def load_m5() -> pd.DataFrame | None:
    if not HIST5.exists():
        return None
    df = pd.read_csv(HIST5, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True).tz_convert(BAGHDAD)
    return df[["open", "high", "low", "close"]].astype(float)


def fetch_m5(cfg: dict, requests_max: int = 34, until: str | None = None, log=print) -> pd.DataFrame:
    """ينزّل شموع 5 دقائق من Twelve Data بهدوء (3 طلبات بالدقيقة، ويتوقف حوالين دورة البوت كل ربع ساعة)
    حتى البوت الحي ما ينضرب بحد الدقيقة. الطلبات تنضاف لعدّاد رصيد اليوم."""
    import requests
    from agents.pattern_miner import _count_credits
    from core.data import TD_URL, _clean
    sym, key = cfg["data"]["symbol"], str(cfg["data"].get("twelvedata_api_key", "")).strip()
    old = load_m5()
    stop = pd.Timestamp(until, tz=BAGHDAD) if until else None
    parts, end, used = [], None, 0
    while used < requests_max:
        while pd.Timestamp.now(tz="UTC").minute % 15 in (14, 0, 1, 2):
            time.sleep(5)
        if used:
            time.sleep(20)
        params = {"symbol": sym, "interval": "5min", "outputsize": 5000, "apikey": key,
                  "timezone": "Asia/Baghdad", "order": "ASC", "format": "JSON"}
        if end is not None:
            params["end_date"] = f"{end:%Y-%m-%d %H:%M:%S}"
        r = requests.get(TD_URL, params=params, timeout=60)
        used += 1
        _count_credits(1)
        j = r.json() if r.content else {}
        if r.status_code != 200 or j.get("status") == "error":
            log(f"stop: Twelve Data {j.get('code', r.status_code)} {str(j.get('message', ''))[:80]}")
            break
        df = pd.DataFrame(j["values"])
        df.index = pd.to_datetime(df.pop("datetime")).dt.tz_localize(BAGHDAD)
        df = _clean(df, intraday=True)
        if df.empty or (parts and df.index[0] >= parts[-1].index[0]):
            break                                   # ماكو بيانات أقدم
        parts.append(df)
        log(f"{used}: {df.index[0]:%Y-%m-%d} → {df.index[-1]:%Y-%m-%d} ({len(df)})")
        if (old is not None and df.index[0] <= old.index[-1]) or (stop is not None and df.index[0] <= stop):
            break
        end = df.index[0] - pd.Timedelta(minutes=5)
    allp = parts + ([old] if old is not None else [])
    if not allp:
        raise RuntimeError("no data")
    hist = pd.concat(allp).sort_index()
    hist = hist[~hist.index.duplicated(keep="last")][["open", "high", "low", "close"]].astype(float)
    REPORTS.mkdir(exist_ok=True)
    hist.to_csv(HIST5)
    return hist


def synthetic(days: int = 250, seed: int = 1) -> pd.DataFrame:
    """سوق عشوائي بالكامل (مع تذبذب أعلى وقت لندن ونيويورك): لازم ينطي 33% ربح، وإلا القياس بيه خلل."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-01-06", periods=days * 288, freq="5min", tz=BAGHDAD)
    idx = idx[(idx.dayofweek < 5) & ~((idx.hour >= 1) & (idx.hour < 2))]
    n = len(idx)
    vol = 0.7 * (1 + 0.8 * np.isin(idx.hour, [14, 15, 16, 17, 18, 19]))
    c = 3000 + np.cumsum(rng.standard_t(4, n) * vol)
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.35, n)) * vol
    l = np.minimum(o, c) - np.abs(rng.normal(0, 0.35, n)) * vol
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c}, index=idx)


# ------------------------------------------------------------------ المستويات (نفس دوال البوت)
def levels_at(m15: pd.DataFrame, now: pd.Timestamp, c: dict) -> list[dict]:
    """قمم وقيعان الجلسات المكتملة (آخر يومين) واليوم السابق، مثل session_watch.build_levels بدون حالة السحب."""
    ranges = sw.session_ranges(m15, now, c["sessions"])
    done = sorted({r["date"] for r in ranges if r["complete"]})[-2:]
    ranges = [r for r in ranges if r["date"] in done and r["complete"]]
    pdr = sw.previous_day(m15, now)
    today = f"{now:%Y-%m-%d}"
    out = []
    for r in ranges + ([pdr] if pdr else []):
        for side in ("high", "low"):
            out.append({"label": sw._label(r, side, today), "price": round(r[side], 2), "side": side,
                        "intact": True, "born": r["end"], "kind": r["name"]})
    return out


def _ns(idx) -> np.ndarray:
    """الوقت كأرقام نانوثانية UTC (pandas ممكن يخزن بالمايكروثانية، فنوحّد الوحدة حتى المقارنة ما تغلط)."""
    return pd.DatetimeIndex(idx).as_unit("ns").asi8


def _ns1(t) -> int:
    return int(pd.Timestamp(t).as_unit("ns").value)


def _cached_wicks(h4: pd.DataFrame):
    close_t = _ns(h4.index + pd.Timedelta(hours=4))
    cache: dict = {}

    def f(_h4, side, before, n=30, fresh=False):
        j = int(np.searchsorted(close_t, _ns1(before), side="right"))
        key = (j, side, n, fresh)
        if key not in cache:
            cache[key] = ote.h4_wicks(h4.iloc[max(0, j - n):j], side, before, n, fresh)
        return cache[key]
    return f


# ------------------------------------------------------------------ المتابعة
def outcome(h, l, r: int, side: str, entry: float, sl: float, tp: float) -> tuple[str, int]:
    """من الشمعة بعد القرار r: missed / expired / win / loss / open + عدد الشموع.
    السعر ما يوصل الوقف إلا إذا مرّ بسعر الدخول أولاً (الدخول بين السعر والوقف)، فالوقف قبل «الدخول» = خسارة حقيقية."""
    sell = side == "sell"
    opened = None
    for n, i in enumerate(range(r + 1, len(h))):
        if opened is None:
            if (sell and h[i] >= sl) or (not sell and l[i] <= sl):
                return "loss", n
            if (sell and l[i] <= tp) or (not sell and h[i] >= tp):
                return "missed", n
            if (sell and h[i] >= entry) or (not sell and l[i] <= entry):
                opened = i
            elif n + 1 >= EXPIRE:
                return "expired", n
        if opened is not None:
            if (sell and h[i] >= sl) or (not sell and l[i] <= sl):
                return "loss", n
            if ((sell and l[i] <= tp) or (not sell and h[i] >= tp)) and i != opened:
                return "win", n
            if i - opened > 2000:
                break
    return "open", 0


# ------------------------------------------------------------------ المحرك
def run_backtest(cfg: dict, m5: pd.DataFrame, log=None, start: int = 400) -> pd.DataFrame:
    from core.data import resample
    c = {**cisd._cfg(cfg), "tp1_r": 2.0}      # مقاييس هذا الفحص مبنية على هدف 2R (الهدف الحي صار 1R في 16 نوفمبر 2026؛ بدائل 1R في variants)
    sc = sw._cfg(cfg)
    spread = float((cfg.get("risk") or {}).get("assumed_spread", 0.3))
    m15 = m5.resample("15min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    h4 = resample(m15, "H4").iloc[1:]
    t15 = _ns(m15.index)
    H, L = m5.high.values, m5.low.values
    T = _ns(m5.index)
    ends = [str(v[1]) for v in sc["sessions"].values()]
    hours = set(range(24)) if any(not e.endswith(":00") for e in ends) else {int(e[:2]) for e in ends} | {0, 1, 2}
    real_wicks = cisd.h4_wicks
    cisd.h4_wicks = _cached_wicks(h4)
    rows, ridx, done, pois = [], [], set(), {}
    levels, lev_key = [], None
    W = 72                                    # البوت الحي يشوف ~72 شمعة 5 دقائق (6 ساعات)
    t0 = time.time()
    try:
        for r in range(start, len(m5)):
            now = m5.index[r] + pd.Timedelta(minutes=5)          # لحظة إغلاق الشمعة r
            cyc = now.floor("15min")
            gap = (T[r] - T[r - 1]) > 30 * 60 * 10**9
            hr = cyc.hour
            key = (cyc.floor("h") if (hr in hours or gap or lev_key is None) else lev_key[0], gap)
            if key != lev_key:           # المستويات تتغير بس بنهاية جلسة أو بداية يوم أو بعد فجوة بيانات
                lev_key = key
                j = int(np.searchsorted(t15, _ns1(cyc - pd.Timedelta(minutes=15)), side="right"))
                levels = levels_at(m15.iloc[max(0, j - 800):j], cyc, sc) if j > 50 else []
            k = r - 1                                            # إغلاق الشمعة بعدها صار معروف
            ps = cisd._poi(m5, k, levels, h4) if levels or len(h4) else []
            if ps:
                pois[k] = ps
            pois.pop(r - 14, None)
            a = max(0, r + 1 - W)
            win = None
            for kk in range(max(start, r - 11), r):
                for poi in pois.get(kk, ()):
                    pk = f"{poi['side']}|{kk}"
                    if pk in done:
                        continue
                    if win is None:
                        win = m5.iloc[a:r + 1]
                    s = cisd.evaluate(win, kk - a, poi, c, h4, levels, spread)
                    if s is None or s["state"] != "ready":
                        continue
                    done.add(pk)
                    m = s["cisd"]["i"] + a
                    ck = f"c|{s['side']}|{m}"
                    if ck in done:
                        continue
                    done.add(ck)
                    sell = s["side"] == "sell"
                    late = bool(r > m and ((L[m + 1:r + 1].min() <= s["tp1"] or H[m + 1:r + 1].max() >= s["sl"]) if sell
                                           else (H[m + 1:r + 1].max() >= s["tp1"] or L[m + 1:r + 1].min() <= s["sl"])))
                    st, bars = ("late", 0) if late else outcome(H, L, r, s["side"], s["entry"], s["sl"], s["tp1"])
                    tk = m5.index[kk]
                    lab = poi["label"]
                    kind = ("h4wick" if poi.get("grp") == "h4wick" else "pd" if "اليوم السابق" in lab else
                            "cbdr" if "CBDR" in lab else "asia" if "آسيا" in lab else "london" if "لندن" in lab else "ny")
                    ridx.append(r)
                    leg = s["ote"].get("leg") or (np.nan, np.nan)
                    opp = []                 # مستويات السيولة المعاكسة اللي بعدها ما انسحبت لحد هاللحظة
                    for lv in levels:
                        if lv["side"] != ("low" if sell else "high"):
                            continue
                        b = int(np.searchsorted(T, _ns1(lv["born"]), side="left"))
                        seg = (L if sell else H)[b:r + 1]
                        if len(seg) and ((seg.min() >= lv["price"]) if sell else (seg.max() <= lv["price"])):
                            opp.append(lv["price"])
                    rows.append({
                        "r": r, "m": m, "leg_lo": leg[0], "leg_hi": leg[1], "fvg_lo": s["fvg"][0], "fvg_hi": s["fvg"][1],
                        "liqs": "|".join(f"{x:.2f}" for x in sorted(set(opp), reverse=sell)),
                        "time": now, "poi_time": tk, "side": s["side"], "kind": kind,
                        "grp": poi.get("grp", "liq"), "hour": tk.hour, "ote": bool(s["ote"]["ok"]),
                        "macro": s["macro"] is not None, "risk": s["risk"], "risk_ok": s["risk"] <= c["max_sl"],
                        "judas": kind in ("asia", "cbdr") and 14 <= tk.hour < 17,
                        "entry": s["entry"], "sl": s["sl"], "tp": s["tp1"], "status": st, "bars": bars})
            if log and r % 20000 == 0:
                log(f"{r}/{len(m5)} bars · {len(rows)} setups · {time.time() - t0:.0f}s")
    finally:
        cisd.h4_wicks = real_wicks
    df = pd.DataFrame(rows)
    if len(df):
        df = _finish(df, spread)
        df.attrs["placebo"] = _placebo(df, m5, ridx, spread)
    return df


def _finish(df: pd.DataFrame, spread: float) -> pd.DataFrame:
    df["full"] = df.ote & df.macro & df.risk_ok
    df["R"] = np.where(df.status == "win", 2.0, np.where(df.status == "loss", -1.0, 0.0))
    df["cost"] = np.where(df.status.isin(["win", "loss"]), spread / df.risk.clip(lower=0.5), 0.0)
    return df


def _placebo(df: pd.DataFrame, m5: pd.DataFrame, ridx: list[int], spread: float, k: int = 5, seed: int = 7) -> pd.DataFrame:
    """مجموعة المقارنة: نفس شكل كل صفقة بالضبط (نفس الاتجاه، نفس بُعد الدخول والوقف والهدف) بس بوقت عشوائي
    من نفس ساعة اليوم. إذا النموذج الحقيقي ما يفوق هذي، فتوقيته ما يضيف شي."""
    rng = np.random.default_rng(seed)
    H, L, C = m5.high.values, m5.low.values, m5.close.values
    hrs = m5.index.hour.values
    pool = {hh: np.where(hrs == hh)[0] for hh in range(24)}
    pool = {hh: v[(v > 400) & (v < len(m5) - 600)] for hh, v in pool.items()}
    out = []
    for (_, row), r in zip(df.iterrows(), ridx):
        if row.status == "late":
            continue
        cand = pool.get(int(hrs[r]), np.array([], dtype=int))
        if not len(cand):
            continue
        d_e, d_sl, d_tp = row.entry - C[r], row.sl - C[r], row.tp - C[r]
        for r2 in rng.choice(cand, size=k):
            st, bars = outcome(H, L, int(r2), row.side, C[r2] + d_e, C[r2] + d_sl, C[r2] + d_tp)
            out.append({**{c: row[c] for c in ("time", "side", "kind", "grp", "hour", "ote", "macro", "risk", "risk_ok", "judas")},
                        "poi_time": row.poi_time, "entry": 0.0, "sl": 0.0, "tp": 0.0, "status": st, "bars": bars})
    return _finish(pd.DataFrame(out), spread) if out else pd.DataFrame()


# ------------------------------------------------------------------ بدائل الدخول والهدف
ENTRIES = {"0.705": "الدخول الحالي 0.705", "0.5": "دخول عند منتصف الموجة 0.5", "fvg": "دخول عند حافة الفجوة القريبة"}
TARGETS = {"2R": "هدف 2R", "1R": "هدف 1R", "liq": "هدف أقرب سيولة معاكسة"}


def _variant_trade(row, C_r: float, e_kind: str, t_kind: str):
    """سعر الدخول والوقف والهدف لبديل معيّن، أو None إذا ما ينطبق."""
    sell = row.side == "sell"
    if e_kind == "0.705":
        e = row.entry
    elif e_kind == "0.5":
        if not np.isfinite(row.leg_lo):
            return None
        e = (row.leg_lo + row.leg_hi) / 2
    else:
        e = row.fvg_lo if sell else row.fvg_hi          # أول حافة يلمسها السعر وهو راجع
    risk = (row.sl - e) if sell else (e - row.sl)
    if risk < 0.3:
        return None
    if t_kind == "liq":
        tp = None
        for x in (float(v) for v in str(row.liqs).split("|") if v):
            if ((e - x) if sell else (x - e)) >= risk:      # أقرب مستوى يبعد على الأقل 1R
                tp = x
                break
        if tp is None:
            return None
    else:
        k = 2.0 if t_kind == "2R" else 1.0
        tp = e - k * risk if sell else e + k * risk
    return float(e), float(row.sl), float(tp), float(risk)


def _rstat(R: np.ndarray, cost: np.ndarray) -> dict:
    n = len(R)
    if not n:
        return {"trades": 0}
    se = float(R.std(ddof=1) / np.sqrt(n)) if n > 1 else 0.0
    return {"trades": int(n), "win": round(float((R > 0).mean()), 3), "exp": round(float(R.mean()), 3),
            "lo": round(float(R.mean() - 1.96 * se), 3), "hi": round(float(R.mean() + 1.96 * se), 3),
            "net": round(float((R - cost).mean()), 3), "total": round(float(R.sum()), 1), "se": round(se, 4)}


def variants(df: pd.DataFrame, m5: pd.DataFrame, spread: float = 0.3, k: int = 5, seed: int = 11,
             only: tuple | None = None, cut=None) -> dict:
    """نعيد متابعة كل فرصة بكل بديل (3 دخول × 3 أهداف) مع مجموعة مقارنة عشوائية بنفس شكل الصفقة."""
    H, L, C = m5.high.values, m5.low.values, m5.close.values
    hrs = m5.index.hour.values
    pool = {hh: np.where(hrs == hh)[0] for hh in range(24)}
    pool = {hh: v[(v > 400) & (v < len(m5) - 600)] for hh, v in pool.items()}
    cut = df.time.quantile(0.7) if cut is None else cut
    out = {}
    for ek in ENTRIES:
        for tk in TARGETS:
            if only and f"{ek}|{tk}" not in only:
                continue
            rng = np.random.default_rng(seed)
            rec = {"real": [], "pb": []}
            n_setups = n_missed = 0
            for row in df.itertuples():
                r, m = int(row.r), int(row.m)
                v = _variant_trade(row, C[r], ek, tk)
                if v is None:
                    continue
                e, sl, tp, risk = v
                sell = row.side == "sell"
                if r > m and ((L[m + 1:r + 1].min() <= tp or H[m + 1:r + 1].max() >= sl) if sell
                              else (H[m + 1:r + 1].max() >= tp or L[m + 1:r + 1].min() <= sl)):
                    continue                                   # وصل الهدف أو الوقف قبل الإرسال
                n_setups += 1
                rr = abs(tp - e) / risk
                st, _ = outcome(H, L, r, row.side, e, sl, tp)
                n_missed += st == "missed"
                part = "a" if row.time <= cut else "b"
                if st in ("win", "loss"):
                    rec["real"].append((rr if st == "win" else -1.0, spread / max(risk, 0.5), part))
                cand = pool.get(int(hrs[r]), ())
                if len(cand):
                    for r2 in rng.choice(cand, size=k):
                        d = C[r2] - C[r]
                        st2, _ = outcome(H, L, int(r2), row.side, e + d, sl + d, tp + d)
                        if st2 in ("win", "loss"):
                            rec["pb"].append((rr if st2 == "win" else -1.0, spread / max(risk, 0.5), part))
            res = {"setups": n_setups, "missed": n_missed}
            for name, sel in (("all", None), ("first70", "a"), ("last30", "b")):
                for grp in ("real", "pb"):
                    x = [t for t in rec[grp] if sel is None or t[2] == sel]
                    res[f"{grp}_{name}"] = _rstat(np.array([t[0] for t in x]), np.array([t[1] for t in x]))
            out[f"{ek}|{tk}"] = res
    return out


def _zr(a: dict, b: dict) -> float:
    if not a.get("trades") or not b.get("trades"):
        return 0.0
    se = (a["se"] ** 2 + b["se"] ** 2) ** 0.5
    return float((a["exp"] - b["exp"]) / se) if se else 0.0


def variants_report(v: dict) -> str:
    L = ["بدائل الدخول والهدف لنموذج CISD (نفس الفرص، نفس الوقف خلف ذيل السحب)",
         "R = مقدار المخاطرة. المعدل الموجب = ربح، والسالب = خسارة. «بعد السبريد» هو الرقم الأقرب للواقع.",
         "الحكم: نختار على أول 70% من المدة ونتحقق على آخر 30%. البديل ينجح فقط إذا ربح بالاثنين وفاق العشوائي.", ""]
    for key, r in v.items():
        ek, tk = key.split("|")
        a, f, l, pb = r["real_all"], r["real_first70"], r["real_last30"], r["pb_all"]
        if not a.get("trades"):
            L.append(f"- {ENTRIES[ek]} + {TARGETS[tk]}: ولا صفقة")
            continue
        z = _zr(a, pb)
        ok = (f.get("trades", 0) >= 30 and l.get("trades", 0) >= 15 and f["lo"] > 0 and l["net"] > 0 and z > 1.96)
        L.append(f"- {ENTRIES[ek]} + {TARGETS[tk]}: {r['setups']} فرصة (فاتت {r['missed']}) · {a['trades']} صفقة · ربح {a['win']:.0%} · "
                 f"المعدل {a['exp']:+.2f}R (بين {a['lo']:+.2f} و{a['hi']:+.2f}) · بعد السبريد {a['net']:+.2f}R · المجموع {a['total']:+.0f}R · "
                 f"أول 70%: {f.get('net', 0):+.2f}R ({f.get('trades', 0)}) · آخر 30%: {l.get('net', 0):+.2f}R ({l.get('trades', 0)}) · "
                 f"العشوائي {pb.get('exp', 0):+.2f}R · {'✅ نجح بالشرطين' if ok else '• لم ينجح'}")
    return "\n".join(L)


# ------------------------------------------------------------------ فلتر اتجاه اليوم (Daily Bias)
BIAS_GROUPS = {"with_confirmed": "مع اتجاه اليوم المؤكد (سويب + كسر هيكل 30 دقيقة)",
               "with_initial": "مع اتجاه اليوم المبدئي فقط (سويب بدون تأكيد)",
               "against": "عكس اتجاه اليوم (مبدئي أو مؤكد)",
               "none": "لا يوجد اتجاه محسوم وقتها"}
BIAS_VARIANTS = ("0.705|2R", "0.5|2R", "0.5|liq")


def load_setups() -> pd.DataFrame | None:
    if not OUT_CSV.exists():
        return None
    df = pd.read_csv(OUT_CSV)
    for c in ("time", "poi_time"):
        df[c] = pd.to_datetime(df[c], utc=True).dt.tz_convert(BAGHDAD)
    df["liqs"] = df.liqs.fillna("").astype(str)
    return df


def add_bias(df: pd.DataFrame, m5: pd.DataFrame) -> pd.DataFrame:
    """اتجاه اليوم وقت قرار كل فرصة، بنفس دالة البوت الحي (core.daily_bias.compute) وعلى الشموع المغلقة فقط."""
    from core import daily_bias as db
    m15 = m5.resample("15min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    t15 = _ns(m15.index)
    cache: dict = {}
    grp = []
    for row in df.itertuples():
        cyc = row.time.floor("15min")
        if cyc not in cache:
            j = int(np.searchsorted(t15, _ns1(cyc - pd.Timedelta(minutes=15)), side="right"))
            try:
                res = db.compute({"entry": m15.iloc[max(0, j - 1500):j]}, cyc) if j > 200 else {"status": "none"}
            except Exception:
                res = {"status": "none"}
            cache[cyc] = (res["status"], (res.get("sweep") or {}).get("side"))
        status, side = cache[cyc]
        grp.append("none" if status == "none" else "against" if side != row.side else
                   "with_confirmed" if status == "confirmed" else "with_initial")
    df = df.copy()
    df["bias"] = grp
    return df


def bias_test(df: pd.DataFrame, m5: pd.DataFrame, spread: float = 0.3) -> dict:
    df = add_bias(df, m5)
    cut = df.time.quantile(0.7)
    out = {"_counts": {k: int(v) for k, v in df.bias.value_counts().items()}}
    for g in BIAS_GROUPS:
        sub = df[df.bias == g]
        out[g] = variants(sub, m5, spread, only=BIAS_VARIANTS, cut=cut) if len(sub) else {}
    return out


TREND_GROUPS = {"with": "مع الاتجاه العام لليوم (هيكل الشموع اليومية)", "against": "عكس الاتجاه العام لليوم",
                "range": "اليوم بلا اتجاه واضح"}


def add_trend(df: pd.DataFrame, m5: pd.DataFrame) -> pd.DataFrame:
    """الاتجاه العام لليوم (نفس حساب agents.bias اللي يظهر كملاحظة بالتنبيهات) من الأيام المكتملة قبل يوم الفرصة."""
    from agents.bias import _tf_bias
    from core.data import resample
    m15 = m5.resample("15min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    d1_all = resample(m15, "D1")
    days = d1_all.index.normalize()
    cache: dict = {}
    out = []
    for row in df.itertuples():
        day = row.time.normalize()
        if day not in cache:
            d1 = d1_all[days < day].tail(120)
            cache[day] = _tf_bias(d1, float(d1.close.iloc[-1]) if len(d1) else 0.0, "اليوم")["bias"] if len(d1) >= 10 else "range"
        b = cache[day]
        out.append("range" if b == "range" else "with" if b == ("bull" if row.side == "buy" else "bear") else "against")
    df = df.copy()
    df["trend"] = out
    return df


def trend_test(df: pd.DataFrame, m5: pd.DataFrame, spread: float = 0.3) -> dict:
    df = add_trend(df, m5)
    cut = df.time.quantile(0.7)
    out = {"_counts": {k: int(v) for k, v in df.trend.value_counts().items()}}
    for g in TREND_GROUPS:
        sub = df[df.trend == g]
        out[g] = variants(sub, m5, spread, only=BIAS_VARIANTS, cut=cut) if len(sub) else {}
    return out


def bias_report(b: dict, groups: dict | None = None, title: str = "فحص فلتر اتجاه اليوم (Daily Bias) على فرص CISD") -> str:
    L = [title,
         "نفس الفرص، مقسومة حسب علاقتها باتجاه اليوم لحظة القرار. المعدل بعد السبريد بوحدة R (الموجب ربح).",
         "ينجح الفلتر فقط إذا: ربح مؤكد بأول 70% من المدة + ربح بآخر 30% + يفوق العشوائي بفرق مؤكد.", ""]
    for g, name in (groups or BIAS_GROUPS).items():
        L.append(f"■ {name}: {b['_counts'].get(g, 0)} فرصة")
        for key, r in (b.get(g) or {}).items():
            ek, tk = key.split("|")
            a, f, l, pb = r["real_all"], r["real_first70"], r["real_last30"], r["pb_all"]
            if not a.get("trades"):
                L.append(f"   - {ENTRIES[ek]} + {TARGETS[tk]}: ولا صفقة")
                continue
            z = _zr(a, pb)
            ok = (f.get("trades", 0) >= 30 and l.get("trades", 0) >= 15 and f["lo"] > 0 and l["net"] > 0 and z > 1.96)
            L.append(f"   - {ENTRIES[ek]} + {TARGETS[tk]}: {a['trades']} صفقة · ربح {a['win']:.0%} · المعدل {a['exp']:+.2f}R "
                     f"(بين {a['lo']:+.2f} و{a['hi']:+.2f}) · بعد السبريد {a['net']:+.2f}R · المجموع {a['total']:+.0f}R · "
                     f"أول 70%: {f.get('net', 0):+.2f}R ({f.get('trades', 0)}) · آخر 30%: {l.get('net', 0):+.2f}R ({l.get('trades', 0)}) · "
                     f"العشوائي {pb.get('exp', 0):+.2f}R · {'✅ نجح' if ok else '• لم ينجح'}")
        L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------ النظام الجديد (قواعد 11 نوفمبر: أسبوعي + يومي + OTE)
def newsys_backtest(m5: pd.DataFrame, spread: float = 0.3, log=None) -> pd.DataFrame:
    """كل ربع ساعة (2 ظهراً - منتصف الليل) نحسب اتجاه اليوم بنفس دالة البوت. أول ما تكتمل السلسلة
    (سحب + تفاعل + كسر M30 بالجسم + المستوى المحمي ثابت) نفتح صفقة افتراضية: دخول 0.705 من موجة الإزاحة،
    وقف خلف المستوى المحمي، وهدفين للمقارنة: 2R وأقرب سيولة. نسجل هل السحب كان ضمن الماكرو وهل الأسبوع موافق."""
    from core import daily_bias as db, weekly_bias as wb
    m15 = m5.resample("15min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    t15, T5 = _ns(m15.index), _ns(m5.index)
    H, L, C = m5.high.values, m5.low.values, m5.close.values
    hrs = m5.index.hour.values
    rng = np.random.default_rng(5)
    pool = {hh: np.where(hrs == hh)[0] for hh in range(24)}
    pool = {hh: v[(v > 400) & (v < len(m5) - 600)] for hh, v in pool.items()}
    seen, rows, days = set(), [], {"sweep": set(), "strict": set(), "nomacro": set()}
    t0 = time.time()
    for j in range(1600, len(m15) + 1):
        cyc = m15.index[j - 1] + pd.Timedelta(minutes=15)
        if cyc.hour < 14 and not (cyc.hour == 0 and cyc.minute == 0):
            continue
        win = m15.iloc[j - 1500:j]
        try:
            r = db.compute({"entry": win}, cyc - pd.Timedelta(minutes=1))
        except Exception:
            continue
        sw = r.get("sweep")
        if not sw:
            continue
        day = f"{sw['time']:%Y-%m-%d}"
        days["sweep"].add(day)
        key = f"{sw['time']}"
        ok = bool(r["mss"] and r["reaction"] and r["protected"] and not r["protected"]["broken"])
        if not ok or key in seen:
            continue
        seen.add(key)
        days["strict" if sw["macro"] else "nomacro"].add(day)
        sell = sw["side"] == "sell"
        P = r["protected"]["price"]
        leg = win[win.index >= sw["time"]]
        far = float(leg.low.min() if sell else leg.high.max())
        entry = far + 0.705 * (P - far)
        sl = P + (0.5 + spread) * (1 if sell else -1)
        risk = abs(sl - entry)
        if risk < 0.3:
            continue
        try:
            w = wb.compute({"entry": win}, cyc)
        except Exception:
            w = {"status": "none", "side": None}
        week = ("with" if w["side"] == sw["side"] else "against") if w.get("status") == "confirmed" else "none"
        r5 = int(np.searchsorted(T5, _ns1(cyc), side="left")) - 1
        tg = r.get("target")
        liq = tg[1] if tg and ((entry - tg[1]) if sell else (tg[1] - entry)) >= risk else None
        row = {"time": cyc, "side": sw["side"], "key": sw["key"], "session": sw["session"], "macro": bool(sw["macro"]),
               "week": week, "react": r["reaction"]["kind"], "risk": round(risk, 2), "entry": round(entry, 2), "sl": round(sl, 2)}
        for name, tp in (("2R", entry - 2 * risk if sell else entry + 2 * risk), ("liq", liq)):
            if tp is None:
                row[f"st_{name}"], row[f"R_{name}"], row[f"pb_{name}"] = "na", 0.0, ""
                continue
            st, _ = outcome(H, L, r5, sw["side"], entry, sl, tp)
            rr = abs(tp - entry) / risk
            row[f"st_{name}"], row[f"R_{name}"] = st, (rr if st == "win" else -1.0 if st == "loss" else 0.0)
            pb = []
            for r2 in rng.choice(pool[int(hrs[r5])], size=8):
                d = C[r2] - C[r5]
                s2, _ = outcome(H, L, int(r2), sw["side"], entry + d, sl + d, tp + d)
                if s2 in ("win", "loss"):
                    pb.append(rr if s2 == "win" else -1.0)
            row[f"pb_{name}"] = "|".join(f"{x:.2f}" for x in pb)
        rows.append(row)
        if log and len(rows) % 25 == 0:
            log(f"{j}/{len(m15)} · {len(rows)} signals · {time.time() - t0:.0f}s")
    df = pd.DataFrame(rows)
    df.attrs["days"] = {k: len(v) for k, v in days.items()}
    df.attrs["span"] = f"{m15.index[1600]:%Y-%m-%d} → {m15.index[-1]:%Y-%m-%d}"
    return df


def newsys_report(df: pd.DataFrame, spread: float = 0.3) -> str:
    dd = df.attrs.get("days", {})
    L = [f"اختبار النظام الجديد (اتجاه الأسبوع + سلسلة اتجاه اليوم + دخول OTE 0.705): {df.attrs.get('span', '')}",
         f"أيام صار بيها سحب بلندن/نيويورك: {dd.get('sweep', 0)} · أيام اكتملت السلسلة والسحب ضمن الماكرو: {dd.get('strict', 0)} · "
         f"اكتملت لكن السحب خارج الماكرو: {dd.get('nomacro', 0)}",
         "R = مقدار المخاطرة. المعدل الموجب ربح. «العشوائي» = نفس شكل الصفقة بوقت عشوائي من نفس الساعة.", ""]
    if not len(df):
        return "\n".join(L + ["ولا إشارة."])
    cut = df.time.quantile(0.7)
    groups = [("حسب قواعدك بالضبط (السحب ضمن الماكرو)", df[df.macro]),
              ("  ← منها: الأسبوع مؤكد بنفس الاتجاه", df[df.macro & (df.week == "with")]),
              ("السلسلة مكتملة لكن السحب خارج الماكرو", df[~df.macro]),
              ("  ← منها: الأسبوع مؤكد بنفس الاتجاه", df[~df.macro & (df.week == "with")]),
              ("  ← منها: الأسبوع مؤكد بعكس الاتجاه", df[~df.macro & (df.week == "against")]),
              ("الكل (مع وبدون ماكرو)", df)]
    for name, g in groups:
        L.append(f"■ {name}: {len(g)} إشارة")
        for tk, tn in (("2R", "هدف 2R"), ("liq", "هدف أقرب سيولة")):
            t = g[g[f"st_{tk}"].isin(["win", "loss"])]
            if not len(t):
                L.append(f"   - {tn}: ولا صفقة تفعّلت")
                continue
            cost = (spread / t.risk.clip(lower=0.5)).values
            a = _rstat(t[f"R_{tk}"].values, cost)
            pbv = np.array([float(x) for s_ in g[f"pb_{tk}"] for x in str(s_).split("|") if x])
            pb = _rstat(pbv, np.zeros(len(pbv)))
            f_, l_ = t[t.time <= cut], t[t.time > cut]
            L.append(f"   - {tn}: {a['trades']} صفقة · ربح {a['win']:.0%} · المعدل {a['exp']:+.2f}R (بين {a['lo']:+.2f} و{a['hi']:+.2f}) · "
                     f"بعد السبريد {a['net']:+.2f}R · المجموع {a['total']:+.0f}R · أول 70%: {f_[f'R_{tk}'].sum():+.0f}R ({len(f_)}) · "
                     f"آخر 30%: {l_[f'R_{tk}'].sum():+.0f}R ({len(l_)}) · العشوائي {pb.get('exp', 0):+.2f}R ({pb.get('trades', 0)}) · z {_zr(a, pb):+.1f}")
        L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------ التقرير
def stat(d: pd.DataFrame) -> dict:
    t = d[d.status.isin(["win", "loss"])]
    n = len(t)
    if not n:
        return {"setups": int(len(d)), "trades": 0}
    w = float((t.status == "win").mean())
    lo, hi = wilson(w, n)
    exp = float(t.R.mean())
    se = float(t.R.std(ddof=1) / np.sqrt(n)) if n > 1 else 0.0
    return {"setups": int(len(d)), "trades": n, "win": round(w, 3), "lo": round(lo, 3), "hi": round(hi, 3),
            "exp": round(exp, 3), "exp_lo": round(exp - 1.96 * se, 3), "exp_hi": round(exp + 1.96 * se, 3),
            "net": round(float((t.R - t.cost).mean()), 3), "total": round(float(t.R.sum()), 1)}


def _z(a: dict, b: dict) -> float:
    """فرق نسبة الربح بين الحقيقي والعشوائي بوحدات الخطأ المعياري (فوق 2 = فرق مؤكد)."""
    n1, n2 = a.get("trades", 0), b.get("trades", 0)
    if not n1 or not n2:
        return 0.0
    p = (a["win"] * n1 + b["win"] * n2) / (n1 + n2)
    se = (p * (1 - p) * (1 / n1 + 1 / n2)) ** 0.5
    return float((a["win"] - b["win"]) / se) if se else 0.0


def _line(name: str, s: dict, pb: dict | None = None) -> str:
    if not s.get("trades"):
        return f"- {name}: {s['setups']} فرصة · ولا صفقة تفعّلت"
    out = (f"- {name}: {s['setups']} فرصة · {s['trades']} صفقة تفعّلت · ربح {s['win']:.0%} (بين {s['lo']:.0%} و{s['hi']:.0%}) · "
           f"المعدل {s['exp']:+.2f}R للصفقة (بعد السبريد {s['net']:+.2f}R) · المجموع {s['total']:+.0f}R")
    if pb and pb.get("trades"):
        z = _z(s, pb)
        out += (f" · العشوائي بنفس شكل الصفقة: ربح {pb['win']:.0%} ومعدل {pb['exp']:+.2f}R → "
                + ("▲ النموذج أحسن بفرق مؤكد" if z > 1.96 else "▼ النموذج أسوأ بفرق مؤكد" if z < -1.96 else "• لا فرق مؤكد"))
    return out


def summarize(df: pd.DataFrame, cut=None) -> dict:
    if not len(df):
        return {}
    d = df[df.status != "late"]
    own = cut is None
    cut = d.time.quantile(0.7) if own else cut
    sess = np.where((d.hour >= 14) & (d.hour < 17), "london", np.where((d.hour >= 17) & (d.hour < 20), "ny", "other"))
    groups = {
        "all": d, "full": d[d.full], "ote_yes": d[d.ote], "ote_no": d[~d.ote], "macro_yes": d[d.macro],
        "macro_no": d[~d.macro], "liq": d[d.grp == "liq"], "h4wick": d[d.grp == "h4wick"],
        "sell": d[d.side == "sell"], "buy": d[d.side == "buy"], "london": d[sess == "london"], "ny": d[sess == "ny"],
        "other": d[sess == "other"], "judas": d[d.judas], "first70": d[d.time <= cut], "last30": d[d.time > cut],
        "full_first70": d[d.full & (d.time <= cut)], "full_last30": d[d.full & (d.time > cut)]}
    out = {k: stat(v) for k, v in groups.items()}
    out["_meta"] = {"from": f"{df.time.min():%Y-%m-%d}", "to": f"{df.time.max():%Y-%m-%d}", "setups": int(len(df)),
                    "late": int((df.status == "late").sum()),
                    "status": {k: int(v) for k, v in d.status.value_counts().items()}}
    pb = df.attrs.get("placebo")
    if own and pb is not None and len(pb):
        out["_placebo"] = {k: v for k, v in summarize(pb, d.time.quantile(0.7)).items() if not k.startswith("_")}
    return out


NAMES = [("all", "كل الفرص (حتى اللي للمتابعة فقط)"), ("full", "التوصيات الكاملة (OTE + ماكرو + وقف ≤ 15$)"),
         ("ote_yes", "OTE متحقق"), ("ote_no", "OTE غير متحقق"), ("macro_yes", "ضمن الماكرو"), ("macro_no", "خارج الماكرو"),
         ("liq", "سحب قمة/قاع جلسة أو يوم"), ("h4wick", "دخول ذيل 4 ساعات"), ("sell", "بيع"), ("buy", "شراء"),
         ("london", "وقت لندن"), ("ny", "وقت نيويورك"), ("other", "باقي الأوقات"), ("judas", "Judas Swing"),
         ("first70", "أول 70% من المدة"), ("last30", "آخر 30% من المدة"),
         ("full_first70", "التوصيات الكاملة: أول 70%"), ("full_last30", "التوصيات الكاملة: آخر 30%")]


def report(s: dict) -> str:
    if not s:
        return "لا توجد فرص."
    m = s["_meta"]
    st = m["status"]
    L = [f"اختبار نموذج CISD على التاريخ: {m['from']} → {m['to']}",
         f"الفرص: {m['setups']} (منها {m['late']} وصل السعر هدفها أو وقفها قبل ما تنرسل)",
         f"المصير: ربح {st.get('win', 0)} · خسارة {st.get('loss', 0)} · فاتت (وصل الهدف بدون رجوع للدخول) {st.get('missed', 0)} · "
         f"انتهت مهلتها {st.get('expired', 0)}",
         "نقطة التعادل بهدف 2R = ربح 33% من الصفقات (والحساب هنا متحفظ، فالرقم الحقيقي قد يكون أعلى قليلاً).",
         "«العشوائي» = نفس شكل كل صفقة بالضبط لكن بوقت عشوائي من نفس ساعة اليوم، ومحسوب بنفس الطريقة.", ""]
    pb = s.get("_placebo") or {}
    L += [_line(n, s[k], pb.get(k)) for k, n in NAMES if k in s]
    return "\n".join(L)


def save(df: pd.DataFrame, tag: str = "") -> str:
    s = summarize(df)
    txt = report(s)
    REPORTS.mkdir(exist_ok=True)
    if not tag:
        df.to_csv(OUT_CSV, index=False)
        OUT_JSON.write_text(json.dumps({**s, "built": f"{pd.Timestamp.now(tz=BAGHDAD):%Y-%m-%d %H:%M}"},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
        OUT_TXT.write_text(txt, encoding="utf-8")
    return txt


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    if mode == "null":
        for seed in (1, 2, 3):
            m5s = synthetic(250, seed)
            d = run_backtest({}, m5s)
            if seed == 1:
                print(variants_report(variants(d, m5s)), flush=True)
            s_ = summarize(d)
            print(f"seed {seed}: real", {k: s_["all"][k] for k in ("trades", "win", "exp")},
                  "placebo", {k: s_["_placebo"]["all"][k] for k in ("trades", "win", "exp")},
                  "z", round(_z(s_["all"], s_["_placebo"]["all"]), 2), flush=True)
        sys.exit(0)
    from run import load_cfg
    cfg = load_cfg(str(ROOT / "config.yaml"))
    if mode == "newsys":
        m5 = load_m5()
        sp = float((cfg.get("risk") or {}).get("assumed_spread", 0.3))
        d = newsys_backtest(m5, sp, log=lambda *a: print(*a, flush=True))
        d.to_csv(REPORTS / "newsys_backtest.csv", index=False)
        txt = newsys_report(d, sp)
        (REPORTS / "newsys_backtest.txt").write_text(txt, encoding="utf-8")
        print(txt, flush=True)
        sys.exit(0)
    if mode in ("bias", "trend"):
        m5, d = load_m5(), load_setups()
        if m5 is None or d is None or "r" not in d.columns:
            sys.exit("run the backtest first")
        sp = float((cfg.get("risk") or {}).get("assumed_spread", 0.3))
        b = bias_test(d, m5, sp) if mode == "bias" else trend_test(d, m5, sp)
        (REPORTS / f"cisd_{mode}.json").write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")
        txt = bias_report(b) if mode == "bias" else bias_report(b, TREND_GROUPS, "فحص فلتر الاتجاه العام لليوم على فرص CISD")
        (REPORTS / f"cisd_{mode}.txt").write_text(txt, encoding="utf-8")
        print(txt, flush=True)
        sys.exit(0)
    if mode == "fetch":
        h = fetch_m5(cfg, until=sys.argv[2] if len(sys.argv) > 2 else None, log=lambda *a: print(*a, flush=True))
        print(f"M5 history: {len(h)} bars {h.index[0]:%Y-%m-%d} → {h.index[-1]:%Y-%m-%d}", flush=True)
    else:
        m5 = load_m5()
        if m5 is None:
            sys.exit("no history: run fetch first")
        print(f"bars {len(m5)} {m5.index[0]:%Y-%m-%d} → {m5.index[-1]:%Y-%m-%d}", flush=True)
        d = run_backtest(cfg, m5, log=lambda *a: print(*a, flush=True))
        print(save(d), flush=True)
        v = variants(d, m5, float((cfg.get("risk") or {}).get("assumed_spread", 0.3)))
        (REPORTS / "cisd_variants.json").write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
        txt = variants_report(v)
        (REPORTS / "cisd_variants.txt").write_text(txt, encoding="utf-8")
        print(txt, flush=True)
