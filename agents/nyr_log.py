"""نظام نطاق نيويورك: كسر نطاق جلسة نيويورك السابقة باتجاه اليومي.

نفس قاعدة نظام نطاق آسيا بالضبط، بس النطاق والنافذة غير:
  النطاق  = جلسة نيويورك ليوم التداول السابق، 08:00 - 17:00 بتوقيت نيويورك
  النافذة = 19:00 نيويورك إلى 08:00 الصبح (يوم التداول الحالي)
  الاتجاه = إغلاق آخر يوم مكتمل مقابل منتصف آخر 20 يوم (daily_context)
  الوقف   = 0.6 × ATR(14) اليومي؛ الوقف داخل شمعة الدخول يُحسب خسارة
  الخروج  = مرحلي (core/stages.py) مع مهلة 667 شمعة

الاختبار التاريخي (2025-01-07 → 2026-11-11): 246 صفقة، 58.9% ربح،
+0.261R للصفقة، t = +3.60، أقصى تراجع 13.8R.

تحذير: ارتباطه بنظام نطاق آسيا 0.78، ويسبقه بـ133 يوم من 165 بسعر أفضل
بمعدل 0.31R. هما غالباً نفس الصفقة، فلا تُحسب فرصتين منفصلتين.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from agents.asia_log import DAYS, FMT, K_SL, RR, _close, _track, _ts, _when, daily_context
from core.daily_bias import _tday
from core.sessions import BAGHDAD, NEW_YORK
from core.timefmt import hm as _hm

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "nyr_log.json"
RANGE, WIN = (15, 24), (2, 15)   # ساعات من بداية يوم التداول (17:00 نيويورك)
MIN_BARS = 18                    # جلسة نيويورك 36 شمعة M15، نطلب نصها على الأقل


def _load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(st: dict) -> None:
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def _off(index) -> "pd.Index":
    """الساعات منذ 17:00 نيويورك، حتى يمشي يوم التداول من 0 إلى 24 بلا التفاف."""
    return (index.tz_convert(NEW_YORK).hour + 7) % 24


def _wstart(day: pd.Timestamp) -> pd.Timestamp:
    """لحظة فتح النافذة: 19:00 نيويورك من المساء الذي يبدأ فيه يوم التداول."""
    t = pd.Timestamp(day.strftime("%Y-%m-%d"), tz=NEW_YORK)
    return (t + pd.Timedelta(hours=WIN[0] - 7)).tz_convert(BAGHDAD)


def _plan(m15: pd.DataFrame, td, off, day: pd.Timestamp, prev: pd.Timestamp, d1) -> dict:
    p = {"day": day.strftime("%Y-%m-%d"), "status": "wait", "side": None}
    rng = m15[(td == prev) & (off >= RANGE[0])]
    if len(rng) < MIN_BARS:
        return {**p, "status": "no_range"}
    p.update({"hi": round(float(rng.high.max()), 2), "lo": round(float(rng.low.min()), 2)})
    ctx = daily_context(d1, day)
    if ctx is None:
        return {**p, "status": "no_daily"}
    p.update({"side": ctx["side"], "atr": round(ctx["atr"], 2), "mid": round(ctx["mid"], 2),
              "level": round(p["hi"] + 0.1, 2) if ctx["side"] == "buy" else round(p["lo"] - 0.1, 2)})
    p["checked"] = _wstart(day).strftime(FMT)
    return p


def update(data: dict, now: pd.Timestamp | None = None) -> str:
    """يُستدعى كل دورة (كل 15 دقيقة). يخطط مرة باليوم ثم يراقب الكسر."""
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
    off = _off(m15.index)
    day, hour = td[-1], int(off[-1])
    p = st.get("plan") or {}
    if p.get("day") != day.strftime("%Y-%m-%d") and hour < WIN[1] and day.day_of_week < 5:
        earlier = td[td < day]
        if not len(earlier):
            p = {"day": day.strftime("%Y-%m-%d"), "status": "no_range", "side": None}
        else:
            p = _plan(m15, td, off, day, earlier.max(), data.get("d1"))
        if first_run:
            p["status"] = "first_day"      # لا ندخل بيوم شفنا نصه فقط
        st["plan"] = p
        if p["status"] != "wait":
            st["days"][p["status"]] = st["days"].get(p["status"], 0) + 1
    if p.get("status") == "wait":
        sg = 1 if p["side"] == "buy" else -1
        in_day = (td == pd.Timestamp(p["day"]))
        win = m15[in_day & (off >= WIN[0]) & (off < WIN[1]) & (m15.index >= _ts(p["checked"]))]
        for t, o, h, l, c in zip(win.index, win.open.values, win.high.values, win.low.values, win.close.values):
            p["checked"] = (t + pd.Timedelta(minutes=15)).strftime(FMT)
            if (h >= p["level"]) if sg > 0 else (l <= p["level"]):
                e = max(p["level"], float(o)) if sg > 0 else min(p["level"], float(o))
                d = K_SL * p["atr"]
                op = {"t": t.strftime(FMT), "day": p["day"], "side": p["side"], "entry": round(e, 2),
                      "sl": round(e - sg * d, 2), "tp": round(e + sg * RR * d, 2),
                      "atr": p["atr"], "bars": 1, "checked": p["checked"]}
                p["status"] = "opened"
                st["days"]["opened"] = st["days"].get("opened", 0) + 1
                note += f", paper {p['side']} opened"
                if (l <= op["sl"]) if sg > 0 else (h >= op["sl"]):   # الوقف داخل شمعة الدخول = خسارة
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
    return f"nyr {p.get('day', '-')} {p.get('status', '-')}" + note


def summary_text() -> str:
    st = _load()
    p = st.get("plan")
    if not p:
        return "📊 نطاق نيويورك: ما عدنا خطة بعد (يبني خطته أول ما يبدأ يوم التداول)."
    day = pd.Timestamp(p["day"])
    a = _wstart(day)
    b = a + pd.Timedelta(hours=WIN[1] - WIN[0])
    L = ["📊 نظام نطاق نيويورك — تحت القياس",
         "يكسر نطاق جلسة نيويورك للبارحة باتجاه اليومي.", ""]
    L.append(f"🗓 {DAYS[day.day_of_week]} {day:%m-%d}:")
    if p.get("side"):
        ar = "شراء" if p["side"] == "buy" else "بيع"
        rel = "فوق" if p["side"] == "buy" else "تحت"
        brk = "كسر فوق" if p["side"] == "buy" else "كسر تحت"
        L.append(f"الاتجاه {ar} (الإغلاق {rel} منتصف 20 يوم {p['mid']})")
        L.append(f"النطاق {p['lo']} - {p['hi']} · الدخول عند {brk} {p['level']}")
        L.append(f"نافذة المراقبة {_hm(a)} - {_hm(b)}")
    stat = {"wait": "ننتظر الكسر", "opened": "دخلنا صفقة اليوم", "no_break": "ما صار كسر",
            "no_range": "النطاق ناقص بيانات", "no_daily": "ما عدنا سياق يومي",
            "first_day": "أول يوم تشغيل"}
    L.append(f"الحالة: {stat.get(p.get('status'), p.get('status', '-'))}")
    L.append(f"شغّال من: {st.get('since', '')}")
    for op in st.get("open", []):
        side = "شراء" if op["side"] == "buy" else "بيع"
        L.append(f"مفتوحة: {side} من {op['entry']} ({_when(op['t'])}) · وقف {op['sl']}")
    tr = st.get("trades", [])
    w = sum(t["result"] == "win" for t in tr)
    lo = sum(t["result"] == "loss" for t in tr)
    tot = sum(t["R"] for t in tr)
    L += ["", f"الصفقات: {len(tr)} · ربح {w} · خسارة {lo} · غيرها {len(tr) - w - lo}"]
    if tr:
        L.append(f"المحصلة {tot:+.1f}R · بالمعدل {tot / len(tr):+.2f}R للصفقة")
    dz = st.get("days", {})
    if dz.get("no_break"):
        L.append(f"أيام بلا كسر: {dz['no_break']}")
    L += ["", "⚠️ اختباره التاريخي موجب (246 صفقة، +0.26R للصفقة) بس ارتباطه",
          "بنظام نطاق آسيا 0.78 وغالباً يسبقه — هما نفس الصفقة تقريباً.",
          "إذا دخلت الاثنين، اعتبرهما صفقة وحدة وقسّم مخاطرتك."]
    return "\n".join(L)
