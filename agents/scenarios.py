"""
سجل تنبيهات «تحقق الآن» (الاحتمالين): أي احتمال تحقق بعد إغلاق الشمعة، وهل وصل هدفه.

لكل تنبيه:
  1) ننتظر إغلاق شمعة 15 دقيقة (اللي صار بيها التنبيه، وإذا الإغلاق بين الحدين ننتظر لحد 4 شموع).
  2) الإغلاق يحدد الاحتمال: الأول (سحب سيولة/ارتداد/كسر حسب النوع) أو الثاني (كسر حقيقي/اختراق/ارتداد).
  3) بعدها نراقب لحد 8 ساعات: وصل هدف الاحتمال = «وصل الهدف»، وصل الإلغاء أولاً = «فشل»، غير ذلك = «انتهى الوقت».
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pandas as pd

from core.sessions import BAGHDAD

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "scenarios.json"
DECIDE_BARS = 4           # لحد ساعة ننتظر إغلاق واضح
FOLLOW_BARS = 32          # 8 ساعات متابعة للهدف
_LOCK = threading.RLock()  # الخيط اللحظي يضيف والدورة الرئيسية تحدّث


def _read() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write(d: dict) -> None:
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def add(it: dict, lo: float, hi: float, ext: float, t1, t2, now) -> None:
    """it = المستوى من live_levels، lo/hi = حدود المنطقة، ext = أعلى/أدنى سعر عند التنبيه،
    t1/t2 = سعر هدف الاحتمال الأول/الثاني (أو None)."""
    try:
        now = pd.Timestamp(now)
        key = f"{it['id']}|{now:%Y-%m-%d}"
        with _LOCK:
            _add(key, it, lo, hi, ext, t1, t2, now)
    except Exception:
        pass


def _add(key, it, lo, hi, ext, t1, t2, now) -> None:
    if True:
        d = _read()
        if key in d:
            return
        d[key] = {"time": f"{now:%Y-%m-%d %H:%M}", "kind": it["kind"], "label": it["label"], "up": bool(it["up"]),
                  "role": it.get("role"), "dir": it.get("dir"), "lo": round(lo, 2), "hi": round(hi, 2),
                  "ext": round(ext, 2), "t1": t1, "t2": t2, "status": "waiting"}
        _write(d)


def _decide(rec: dict, close: float) -> int | None:
    """1 أو 2 حسب الإغلاق، أو None إذا الإغلاق بين الحدين (غير واضح بعد)."""
    lo, hi, k = rec["lo"], rec["hi"], rec["kind"]
    if k == "breaker":
        sell = rec.get("role") == "sell"
        if (sell and close < lo) or (not sell and close > hi):
            return 1                      # ارتداد
        if (sell and close > hi) or (not sell and close < lo):
            return 2                      # اختراق
        return None
    if k == "ob_break":
        bull = rec.get("dir") == "bull"
        if (bull and close < lo) or (not bull and close > hi):
            return 1                      # كسر
        if (bull and close > hi) or (not bull and close < lo):
            return 2                      # ارتداد
        return None
    up = rec["up"]
    return 1 if ((close < lo) if up else (close > hi)) else 2   # 1 = سحب سيولة، 2 = كسر حقيقي


def _down(rec: dict, sc: int) -> bool:
    """هل الاحتمال باتجاه النزول؟"""
    k = rec["kind"]
    if k == "breaker":
        sell = rec.get("role") == "sell"
        return sell if sc == 1 else not sell
    if k == "ob_break":
        bull = rec.get("dir") == "bull"
        return bull if sc == 1 else not bull
    return rec["up"] if sc == 1 else not rec["up"]


def update(df: pd.DataFrame | None) -> str:
    if df is None or len(df) < 5:
        return "no data"
    with _LOCK:
        return _update(df)


def _update(df: pd.DataFrame) -> str:
    d = _read()
    changed = 0
    h, l, c = df.high.values, df.low.values, df.close.values
    for rec in d.values():
        if rec.get("status") not in ("waiting", "following"):
            continue
        t = pd.Timestamp(rec["time"], tz=BAGHDAD)
        idx = [i for i, x in enumerate(df.index) if x + pd.Timedelta(minutes=15) > t]
        if not idx:
            continue
        st = rec["status"]
        if st == "waiting":
            for n, k in enumerate(idx[:DECIDE_BARS]):
                sc = _decide(rec, float(c[k]))
                if sc:
                    rec.update(scenario=sc, decided=f"{df.index[k]:%Y-%m-%d %H:%M}", status="following")
                    st = "following"
                    break
            else:
                if len(idx) >= DECIDE_BARS:
                    rec["status"], st = "unclear", "unclear"
        if st == "following":
            sc = rec["scenario"]
            down = _down(rec, sc)
            target = rec.get("t1") if sc == 1 else rec.get("t2")
            # الإلغاء: للسحب = ذيل التنبيه، للباقي = الطرف الثاني من المنطقة
            if rec["kind"] == "level" and sc == 1:
                inval = rec["ext"]
            else:
                inval = rec["hi"] if down else rec["lo"]
            dk = [i for i, x in enumerate(df.index) if f"{x:%Y-%m-%d %H:%M}" > rec["decided"]]
            for n, k in enumerate(dk):
                if (down and h[k] > inval + 0.3) or (not down and l[k] < inval - 0.3):
                    rec["status"] = "failed"
                    break
                if target is not None and ((down and l[k] <= target) or (not down and h[k] >= target)):
                    rec["status"] = "target"
                    break
                if n + 1 >= FOLLOW_BARS:
                    rec["status"] = "expired"
                    break
        if rec["status"] != "waiting" or st != "waiting":
            changed += 1
    _write(d)
    return f"{changed} scenarios tracked"


SC_NAME = {"level": ("سحب سيولة", "كسر حقيقي"), "breaker": ("ارتداد", "اختراق"), "ob_break": ("كسر", "ارتداد")}


def stats_lines(days: int = 7) -> list[str]:
    d = _read()
    since = (pd.Timestamp.now(tz=BAGHDAD) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    recs = [r for r in d.values() if r.get("time", "")[:10] >= since]
    if not recs:
        return ["", "تنبيهات «تحقق الآن» (الاحتمالين): لا توجد تنبيهات مسجلة بعد."]
    dec = [r for r in recs if r.get("scenario")]
    s1 = sum(1 for r in dec if r["scenario"] == 1)
    s2 = len(dec) - s1
    tg = sum(1 for r in recs if r["status"] == "target")
    fl = sum(1 for r in recs if r["status"] == "failed")
    ex = sum(1 for r in recs if r["status"] == "expired")
    op = sum(1 for r in recs if r["status"] in ("waiting", "following"))
    un = sum(1 for r in recs if r["status"] == "unclear")
    ended = tg + fl + ex
    rate = f"{tg / ended * 100:.0f}%" if ended else "—"
    out = ["", f"تنبيهات «تحقق الآن» (آخر {days} أيام): {len(recs)} تنبيه",
           f"- تحقق الاحتمال الأول (سحب سيولة / ارتداد): {s1} مرة",
           f"- تحقق الاحتمال الثاني (كسر حقيقي / اختراق): {s2} مرة",
           f"- بعد ما تحدد الاحتمال: وصل الهدف {tg} · فشل (رجع السعر عكسه) {fl} · ما وصل خلال 8 ساعات {ex}",
           f"- نسبة الوصول للهدف: {rate}" + (f" · ما زالت تحت المتابعة {op}" if op else "")
           + (f" · إغلاق غير واضح {un}" if un else "")]
    out.append("يعني: إذا انتظرت إغلاق الشمعة ودخلت مع الاحتمال اللي تحقق، هذه النسبة تقريباً كم مرة وصل الهدف.")
    return out
