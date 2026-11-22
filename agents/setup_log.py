"""
سجل الفرص: كل فرصة CISD يشوفها البوت تنحفظ هنا مع صفاتها، سواء انرسلت توصية كاملة أو «للمتابعة فقط» أو ما انرسلت.
بعدها نتابع بصمت (بدون رسائل) شنو صار:
  - الصفقة الافتراضية: ربح / خسارة / فاتت / أُلغيت / انتهت (نفس قواعد سجل النتائج).
  - الارتداد من المنطقة خلال 8 ساعات (نفس قياس الدراسة، من إغلاق شمعة التفاعل):
      ارتداد كبير (3 ATR قبل −1.5) / ارتد أولاً (1.5 قبل −1.5) / كسر أولاً / بدون حركة.
الهدف: بعد كم أسبوع نعرف بالأرقام أي شرط يفيد وأي شرط يضر (OTE، الماكرو، قوة المنطقة، الجلسة...).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from core.sessions import BAGHDAD

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "setups.json"
HORIZON = 16              # مهلة الدخول: 4 ساعات على M15
BOUNCE_BARS = 32          # متابعة الارتداد: 8 ساعات
SENT_AR = {"ready": "توصية كاملة", "watch": "للمتابعة فقط", "none": "لم تُرسل"}


def _read() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write(d: dict) -> None:
    FILE.parent.mkdir(exist_ok=True)
    keys = sorted(d)[-3000:]
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: d[k] for k in keys}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, FILE)


def add(s: dict, poi_time, cisd_time, zone: dict | None, blockers: list[str], sent: str, skip: str = "",
        atr15: float | None = None) -> None:
    """s = ناتج cisd.evaluate. sent = ready | watch | none."""
    try:
        key = f"{pd.Timestamp(cisd_time):%Y-%m-%d %H:%M}|{s['side']}"
        d = _read()
        if key in d:
            return
        z = zone or {}
        d[key] = {
            "time": f"{pd.Timestamp(poi_time):%Y-%m-%d %H:%M}", "cisd_time": f"{pd.Timestamp(cisd_time):%Y-%m-%d %H:%M}",
            "side": s["side"], "label": s["poi"].get("label", ""), "level": s["poi"].get("level"),
            "grp": z.get("grp"), "react": z.get("react"), "touch": z.get("touch"), "session": z.get("session"),
            "grade": z.get("grade"), "hist_hold": z.get("hold"), "hist_n": z.get("n"),
            "ote": bool(s["ote"].get("ok")), "macro": s.get("macro") is not None, "risk": s["risk"],
            "blockers": list(blockers), "sent": sent, "skip": skip,
            "entry": s["entry"], "sl": s["sl"], "tp": s["tp1"], "atr": round(float(atr15), 2) if atr15 else None,
            "status": "pending", "bounce": None}
        _write(d)
    except Exception:
        pass


def _trade(rec: dict, h, l, times) -> str:
    """حالة الصفقة الافتراضية على الشموع بعد وقت الـ CISD."""
    sell = rec["side"] == "sell"
    e, sl, tp = rec["entry"], rec["sl"], rec["tp"]
    status = "pending"
    for n in range(len(h)):
        if status == "pending":
            if (sell and h[n] >= sl) or (not sell and l[n] <= sl):
                return "loss"            # للوصول للوقف لازم يمر بالدخول: صفقة تفعّلت وخسرت
            if (sell and l[n] <= tp) or (not sell and h[n] >= tp):
                return "missed"
            if (sell and h[n] >= e) or (not sell and l[n] <= e):
                status = "open"
                entered = n
            elif n + 1 >= HORIZON:
                return "expired"
        if status == "open":
            if (sell and h[n] >= sl) or (not sell and l[n] <= sl):
                return "loss"
            if ((sell and l[n] <= tp) or (not sell and h[n] >= tp)) and n != entered:
                return "win"
    return status


def _bounce(rec: dict, df: pd.DataFrame) -> str | None:
    """شنو صار بعد إغلاق شمعة التفاعل: big / hold / break / none (None = بعده ما انحسم)."""
    from core.zone_strength import passage
    t0 = pd.Timestamp(rec["time"], tz=BAGHDAD).floor("15min")
    if t0 not in df.index:
        return None
    A = rec.get("atr")
    if not A:       # ما انحفظ وقت التسجيل (مثلا بعد إعادة تشغيل): نحسبه من الشموع لحد شمعة التفاعل
        prev = df[df.index <= t0].tail(15)
        if len(prev) < 6:
            return None
        pc = prev.close.shift(1)
        tr = pd.concat([prev.high - prev.low, (prev.high - pc).abs(), (prev.low - pc).abs()], axis=1).max(axis=1)
        A = rec["atr"] = round(float(tr.tail(14).mean()), 2)
    ref = float(df.close.loc[t0])
    seg = df[df.index > t0].iloc[:BOUNCE_BARS]
    full = len(seg) >= BOUNCE_BARS
    sgn = -1 if rec["side"] == "sell" else 1
    h, l = seg.high.values, seg.low.values
    h15, b3 = passage(h, l, ref, A, sgn, 1.5, 1.5), passage(h, l, ref, A, sgn, 3.0, 1.5)
    if h15 == "break":
        return "break"
    if b3 == "hold":
        return "big"
    if b3 == "break" or full:
        return "hold" if h15 == "hold" else "none"
    return None


def update(df: pd.DataFrame | None) -> str:
    """تُستدعى كل 15 دقيقة على شموع M15. بدون أي إرسال."""
    if df is None or len(df) < 5:
        return "no data"
    d = _read()
    changed = 0
    for rec in d.values():
        if rec.get("status") in ("pending", "open"):
            t = pd.Timestamp(rec["cisd_time"], tz=BAGHDAD)
            seg = df[df.index > t]
            if len(seg) and df.index[0] <= t:
                st = _trade(rec, seg.high.values, seg.low.values, seg.index)
                if st != rec["status"]:
                    rec["status"] = st
                    changed += 1
        if rec.get("bounce") is None:
            b = _bounce(rec, df)
            if b:
                rec["bounce"] = b
                changed += 1
    if changed:
        _write(d)
    return f"{len(d)} setups, {changed} updated"


def _row(name: str, rs: list[dict]) -> str:
    done = [r for r in rs if r.get("bounce")]
    held = sum(r["bounce"] in ("hold", "big") for r in done)
    big = sum(r["bounce"] == "big" for r in done)
    brk = sum(r["bounce"] == "break" for r in done)
    win = sum(r["status"] == "win" for r in rs)
    loss = sum(r["status"] == "loss" for r in rs)
    b = f"ارتد أولاً {held} من {len(done)} (منها ارتداد كبير {big})، كسر أولاً {brk}" if done else "الارتداد لم يُحسم بعد"
    return f"- {name}: {len(rs)} فرصة · {b} · صفقات: ربح {win}، خسارة {loss}"


def summary_text(days: int = 30) -> str:
    d = _read()
    since = (pd.Timestamp.now(tz=BAGHDAD) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    rs = [r for r in d.values() if r["time"][:10] >= since]
    head = f"سجل الفرص (آخر {days} يوماً)"
    if not rs:
        return "\n".join([head, "الخلاصة: لم تُسجَّل فرص بعد. البوت يحفظ كل فرصة CISD يراها مع صفاتها ونتيجتها."])
    L = [head,
         f"الخلاصة: {len(rs)} فرصة · " + " · ".join(
             f"{SENT_AR[k]} {sum(r['sent'] == k for r in rs)}" for k in ("ready", "watch", "none")) + ".",
         "", "حسب قوة المنطقة:"]
    for g in ("قوية", "عادية", "ضعيفة"):
        x = [r for r in rs if r.get("grade") == g]
        if x:
            L.append(_row(g, x))
    L += ["", "حسب الشروط:"]
    for name, fn in (("OTE متحقق", lambda r: r["ote"]), ("OTE غير متحقق", lambda r: not r["ote"]),
                     ("ضمن الماكرو", lambda r: r["macro"]), ("خارج الماكرو", lambda r: not r["macro"])):
        x = [r for r in rs if fn(r)]
        if x:
            L.append(_row(name, x))
    L += ["", "كيف أقرأ هذا؟",
          "• كل فرصة تُتابَع: هل ارتد السعر من المنطقة قبل أن يكسرها، وهل الصفقة الافتراضية ربحت أم خسرت.",
          "• ارتد أولاً = تحرك 1.5 ضعف متوسط الشمعة باتجاه الارتداد قبل مثلها باتجاه الكسر. كبير = وصل 3 أضعاف.",
          "• الهدف معرفة أي شرط يفيد فعلاً. العدد القليل لا يكفي للحكم؛ انتظر 30 فرصة على الأقل."]
    return "\n".join(L)
