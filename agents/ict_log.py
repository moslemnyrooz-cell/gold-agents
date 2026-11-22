"""
سجل صامت ثالث: «نموذج ICT الحرفي» كما يشرحه في محاضرة Model 13 والحلقة 41 — تجربة حية بدون أي تنبيه.

يأخذ نفس فرص موديل CISD (سحب/منطقة ← CISD ← فجوة FVG) لكن بقواعد الدخول والوقف والهدف الحرفية:
  الدخول: أمر معلّق عند أول حافة للفجوة (أول لمسة)، وليس منتصفها.
  الوقف: عند طرف أول شمعة من شموع الفجوة الثلاث (وقف ضيق).
  الهدف: أقرب سيولة معاكسة لم تُسحب بعد (قمة/قاع جلسة أو اليوم السابق) بشرط أن تبعد 1R على الأقل.
  المهلة: إذا لم يتفعّل الأمر خلال 4 ساعات يُلغى.

الفحص التاريخي (22 شهراً، 14 نوفمبر 2026): النسخة الموجبة الوحيدة كانت جلسة بعد الظهر في نيويورك
(1:30–4:00 مساءً): 74 صفقة، ربح 19% فقط، لكن المعدل +0.57R لأن الصفقة الرابحة كبيرة. النتيجة غير مؤكدة
إحصائياً (كل الربح من 14 صفقة)، لذلك هذا سجل للتجربة فقط. نسجّل كل الأوقات ونميّز جلسة بعد الظهر.

هذا الملف لا يرسل أي رسالة تيليجرام. الملخص يظهر مع أمر /score.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pandas as pd

from core.sessions import BAGHDAD
from core.timefmt import hm as _hm

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "ict_log.json"
FMT = "%Y-%m-%d %H:%M"
SPREAD = 0.3
EXPIRE_MIN = 240          # 4 ساعات لتفعيل الأمر
MAX_DAYS = 7              # صفقة مفتوحة أكثر من أسبوع تُغلق «انتهت المهلة»
MIN_RISK = 0.5
_LOCK = threading.Lock()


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


def window_of(t: pd.Timestamp) -> str:
    """نافذة ICT حسب توقيت نيويورك للحظة اكتشاف الفرصة: PM = 1:30–4:00 مساءً، AM = 8:30–11:00 صباحاً."""
    ny = pd.Timestamp(t).tz_convert("America/New_York")
    m = ny.hour * 60 + ny.minute
    return "PM" if 810 < m <= 960 else ("AM" if 510 < m <= 660 else "other")


def plan(s: dict, m5: pd.DataFrame, levels: list[dict]) -> dict | None:
    """يحسب الدخول/الوقف/الهدف الحرفي لفرصة جاهزة من cisd.evaluate. None أو {'skip': السبب} إذا لا تنطبق."""
    sell = s["side"] == "sell"
    lo, hi = float(s["fvg"][0]), float(s["fvg"][1])
    h, l = m5.high.values, m5.low.values
    j = None
    for i in range(max(int(s["k"]), 1), len(m5) - 1):
        if sell and l[i - 1] == hi and h[i + 1] == lo:
            j = i
            break
        if (not sell) and h[i - 1] == lo and l[i + 1] == hi:
            j = i
            break
    if j is None:
        return None
    entry = lo if sell else hi                               # أول حافة يلمسها السعر عند الرجوع
    sl = float(h[j - 1]) if sell else float(l[j - 1])        # طرف أول شمعة من شموع الفجوة
    risk = abs(entry - sl)
    if risk < MIN_RISK:
        return {"skip": "tiny_stop"}
    if j + 2 <= len(m5) - 1 and ((h[j + 2:].max() >= entry) if sell else (l[j + 2:].min() <= entry)):
        return {"skip": "touched"}                           # السعر رجع للفجوة قبل اكتمال الإشارة
    sg = -1 if sell else 1
    opp = sorted((float(x["price"]) for x in levels
                  if x.get("intact") and x.get("side") == ("low" if sell else "high")
                  and sg * (float(x["price"]) - entry) / risk >= 1.0), reverse=sell)
    if not opp:
        return {"skip": "no_target"}
    t = m5.index[-1] + pd.Timedelta(minutes=5)
    return {"t": t.strftime(FMT), "side": s["side"], "entry": round(entry, 2), "sl": round(sl, 2), "tp": round(opp[0], 2),
            "risk": round(risk, 2), "rr": round(abs(opp[0] - entry) / risk, 2), "win": window_of(t),
            "status": "pending", "checked": t.strftime(FMT)}


def consider(s: dict, m5: pd.DataFrame, levels: list[dict]) -> str:
    """تُستدعى من cisd.run لكل فرصة جاهزة جديدة. تسجّل أمراً افتراضياً إذا انطبقت القواعد."""
    p = plan(s, m5, levels or [])
    with _LOCK:
        st = _load()
        st.setdefault("since", pd.Timestamp.now(tz=BAGHDAD).strftime("%Y-%m-%d"))
        st.setdefault("orders", [])
        st.setdefault("trades", [])
        st.setdefault("skipped", {})
        if p is None or "skip" in p:
            k = (p or {}).get("skip", "no_fvg")
            st["skipped"][k] = st["skipped"].get(k, 0) + 1
            _save(st)
            return f"ict skip {k}"
        st["orders"].append(p)
        _save(st)
    return f"ict order {p['side']} ({p['win']})"


def _step(o: dict, t: pd.Timestamp, hi: float, lo: float, close: float) -> dict | None:
    """شمعة واحدة على أمر/صفقة. يرجع سجل الصفقة المنتهية أو None إذا ما زال مفتوحاً."""
    sell = o["side"] == "sell"
    e, sl, tp, risk = o["entry"], o["sl"], o["tp"], o["risk"]
    just = False
    if o["status"] == "pending":
        if (lo <= tp) if sell else (hi >= tp):
            return {**o, "status": "missed", "R": 0.0, "exit_t": t.strftime(FMT)}
        if (hi >= e) if sell else (lo <= e):
            o["status"], o["open_t"], just = "open", t.strftime(FMT), True
        elif t >= _ts(o["t"]) + pd.Timedelta(minutes=EXPIRE_MIN):
            return {**o, "status": "expired", "R": 0.0, "exit_t": t.strftime(FMT)}
        else:
            return None
    if (hi >= sl) if sell else (lo <= sl):                    # الوقف والهدف بنفس الشمعة = خسارة (تحفظاً)
        return {**o, "status": "loss", "R": round(-1 - SPREAD / risk, 2), "exit_t": t.strftime(FMT)}
    if not just and ((lo <= tp) if sell else (hi >= tp)):
        return {**o, "status": "win", "R": round(abs(tp - e) / risk - SPREAD / risk, 2), "exit_t": t.strftime(FMT)}
    if t >= _ts(o["open_t"]) + pd.Timedelta(days=MAX_DAYS):
        sg = -1 if sell else 1
        return {**o, "status": "timeout", "R": round(sg * (close - e) / risk - SPREAD / risk, 2), "exit_t": t.strftime(FMT)}
    return None


def update(bars: pd.DataFrame | None, step_min: int = 5, stale_min: int = 0) -> str:
    """تحديث الأوامر على الشموع المغلقة الجديدة. step_min = طول الشمعة.
    stale_min > 0: يعالج فقط الأوامر التي لم تُحدَّث منذ هذه المدة (احتياط بشموع 15 دقيقة إذا توقف الخيط اللحظي)."""
    if bars is None or len(bars) < 2:
        return "ict no data"
    closed = 0
    with _LOCK:
        st = _load()
        orders = st.get("orders") or []
        if not orders:
            return "ict 0 open"
        end = bars.index[-1] + pd.Timedelta(minutes=step_min)
        keep = []
        for o in orders:
            chk = _ts(o["checked"])
            if stale_min and end - chk < pd.Timedelta(minutes=stale_min):
                keep.append(o)
                continue
            seg = bars[bars.index >= chk]
            done = None
            for t, hi, lo, c in zip(seg.index, seg.high.values, seg.low.values, seg.close.values):
                o["checked"] = (t + pd.Timedelta(minutes=step_min)).strftime(FMT)
                done = _step(o, t, float(hi), float(lo), float(c))
                if done:
                    break
            if done:
                done.pop("checked", None)
                st.setdefault("trades", []).append(done)
                closed += 1
            else:
                keep.append(o)
        st["orders"] = keep
        st["trades"] = st.get("trades", [])[-500:]
        _save(st)
    return f"ict {len(keep)} open, {closed} closed"


# ------------------------------------------------------------------ الملخص (ضمن أمر /score)
def _when(s: str) -> str:
    t = _ts(s)
    return f"{t:%m-%d} {_hm(t)}"


def _line(name: str, tr: list[dict]) -> str:
    done = [t for t in tr if t["status"] in ("win", "loss", "timeout")]
    if not done:
        return f"{name}: لا صفقات منتهية بعد"
    w = sum(t["status"] == "win" for t in done)
    tot = sum(t["R"] for t in done)
    return (f"{name}: {len(done)} صفقة · ربح {w} · خسارة {len(done) - w} · المجموع {tot:+.1f}R "
            f"(المعدل {tot / len(done):+.2f}R للصفقة)")


def summary_text() -> str:
    st = _load()
    if not st.get("since"):
        return "🎯 نموذج ICT الحرفي: لم يبدأ التسجيل بعد (يبدأ مع أول فرصة والسوق مفتوح)."
    tr = st.get("trades", [])
    pm = [t for t in tr if t.get("win") == "PM"]
    rest = [t for t in tr if t.get("win") != "PM"]
    orders = st.get("orders", [])
    L = ["🎯 نموذج ICT الحرفي — تجربة صامتة (بدون تنبيهات)",
         "(دخول عند أول حافة للفجوة، وقف ضيق عند أول شمعة من الفجوة، والهدف أقرب سيولة معاكسة)", "",
         _line("جلسة بعد الظهر في نيويورك (النسخة المختبَرة)", pm), _line("باقي الأوقات (للمقارنة)", rest),
         f"بدأ التسجيل {st.get('since', '')} · أوامر قائمة الآن: {len(orders)}"]
    for o in orders[-3:]:
        state = "مفتوحة" if o["status"] == "open" else "أمر معلّق"
        L.append(f"- {state}: {'بيع' if o['side'] == 'sell' else 'شراء'} من {o['entry']} · الوقف {o['sl']} · "
                 f"الهدف {o['tp']} ({o['rr']:.1f}R) · {_when(o['t'])}")
    last = [t for t in tr if t["status"] in ("win", "loss", "timeout")][-4:]
    if last:
        ar = {"win": "ربح ✅", "loss": "خسارة 🛑", "timeout": "انتهت المهلة ⏱"}
        L.append("آخر الصفقات:")
        for t in last:
            L.append(f"- {_when(t['t'])}: {'بيع' if t['side'] == 'sell' else 'شراء'} من {t['entry']} ← {ar[t['status']]} ({t['R']:+.2f}R)")
    L += ["", "• تجربة فقط وليست توصية. هذه الطريقة تخسر أغلب صفقاتها (تاريخياً 4 من كل 5) وتعتمد على صفقة رابحة كبيرة، "
              "وأفضليتها لم تتأكد. نحتاج 50 صفقة تقريباً في جلسة بعد الظهر قبل الحكم."]
    return "\n".join(L)
