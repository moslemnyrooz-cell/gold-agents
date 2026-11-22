"""
سجل صامت ثانٍ: «اختراق 55 ساعة» (أبسط طريقة لتتبع الاتجاه) — تجربة حية بدون أي تنبيه وبدون طلب بيانات إضافي.

القاعدة (نفس الفحص التاريخي في 14 نوفمبر 2026):
  شمعة ساعة تغلق فوق أعلى سعر في آخر 55 ساعة = شراء · تغلق تحت أدنى سعر في آخر 55 ساعة = بيع
  (الإشارة عند أول شمعة تخترق فقط). الصفقة الافتراضية مثل سجل نتيجة المؤشرات:
  دخول على سعر الإغلاق، وقف 1.5×ATR الساعة، هدف 2R، مهلة 48 ساعة تداول، صفقة وحدة بنفس الوقت.

الفحص التاريخي: ربح 43% و +0.27R للصفقة في أول 12 شهراً، لكن الشراء العشوائي بنفس الفترة أعطى +0.07R
(الذهب كان صاعداً بقوة)، والفرق لم يتأكد إحصائياً. لذلك هذا سجل للتجربة فقط.

هذا الملف لا يرسل أي رسالة تيليجرام. الملخص يظهر مع أمر /score.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from agents.score_backtest import K_ATR, atr
from agents.score_log import FMT, LATE_MIN, _hm, _track, _ts, h1_frame
from core.sessions import BAGHDAD

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "breakout_log.json"
N = 55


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


def signal_now(data: dict) -> dict | None:
    """حالة آخر شمعة ساعة مكتملة: هل هي أول شمعة تغلق خارج نطاق آخر 55 ساعة؟"""
    h1 = h1_frame(data)
    if h1 is None or len(h1) < N + 20:
        return None
    hi, lo = h1.high.shift(1).rolling(N).max(), h1.low.shift(1).rolling(N).min()
    up, dn = h1.close > hi, h1.close < lo
    a = float(atr(h1).iloc[-1])
    if not a > 0:
        return None
    side = 1 if (up.iloc[-1] and not up.iloc[-2]) else (-1 if (dn.iloc[-1] and not dn.iloc[-2]) else 0)
    return {"bar": h1.index[-1], "close_t": h1.index[-1] + pd.Timedelta(hours=1), "side": side, "atr": round(a, 2),
            "price": float(h1.close.iloc[-1]),
            "hi": round(float(h1.high.iloc[-N:].max()), 2), "lo": round(float(h1.low.iloc[-N:].min()), 2)}


def update(data: dict, now: pd.Timestamp | None = None) -> str:
    """تُستدعى بعد كل تحليل (كل 15 دقيقة). لا ترسل أي شيء."""
    m15 = (data or {}).get("entry")
    if m15 is None or len(m15) < 40:
        return "no data"
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    st = _load()
    st.setdefault("since", now.strftime("%Y-%m-%d"))
    st.setdefault("trades", [])
    st.setdefault("skipped", {"busy": 0, "late": 0})
    note = _track(st, m15)
    sg = signal_now(data)
    if sg is None:
        _save(st)
        return "breakout n/a" + note
    bar = sg["bar"].strftime(FMT)
    if bar != st.get("bar"):
        first_run = st.get("bar") is None
        st.update({"bar": bar, "hi": sg["hi"], "lo": sg["lo"], "price": round(sg["price"], 2)})
        if sg["side"] and not first_run:
            side = "buy" if sg["side"] > 0 else "sell"
            if (now - sg["close_t"]) > pd.Timedelta(minutes=LATE_MIN):
                st["skipped"]["late"] += 1
                note += ", signal skipped (late)"
            elif st.get("open"):
                st["skipped"]["busy"] += 1
                note += ", signal skipped (busy)"
            else:
                e, d = sg["price"], K_ATR * sg["atr"]
                st["open"] = {"t": sg["close_t"].strftime(FMT), "side": side, "entry": round(e, 2),
                              "sl": round(e - sg["side"] * d, 2), "tp": round(e + sg["side"] * 2 * d, 2), "atr": sg["atr"],
                              "score": 0, "bars": 0, "checked": sg["close_t"].strftime(FMT)}
                note += f", paper {side} opened"
    _save(st)
    return f"breakout {st.get('lo')}-{st.get('hi')}" + note


def _when(s: str) -> str:
    t = _ts(s)
    return f"{t:%m-%d} {_hm(t)}"


def summary_text() -> str:
    st = _load()
    if not st.get("bar"):
        return "📦 اختراق 55 ساعة: لم يبدأ التسجيل بعد (يبدأ مع أول شمعة ساعة والسوق مفتوح)."
    L = ["📦 اختراق 55 ساعة — تجربة صامتة (بدون تنبيهات)",
         "(إذا أغلقت شمعة الساعة فوق أعلى سعر في آخر 55 ساعة = شراء، وتحت أدنى سعر = بيع)", "",
         f"حدود الاختراق الآن: فوق {st.get('hi')} شراء · تحت {st.get('lo')} بيع · السعر {st.get('price')}",
         f"آخر تحديث: {_when(st['bar'])} بغداد · بدأ التسجيل {st.get('since', '')}"]
    op = st.get("open")
    if op:
        L += ["", f"صفقة افتراضية مفتوحة: {'شراء' if op['side'] == 'buy' else 'بيع'} من {op['entry']} "
                  f"(فُتحت {_when(op['t'])}) · الوقف {op['sl']} · الهدف {op['tp']}"]
    tr = st.get("trades", [])
    w = sum(t["result"] == "win" for t in tr)
    lo = sum(t["result"] == "loss" for t in tr)
    tot = sum(t["R"] for t in tr)
    L += ["", f"الصفقات المنتهية: {len(tr)} · ربح {w} · خسارة {lo} · انتهت مهلتها {len(tr) - w - lo}"]
    if tr:
        L.append(f"المجموع {tot:+.1f}R · المعدل {tot / len(tr):+.2f}R للصفقة")
        ar = {"win": "ربح ✅", "loss": "خسارة 🛑", "timeout": "انتهت المهلة ⏱"}
        L.append("آخر الصفقات:")
        for t in tr[-5:]:
            L.append(f"- {_when(t['t'])}: {'شراء' if t['side'] == 'buy' else 'بيع'} من {t['entry']} ← {ar[t['result']]} ({t['R']:+.2f}R)")
    sk = st.get("skipped", {})
    if sum(sk.values()):
        L.append(f"إشارات لم تُفتح لها صفقة: {sum(sk.values())} (صفقة أخرى مفتوحة {sk.get('busy', 0)}، البوت كان متوقفاً {sk.get('late', 0)})")
    L += ["", "• تجربة فقط وليست توصية. في الفحص التاريخي ربحت 43% من الصفقات، لكن الذهب كان صاعداً بقوة "
              "والشراء العشوائي كان يربح أيضاً، فالأفضلية لم تتأكد. نحتاج 50 صفقة تقريباً قبل الحكم."]
    return "\n".join(L)
