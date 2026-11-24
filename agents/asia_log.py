"""
سجل صامت: «كسر نطاق آسيا مع الاتجاه» — تجربة حية بدون أي تنبيه وبدون طلب بيانات إضافي.

القاعدة (نفس الفحص التاريخي في 14 نوفمبر 2026، مأخوذة من الدخول البديل في نموذجي Charter 2 و3):
  نطاق آسيا = أعلى وأدنى سعر من 7:00 مساءً إلى منتصف الليل بتوقيت نيويورك.
  الاتجاه = إغلاق آخر يوم مكتمل فوق منتصف نطاق آخر 20 يوماً (صاعد) أو تحته (هابط).
  من 2:00 فجراً إلى 11:00 صباحاً نيويورك: شراء عند كسر قمة آسيا إذا الاتجاه صاعد، بيع عند كسر قاعها إذا هابط.
  الوقف 0.6 من متوسط مدى اليوم (14 يوماً)، الهدف 1.5 ضعف الوقف، مهلة 7 أيام تداول تقريباً، صفقة واحدة باليوم.

الفحص التاريخي (22 شهراً): 261 صفقة، ربح 49%، +0.21R للصفقة؛ نفس الكسر ضد الاتجاه -0.06R (z = 2.6، غير مؤكد).
الدخول مع الاتجاه بدون انتظار الكسر أعطى +0.10R، يعني نصف الربح تقريباً مصدره الاتجاه نفسه. لذلك هذا سجل للتجربة فقط.

هذا الملف لا يرسل أي رسالة تيليجرام. الملخص يظهر مع أمر /score.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from agents.score_backtest import SPREAD
from core.daily_bias import _tday
from core.sessions import BAGHDAD, NEW_YORK
from core import stages
from core.timefmt import hm as _hm

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "asia_log.json"
FMT = "%Y-%m-%d %H:%M"
K_SL, RR = 0.6, 1.5       # RR للصفقات القديمة فقط؛ الجديدة خروج مرحلي (core/stages.py)
MAX_BARS = 667            # 2000 شمعة 5 دقائق في الفحص = 667 شمعة 15 دقيقة تقريباً
ASIA_H, WIN = 19, (2, 11)  # ساعات نيويورك
MIN_ASIA = 10             # أقل عدد شموع 15 دقيقة لنطاق آسيا (ساعتان ونصف مثل الفحص)
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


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


def daily_context(d1: pd.DataFrame | None, day: pd.Timestamp) -> dict | None:
    """الاتجاه ومتوسط المدى من الأيام المكتملة قبل يوم التداول `day`."""
    if d1 is None or len(d1) < 22:
        return None
    idx = d1.index.tz_localize(None) if d1.index.tz is not None else d1.index
    k = idx.normalize()
    d = d1[(k < day) & (k.day_of_week < 5)]
    if len(d) < 21 or (day - k[(k < day) & (k.day_of_week < 5)][-1]).days > 4:
        return None
    d = d.iloc[-21:]
    pc = d.close.shift(1)
    tr = pd.concat([d.high - d.low, (d.high - pc).abs(), (d.low - pc).abs()], axis=1).max(axis=1)
    atr = float(tr.iloc[-14:].mean())
    mid = float((d.high.iloc[-20:].max() + d.low.iloc[-20:].min()) / 2)
    c = float(d.close.iloc[-1])
    if not atr > 0 or c == mid:
        return None
    return {"atr": atr, "mid": mid, "close": c, "side": "buy" if c > mid else "sell"}


def _close(st: dict, op: dict, t: pd.Timestamp, res: str, c: float, R: float | None = None) -> None:
    side = 1 if op["side"] == "buy" else -1
    new = stages.staged(op)
    d = stages.arm(op)["d0"] if new else abs(op["entry"] - op["sl"])
    if R is None:
        R = -1.0 if res == "loss" else (RR if res == "win" else side * (float(c) - op["entry"]) / d)
    rec = {**{k: op[k] for k in ("t", "day", "side", "entry", "sl", "tp", "atr")},
           "exit_t": (t + pd.Timedelta(minutes=15)).strftime(FMT), "result": res,
           "R": round(R - SPREAD / d, 2)}
    if new:
        rec.update(stages.record(op))
    st.setdefault("trades", []).append(rec)


def _track(st: dict, m15: pd.DataFrame) -> str:
    """تحديث الصفقات الافتراضية المفتوحة على الشموع المغلقة الجديدة."""
    note, keep = "", []
    for op in st.get("open", []):
        side = 1 if op["side"] == "buy" else -1
        bars = m15[m15.index >= _ts(op["checked"])]
        done = False
        for t, h, l, c in zip(bars.index, bars.high.values, bars.low.values, bars.close.values):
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
                _close(st, op, t, res, c, R)
                note += f", trade closed {res}"
                done = True
                break
        if not done:
            keep.append(op)
    st["open"] = keep
    return note


def _plan(m15: pd.DataFrame, td, hrs, day: pd.Timestamp, d1) -> dict:
    p = {"day": day.strftime("%Y-%m-%d"), "status": "wait", "side": None}
    asia = m15[(td == day) & (hrs >= ASIA_H)]
    if len(asia) < MIN_ASIA:
        return {**p, "status": "no_range"}
    p.update({"hi": round(float(asia.high.max()), 2), "lo": round(float(asia.low.min()), 2)})
    ctx = daily_context(d1, day)
    if ctx is None:
        return {**p, "status": "no_daily"}
    p.update({"side": ctx["side"], "atr": round(ctx["atr"], 2), "mid": round(ctx["mid"], 2),
              "level": round(p["hi"] + 0.1, 2) if ctx["side"] == "buy" else round(p["lo"] - 0.1, 2)})
    p["checked"] = pd.Timestamp(f"{p['day']} {WIN[0]:02d}:00", tz=NEW_YORK).tz_convert(BAGHDAD).strftime(FMT)
    return p


def update(data: dict, now: pd.Timestamp | None = None) -> str:
    """تُستدعى بعد كل تحليل (كل 15 دقيقة). لا ترسل أي شيء."""
    m15 = (data or {}).get("entry")
    if m15 is None or len(m15) < 40:
        return "no data"
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    st = _load()
    first_run = "since" not in st
    st.setdefault("since", now.strftime("%Y-%m-%d"))
    st.setdefault("trades", [])
    st.setdefault("open", [])
    st.setdefault("days", {})
    note = _track(st, m15)
    td = _tday(m15.index)
    hrs = m15.index.tz_convert(NEW_YORK).hour
    day, hour = td[-1], int(hrs[-1])
    p = st.get("plan") or {}
    if p.get("day") != day.strftime("%Y-%m-%d") and hour < 17 and day.day_of_week < 5:   # بعد منتصف ليل نيويورك: نطاق آسيا اكتمل
        p = _plan(m15, td, hrs, day, data.get("d1"))
        if first_run:
            p["status"] = "first_day"          # يوم التشغيل الأول لا يُحسب (حتى لا تُفتح صفقة بأثر رجعي)
        st["plan"] = p
        if p["status"] != "wait":
            st["days"][p["status"]] = st["days"].get(p["status"], 0) + 1
    if p.get("status") == "wait":
        sg = 1 if p["side"] == "buy" else -1
        in_day = (td == pd.Timestamp(p["day"]))
        win = m15[in_day & (hrs >= WIN[0]) & (hrs < WIN[1]) & (m15.index >= _ts(p["checked"]))]
        for t, o, h, l, c in zip(win.index, win.open.values, win.high.values, win.low.values, win.close.values):
            p["checked"] = (t + pd.Timedelta(minutes=15)).strftime(FMT)
            if (h >= p["level"]) if sg > 0 else (l <= p["level"]):
                e = max(p["level"], float(o)) if sg > 0 else min(p["level"], float(o))
                d = K_SL * p["atr"]
                op = {"t": t.strftime(FMT), "day": p["day"], "side": p["side"], "entry": round(e, 2), "sl": round(e - sg * d, 2),
                      "tp": round(e + sg * RR * d, 2), "atr": p["atr"], "bars": 1, "checked": p["checked"]}
                p["status"] = "opened"
                st["days"]["opened"] = st["days"].get("opened", 0) + 1
                note += f", paper {p['side']} opened"
                if (l <= op["sl"]) if sg > 0 else (h >= op["sl"]):      # الوقف بنفس شمعة الدخول = خسارة (الهدف لا يُحسب بها)
                    _close(st, op, t, "loss", c)
                    note += ", trade closed loss"
                else:
                    st["open"].append(op)
                    note += _track(st, m15)
                break
        ended = (td[-1] != pd.Timestamp(p["day"])) or hour >= WIN[1]
        if p["status"] == "wait" and ended:
            p["status"] = "no_break"
            st["days"]["no_break"] = st["days"].get("no_break", 0) + 1
    _save(st)
    return f"asia {p.get('day', '-')} {p.get('status', '-')}" + note


def _when(s: str) -> str:
    t = _ts(s)
    return f"{t:%m-%d} {_hm(t)}"


def summary_text() -> str:
    st = _load()
    p = st.get("plan")
    if not p:
        return "🌏 كسر نطاق آسيا: لم يبدأ التسجيل بعد (يبدأ مع أول يوم تداول والسوق مفتوح)."
    L = ["🌏 كسر نطاق آسيا مع الاتجاه — تجربة صامتة (بدون تنبيهات)",
         "(نطاق آسيا = أعلى وأدنى سعر في أول الليل. إذا الاتجاه صاعد وانكسرت قمة النطاق = شراء، وإذا هابط وانكسر قاعه = بيع)", ""]
    day = pd.Timestamp(p["day"])
    a, b = (pd.Timestamp(f"{p['day']} {h:02d}:00", tz=NEW_YORK).tz_convert(BAGHDAD) for h in WIN)
    head = f"خطة {DAYS[day.day_of_week]} {day:%m-%d}: "
    if p.get("side"):
        ar = "صاعد" if p["side"] == "buy" else "هابط"
        rel = "فوق" if p["side"] == "buy" else "تحت"
        L.append(head + f"الاتجاه {ar} (السعر {rel} منتصف آخر 20 يوماً {p['mid']})")
        L.append(f"نطاق آسيا {p['lo']} – {p['hi']} · {'شراء فوق' if p['side'] == 'buy' else 'بيع تحت'} {p['level']}"
                 f" · وقت الانتظار من {_hm(a)} إلى {_hm(b)} بغداد")
    stat = {"wait": "بانتظار الكسر ⏳", "opened": "حصل الكسر وفُتحت صفقة افتراضية", "no_break": "انتهى الوقت بدون كسر، لا صفقة",
            "no_range": "بيانات نطاق آسيا ناقصة، لا صفقة", "no_daily": "بيانات الأيام ناقصة، لا صفقة",
            "first_day": "يوم التشغيل الأول لا يُحسب، التسجيل يبدأ من يوم التداول التالي"}
    L.append((head if not p.get("side") else "الحالة: ") + stat.get(p.get("status"), "-"))
    L.append(f"بدأ التسجيل {st.get('since', '')}")
    for op in st.get("open", []):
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
    dz = st.get("days", {})
    if dz.get("no_break"):
        L.append(f"أيام بدون كسر: {dz['no_break']}")
    L += ["", "• تجربة فقط وليست توصية. في الفحص التاريخي (22 شهراً) ربحت 49% من 261 صفقة بمعدل +0.21R، "
              "لكن الفرق لم يتأكد إحصائياً ونصف الربح تقريباً مصدره الاتجاه نفسه. الوقف واسع (0.6 من مدى اليوم). "
              "نحتاج 50 صفقة تقريباً قبل الحكم."]
    return "\n".join(L)
