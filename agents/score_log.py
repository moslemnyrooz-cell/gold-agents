"""
سجل صامت لـ«نتيجة المؤشرات» (Master Score 0-100) — تجربة حية بدون أي تنبيه وبدون أي طلب بيانات إضافي.

نفس النسخة 2 من الفحص التاريخي (agents/score_backtest.py):
  المتوسطات EMA والماكد MACD مع الاتجاه، و RSI والبولينجر عكسية (تشبع بيع = شراء)، على فريم الساعة واليومي.
  النتيجة تدخل 65 فأعلى = إشارة شراء · تنزل إلى 35 فأقل = إشارة بيع (عند إغلاق شمعة ساعة).
  صفقة افتراضية: دخول على سعر الإغلاق، وقف 1.5×ATR الساعة، هدف 2R، مهلة 48 ساعة تداول، صفقة وحدة بنفس الوقت.

الفحص التاريخي (20 شهر) أعطى +0.16R للصفقة لكن الفرق عن الدخول العشوائي غير مؤكد إحصائياً،
فهذا السجل يجمع صفقات حية حتى نحكم (نحتاج 50 صفقة تقريباً).
ملاحظة: شمعة اليومي هنا من مزود البيانات (حدود اليوم قد تختلف قليلاً عن الفحص التاريخي).

هذا الملف لا يرسل أي رسالة تيليجرام. الأعضاء يشوفون الملخص بأمر /score فقط.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from agents.score_backtest import BUY, K_ATR, SELL, SPREAD, atr, components
from core.sessions import BAGHDAD
from core import stages
from core.timefmt import hm as _hm

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "score_log.json"
COLS = ["rsi_c", "macd", "bb_c", "ema"]
MAX_BARS = 192            # 48 ساعة تداول على شموع 15 دقيقة
GAP_H = 4                 # نفس الفحص: إشارة بنفس الجهة لا تتكرر خلال 4 ساعات
LATE_MIN = 20             # إذا اكتشفنا الإشارة متأخرين أكثر من هذا (البوت كان متوقف) ما نفتح صفقة
FMT = "%Y-%m-%d %H:%M"


def _load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(st: dict) -> None:
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def _ts(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz=BAGHDAD)


def h1_frame(data: dict) -> pd.DataFrame | None:
    """شموع ساعة مكتملة فقط: القديمة من فريم الاتجاه (H1) والحديثة مبنية من شموع 15 دقيقة المغلقة."""
    m15 = data.get("entry")
    if m15 is None or len(m15) < 40:
        return None
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    r = m15[["open", "high", "low", "close"]].resample("1h").agg(agg).dropna()
    end = m15.index[-1] + pd.Timedelta(minutes=15)
    r = r[r.index + pd.Timedelta(hours=1) <= end].iloc[1:]          # أول ساعة قد تكون ناقصة
    tr = data.get("trend")
    if tr is not None and len(tr) > 50 and len(r) and pd.Series(tr.index).diff().median() == pd.Timedelta(hours=1):
        old = tr[tr.index < r.index[0]][["open", "high", "low", "close"]]
        r = pd.concat([old, r])
    return r if len(r) >= 230 else None


def score_now(data: dict) -> dict | None:
    """النتيجة عند آخر شمعة ساعة مكتملة."""
    h1, d1 = h1_frame(data), data.get("d1")
    if h1 is None or d1 is None or len(d1) < 60:
        return None
    ch = components(h1, 200)[COLS].iloc[-1]
    cd = components(d1[["open", "high", "low", "close"]], None)[COLS].iloc[-1]
    a = float(atr(h1).iloc[-1])
    if ch.isna().any() or cd.isna().any() or not a > 0:
        return None
    s = 50 + 50 * (0.5 * float(ch.mean()) + 0.5 * float(cd.mean()))
    return {"bar": h1.index[-1], "close_t": h1.index[-1] + pd.Timedelta(hours=1), "score": round(s, 1),
            "state": 1 if s >= BUY else (-1 if s <= SELL else 0), "atr": round(a, 2), "price": float(h1.close.iloc[-1])}


def _track(st: dict, m15: pd.DataFrame) -> str:
    """تحديث الصفقة الافتراضية المفتوحة على الشموع المغلقة الجديدة."""
    op = st.get("open")
    if not op:
        return ""
    side = 1 if op["side"] == "buy" else -1
    bars = m15[m15.index >= _ts(op["checked"])]
    for t, o, h, l, c in zip(bars.index, bars.open.values, bars.high.values, bars.low.values, bars.close.values):
        op["bars"] += 1
        op["checked"] = (t + pd.Timedelta(minutes=15)).strftime(FMT)
        R = None
        if stages.staged(op):
            res, R = stages.step(op, float(h), float(l), float(c), op["checked"], op["bars"] >= MAX_BARS)
        else:
            hit_sl = (l <= op["sl"]) if side > 0 else (h >= op["sl"])
            hit_tp = (h >= op["tp"]) if side > 0 else (l <= op["tp"])
            res = "loss" if hit_sl else ("win" if hit_tp else ("timeout" if op["bars"] >= MAX_BARS else None))  # الاثنين بنفس الشمعة = خسارة
        if res:
            d = op["d0"] if "d0" in op else abs(op["entry"] - op["sl"])
            if R is None:
                R = -1.0 if res == "loss" else (2.0 if res == "win" else side * (float(c) - op["entry"]) / d)
            rec = {**{k: op[k] for k in ("t", "side", "entry", "sl", "tp", "score", "atr")},
                   "exit_t": (t + pd.Timedelta(minutes=15)).strftime(FMT), "result": res,
                   "R": round(R - SPREAD / d, 2)}
            if "d0" in op:
                rec.update(stages.record(op))
            st.setdefault("trades", []).append(rec)
            st["open"] = None
            return f", trade closed {res}"
    return ""


def update(data: dict, now: pd.Timestamp | None = None) -> str:
    """تُستدعى بعد كل تحليل (كل 15 دقيقة). لا ترسل أي شيء."""
    m15 = (data or {}).get("entry")
    if m15 is None or len(m15) < 40:
        return "no data"
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    st = _load()
    st.setdefault("since", now.strftime("%Y-%m-%d"))
    st.setdefault("trades", [])
    st.setdefault("skipped", {"busy": 0, "late": 0, "gap": 0})
    st.setdefault("last_sig", {})
    note = _track(st, m15)
    sc = score_now(data)
    if sc is None:
        _save(st)
        return "score n/a" + note
    bar = sc["bar"].strftime(FMT)
    if bar != st.get("bar"):
        prev = st.get("state")
        st.update({"bar": bar, "state": sc["state"], "score": sc["score"]})
        if prev is not None and sc["state"] != 0 and sc["state"] != prev:
            side = "buy" if sc["state"] > 0 else "sell"
            last = st["last_sig"].get(side)
            st["last_sig"][side] = sc["close_t"].strftime(FMT)
            if last and (sc["close_t"] - _ts(last)) < pd.Timedelta(hours=GAP_H):
                st["skipped"]["gap"] += 1
                note += ", signal skipped (gap)"
            elif (now - sc["close_t"]) > pd.Timedelta(minutes=LATE_MIN):
                st["skipped"]["late"] += 1
                note += ", signal skipped (late)"
            elif st.get("open"):
                st["skipped"]["busy"] += 1
                note += ", signal skipped (busy)"
            else:
                e, d = sc["price"], K_ATR * sc["atr"]
                sgn = 1 if side == "buy" else -1
                st["open"] = {"t": sc["close_t"].strftime(FMT), "side": side, "entry": round(e, 2),
                              "sl": round(e - sgn * d, 2), "tp": round(e + sgn * 2 * d, 2), "atr": sc["atr"],
                              "score": sc["score"], "bars": 0, "checked": sc["close_t"].strftime(FMT)}
                note += f", paper {side} opened"
    _save(st)
    return f"score {st.get('score')}" + note


# ------------------------------------------------------------------ الملخص (أمر /score)
def _when(s: str) -> str:
    t = _ts(s)
    return f"{t:%m-%d} {_hm(t)}"


def summary_text() -> str:
    st = _load()
    if not st.get("bar"):
        return "سجل نتيجة المؤشرات: لم يبدأ بعد (يبدأ مع أول شمعة ساعة والسوق مفتوح)."
    s = st.get("score")
    zone = "منطقة شراء (65 فأعلى)" if st.get("state") == 1 else "منطقة بيع (35 فأقل)" if st.get("state") == -1 else "انتظار (بين 35 و65)"
    L = ["📐 نتيجة المؤشرات — تجربة صامتة (بدون تنبيهات)",
         "(رقم من 0 إلى 100 يجمع مؤشرات RSI وMACD وبولينجر والمتوسطات على فريم الساعة واليومي)",
         "", f"النتيجة الآن: {s:.0f} من 100 — {zone}", f"آخر تحديث: {_when(st['bar'])} بغداد · بدأ التسجيل {st.get('since', '')}"]
    op = st.get("open")
    if op:
        L += ["", f"صفقة افتراضية مفتوحة: {'شراء' if op['side'] == 'buy' else 'بيع'} من {op['entry']} "
                  f"(فُتحت {_when(op['t'])}) · الوقف {op['sl']} · الهدف {op['tp']}"]
    tr = st.get("trades", [])
    w = sum(t["result"] == "win" for t in tr)
    lo = sum(t["result"] == "loss" for t in tr)
    to = len(tr) - w - lo
    tot = sum(t["R"] for t in tr)
    L += ["", f"الصفقات المنتهية: {len(tr)} · ربح {w} · خسارة {lo} · انتهت مهلتها {to}"]
    if tr:
        L.append(f"المجموع {tot:+.1f}R · المعدل {tot / len(tr):+.2f}R للصفقة (R = مقدار المخاطرة في الصفقة الواحدة)")
        L.append("آخر الصفقات:")
        ar = {"win": "ربح ✅", "loss": "خسارة 🛑", "timeout": "انتهت المهلة ⏱"}
        for t in tr[-5:]:
            L.append(f"- {_when(t['t'])}: {'شراء' if t['side'] == 'buy' else 'بيع'} من {t['entry']} ← {ar[t['result']]} ({t['R']:+.2f}R)")
    sk = st.get("skipped", {})
    if sum(sk.values()):
        L.append(f"إشارات لم تُفتح لها صفقة: {sum(sk.values())} (صفقة أخرى مفتوحة {sk.get('busy', 0)}، مكررة {sk.get('gap', 0)}، "
                 f"البوت كان متوقفاً {sk.get('late', 0)})")
    L += ["", "كيف أقرأ هذا؟",
          "• هذه تجربة فقط وليست توصية. الفحص على 20 شهراً أعطى +0.16R للصفقة، لكن الفرق عن الدخول العشوائي لم يتأكد.",
          "• نحتاج 50 صفقة تقريباً (حوالي 3 أشهر) قبل الحكم. بهدف 2R نقطة التعادل = ربح 33% من الصفقات."]
    return "\n".join(L)
