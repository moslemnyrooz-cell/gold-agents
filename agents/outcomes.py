"""
سجل نتائج توصيات البوت (صفقات افتراضية): تأكيد سحب السيولة + البريكر بلوك.
كل توصية بيها دخول/وقف/هدف تنحفظ، وكل 15 دقيقة نشوف شنو صار:
  - ما وصل الدخول خلال 4 ساعات = انتهت · وصل الهدف قبل الدخول = فاتت
  - دخل ثم الهدف = ربح (+R) · دخل ثم الوقف = خسارة (−1R) · الاثنين بنفس الشمعة = خسارة (تحفظًا)
  - وصل الوقف بشمعة وحدة قبل ما نسجل الدخول = خسارة أيضًا (لأن السعر لازم يمر بالدخول حتى يوصل الوقف)
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core.sessions import BAGHDAD

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "outcomes.json"
KIND_AR = {"confirm": "تأكيد سحب السيولة", "breaker": "البريكر بلوك", "report": "توصية التقرير", "cisd": "CISD 5 دقائق", "pattern": "نموذج مكتشف"}
RESULT_MSG = {
    "win": ("✅", "ربحت", "السعر وصل الهدف"),
    "loss": ("🛑", "خسرت", "السعر ضرب وقف الخسارة"),
    "missed": ("⏭", "فاتت", "السعر راح للهدف بدون ما يرجع لسعر الدخول، فالصفقة ما تفعّلت"),
    "invalid": ("❎", "أُلغيت", "السعر ضرب الوقف قبل ما يوصل لسعر الدخول، فالصفقة ما تفعّلت"),
    "expired": ("⌛", "انتهت", "السعر ما وصل لسعر الدخول خلال 4 ساعات، فالصفقة ما تفعّلت"),
}


def result_message(rec: dict) -> str:
    icon, word, why = RESULT_MSG[rec["status"]]
    side = "بيع" if rec["side"] == "sell" else "شراء"
    risk = abs(rec["entry"] - rec["sl"])
    lines = [f"{icon} نتيجة توصية {side} ({KIND_AR.get(rec['kind'], '')}) — {word}",
             f"الفرصة من الساعة {rec['time'][11:16]} بغداد: دخول {rec['entry']}، وقف {rec['sl']}، هدف {rec['tp']}.",
             f"ماذا حدث؟ {why}."]
    if rec["status"] == "win":
        lines.append(f"الربح: {abs(rec['tp'] - rec['entry']):.1f}$ للأونصة (+{rec['rr']}R، يعني {rec['rr']} أضعاف المخاطرة).")
    elif rec["status"] == "loss":
        lines.append(f"الخسارة: {risk:.1f}$ للأونصة (−1R، يعني بقدر المخاطرة فقط لأن الوقف كان موجود).")
    else:
        lines.append("لا ربح ولا خسارة.")
    lines.append("الحصيلة الكاملة بأمر /stats")
    return "\n".join(lines)
EXPIRE_BARS = 16          # 4 ساعات على M15


def _read() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write(d: dict) -> None:
    FILE.parent.mkdir(exist_ok=True)
    FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def add(kind: str, side: str, entry: float, sl: float, tp: float, t, label: str = "") -> None:
    """تسجيل توصية (t = وقت الشمعة اللي انرسلت بعدها التوصية)."""
    try:
        t = pd.Timestamp(t)
        key = f"{kind}|{side}|{t:%Y-%m-%d %H:%M}"
        d = _read()
        if key in d:
            return
        risk = abs(float(entry) - float(sl))
        if risk <= 0:
            return
        d[key] = {"kind": kind, "side": side, "time": f"{t:%Y-%m-%d %H:%M}", "label": label,
                  "entry": round(float(entry), 2), "sl": round(float(sl), 2), "tp": round(float(tp), 2),
                  "rr": round(abs(float(tp) - float(entry)) / risk, 2), "status": "pending"}
        _write(d)
    except Exception:
        pass


def update(df: pd.DataFrame | None, cfg: dict | None = None) -> str:
    """يتابع التوصيات المفتوحة على شموع M15 المغلقة."""
    if df is None or len(df) < 5:
        return "no data"
    d = _read()
    h, l, cl = df.high.values, df.low.values, df.close.values
    changed = 0
    for rec in d.values():
        if rec["status"] not in ("pending", "open"):
            continue
        t = pd.Timestamp(rec["time"], tz=BAGHDAD)
        idx = [i for i, x in enumerate(df.index) if x > t]
        if not idx:
            continue
        sell = rec["side"] == "sell"
        e, sl, tp = rec["entry"], rec["sl"], rec["tp"]
        status = rec["status"]
        for n, k in enumerate(idx):
            if status == "pending":
                if (sell and h[k] >= sl) or (not sell and l[k] <= sl):
                    # إذا الدخول بين السعر والوقف (أمر معلّق عادي) فالسعر مرّ بالدخول حتى يوصل الوقف:
                    # الصفقة تفعّلت وخسرت. «أُلغيت» فقط إذا السعر ما مرّ بسعر الدخول أصلاً.
                    pc = cl[k - 1] if k > 0 else (l[k] if sell else h[k])
                    if (sell and min(l[k], pc) <= e) or (not sell and max(h[k], pc) >= e):
                        status = "loss"
                        rec["entered"] = f"{df.index[k]:%Y-%m-%d %H:%M}"
                    else:
                        status = "invalid"
                    break
                if (sell and h[k] >= e) or (not sell and l[k] <= e):
                    status = "open"
                    rec["entered"] = f"{df.index[k]:%Y-%m-%d %H:%M}"
                elif (sell and l[k] <= tp) or (not sell and h[k] >= tp):
                    status = "missed"
                    break
                elif n + 1 >= EXPIRE_BARS:
                    status = "expired"
                    break
            if status == "open":
                hit_sl = (sell and h[k] >= sl) or (not sell and l[k] <= sl)
                hit_tp = (sell and l[k] <= tp) or (not sell and h[k] >= tp)
                if hit_sl:
                    status = "loss"
                    break
                if hit_tp and rec.get("entered") != f"{df.index[k]:%Y-%m-%d %H:%M}":
                    status = "win"
                    break
        if status != rec["status"]:
            rec["status"] = status
            changed += 1
            if cfg is not None and status in RESULT_MSG and not rec.get("notified"):
                try:
                    from core.notify import telegram_send
                    if telegram_send(cfg, result_message(rec)):
                        rec["notified"] = True
                except Exception:
                    pass
    if changed:
        _write(d)
    return f"{changed} outcomes updated"


def stats_text(days: int = 7) -> str:
    d = _read()
    since = (pd.Timestamp.now(tz=BAGHDAD) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    recs = [r for r in d.values() if r["time"][:10] >= since]
    try:
        from agents.scenarios import stats_lines
        extra = stats_lines(days)
    except Exception:
        extra = []
    if not recs:
        return "\n".join([f"نتائج توصيات البوت (آخر {days} أيام)", "الخلاصة: لا توجد توصيات دخول بعد."] + extra)
    lines = [f"نتائج توصيات البوت (آخر {days} أيام)"]
    total_r, done_all, wins_all = 0.0, 0, 0
    body = []
    for kind, name in KIND_AR.items():
        rs = [r for r in recs if r["kind"] == kind]
        if not rs:
            continue
        win = [r for r in rs if r["status"] == "win"]
        loss = [r for r in rs if r["status"] == "loss"]
        rsum = sum(r["rr"] for r in win) - len(loss)
        total_r += rsum
        done_all += len(win) + len(loss)
        wins_all += len(win)
        other = len(rs) - len(win) - len(loss)
        body.append(f"- {name}: {len(rs)} توصية · ربحت {len(win)} · خسرت {len(loss)} · "
                    f"لم يصلها السعر أو ما زالت مفتوحة {other} · المجموع {rsum:+.1f}R")
    rate = f"{wins_all / done_all * 100:.0f}%" if done_all else "—"
    lines.append(f"الخلاصة: {done_all} صفقة انتهت (وصلت للهدف أو للوقف)، ربح منها {rate}، "
                 f"والمجموع {total_r:+.1f}R.")
    lines += body
    lines += ["", "كيف أقرأ هذا؟",
              "• هذه صفقات افتراضية: البوت يتابع كل توصية كأنها نُفذت، ليعرف هل كانت صحيحة.",
              "• R = مقدار المخاطرة. مثلاً لو خاطرت بـ10$: +2R يعني ربحت 20$، و-1R يعني خسرت 10$.",
              "• المجموع الموجب يعني أن التوصيات ربحت أكثر مما خسرت.",
              "• العدد القليل من الصفقات لا يكفي للحكم؛ انتظر 30 صفقة على الأقل."]
    return "\n".join(lines + extra)


def weekly(cfg: dict, now: pd.Timestamp) -> str:
    """ملخص أسبوعي يوم السبت (مرة وحدة)."""
    from core.notify import telegram_send
    week = f"{now.isocalendar().year}-W{now.isocalendar().week}"
    d = _read()
    meta = d.get("_meta") if isinstance(d.get("_meta"), dict) else {}
    if meta.get("week") == week or now.weekday() != 5:
        return "skip"
    telegram_send(cfg, stats_text(7))
    d["_meta"] = {"week": week, "kind": "_", "status": "_", "time": "0000"}
    _write(d)
    return "weekly stats sent"
