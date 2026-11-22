"""
قوة المنطقة: هل المنطقة اللي وصلها السعر من النوع اللي يصمد أو اللي ينكسر؟

الدرجة مو رأي: هي نسبة حقيقية من تاريخ سنتين (agents/zone_study.py يبني الجدول reports/zone_strength.json).
لكل منطقة نشوف وقت التفاعل:
  1) شكل التفاعل: سحب سيولة (ذيل تجاوز المستوى ثم إغلاق راجع) / لمسة دون تجاوز / إغلاق خلف المستوى.
  2) رقم اللمسة:  أول لمسة أو مكررة.
  3) الجلسة:      CBDR / آسيا / لندن / نيويورك / باقي الأوقات.
ثم نقرأ من الجدول: بحالات مشابهة، كم مرة السعر ارتد 1.5 ATR قبل ما يكسر 1.5 ATR («صمد»).
  50% = مثل رمي العملة. الدرجة «قوية» أو «ضعيفة» فقط إذا الفرق عن 50% مؤكد إحصائياً، وإلا «عادية».
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "reports" / "zone_strength.json"
MIN_N = 200                      # أقل عدد حالات حتى نثق بالخانة، وإلا نرجع لخانة أعم
Z = 3.0                          # ثقة 99.7%: نفحص عشرات الخانات، فلازم الشرط مشدد حتى الصدفة ما تطلع «قوية»

SESSION_AR = {"cbdr": "وقت CBDR", "asia": "جلسة آسيا", "london": "جلسة لندن", "ny": "جلسة نيويورك",
              "other": "خارج الجلسات الرئيسية"}
_cache: dict = {"mtime": None, "tab": None}


def table() -> dict | None:
    """الجدول المبني من التاريخ؛ None إذا بعده ما مبني (وقتها ما نعرض درجة، أحسن من أرقام تخمين)."""
    try:
        m = TABLE.stat().st_mtime
        if _cache["mtime"] != m:
            _cache.update(mtime=m, tab=json.loads(TABLE.read_text(encoding="utf-8")))
        t = _cache["tab"]
        return t if t and t.get("base") and t.get("cells") else None
    except Exception:
        return None


def session_of(hour: int) -> str:
    return ("cbdr" if 2 <= hour < 8 else "asia" if 9 <= hour < 12 else "london" if 14 <= hour < 17
            else "ny" if 17 <= hour < 20 else "other")


def passage(h, l, ref: float, A: float, sgn: int, fav: float = 1.5, adv: float = 1.5) -> str | None:
    """شنو يصير أول بعد السعر ref: حركة fav×ATR باتجاه الارتداد (hold) لو adv×ATR باتجاه الكسر (break)؟
    None = ما صار ولا واحد خلال المدة، أو الاثنين بنفس الشمعة."""
    for i in range(len(h)):
        up, dn = (h[i] - ref) / A, (ref - l[i]) / A
        f, a = (up, dn) if sgn > 0 else (dn, up)
        if f >= fav and a >= adv:
            return None
        if f >= fav:
            return "hold"
        if a >= adv:
            return "break"
    return None


def wilson(p: float | None, n: int, z: float = 1.96) -> tuple[float, float]:
    """مجال الثقة 95% للنسبة: إذا المجال كله فوق 50% فالفرق مؤكد."""
    if not n or p is None:
        return 0.0, 1.0
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    w = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return c - w, c + w


def lookup(tab: dict, f: dict) -> dict:
    """أدق خانة فيها حالات كافية، ثم الأعم."""
    g, r, t, s = f["grp"], f["react"], min(int(f["touch"]), 3), f["session"]
    cells = tab.get("cells", {})
    for key in (f"{g}|{r}|{t}|{s}", f"{g}|{r}|{t}", f"{g}|{r}", g):
        c = cells.get(key)
        if c and c["n"] >= MIN_N and c.get("hold") is not None:
            return {**c, "key": key}
    return {**tab["base"], "key": "base"}


def grade_of(tab: dict, f: dict) -> tuple[str, dict]:
    """قوية / عادية / ضعيفة: بالمقارنة مع 50% (رمي العملة)، وبشرط الفرق مؤكد إحصائياً."""
    c = lookup(tab, f)
    lo, hi = wilson(c["hold"], c["n"], Z)
    if c["hold"] >= 0.55 and lo > 0.50:
        g = "قوية"
    elif c["hold"] <= 0.45 and hi < 0.50:
        g = "ضعيفة"
    else:
        g = "عادية"
    return g, c


def touch_count(m15: pd.DataFrame | None, price: float, side: str, born, at) -> int:
    """رقم اللمسة الحالية للمستوى منذ ولادته (نفس تعريف الدراسة، على شموع 15 دقيقة المغلقة)."""
    try:
        at = pd.Timestamp(at)
        cur = at.floor("15min")
        born = pd.Timestamp(born) if born is not None else cur - pd.Timedelta(hours=24)
        if born.tzinfo is None:
            born = born.tz_localize(at.tzinfo)
        seg = m15[(m15.index >= born) & (m15.index < cur)]
        if len(seg) < 2:
            return 1
        pc = seg.close.shift(1)
        tr = pd.concat([seg.high - seg.low, (seg.high - pc).abs(), (seg.low - pc).abs()], axis=1).max(axis=1)
        tol = 0.1 * float(tr.tail(14).mean())
        h, l, c = seg.high.values, seg.low.values, seg.close.values
        n = 0
        for i in range(1, len(seg)):
            if side == "high":
                n += h[i] >= price - tol and h[i - 1] < price - tol and c[i - 1] < price
            else:
                n += l[i] <= price + tol and l[i - 1] > price + tol and c[i - 1] > price
        # الشمعة السابقة أصلاً عند المستوى؟ إذن اللمسة الحالية تكملة لنفس اللمسة
        at_level = (h[-1] >= price - tol) if side == "high" else (l[-1] <= price + tol)
        return int(max(1, min(3, n if at_level else n + 1)))
    except Exception:
        return 1


REACT_AR = {"sweep": "سحب سيولة (ذيل تجاوز المستوى ثم إغلاق راجع)", "tap": "لمسة دون تجاوز المستوى",
            "close": "إغلاق خلف المستوى"}
TOUCH_AR = {1: "أول لمسة", 2: "ثاني لمسة", 3: "ثالث لمسة أو أكثر"}


def _mark(c: dict | None) -> str:
    """كل صفة لوحدها: هل تاريخياً ترفع الصمود، تنزله، أو بدون فرق مؤكد؟"""
    if not c or c.get("hold") is None or c["n"] < MIN_N:
        return ""
    lo, hi = wilson(c["hold"], c["n"], Z)
    return (f" ✔ ترفع احتمال الارتداد ({c['hold']:.0%})" if lo > 0.5 and c["hold"] >= 0.53 else
            f" ✖ تنزّل احتمال الارتداد ({c['hold']:.0%})" if hi < 0.5 and c["hold"] <= 0.47 else
            f" • بدون فرق مؤكد ({c['hold']:.0%})")


def describe(f: dict) -> dict | None:
    """f = {grp: liq|h4wick, react: sweep|tap|close, touch: 1..3, session: ...} → الدرجة والصفات والأرقام."""
    tab = table()
    if tab is None:
        return None
    g, c = grade_of(tab, f)
    cells = tab.get("cells", {})
    t = min(int(f["touch"]), 3)
    why = [f"- {REACT_AR.get(f['react'], f['react'])}:" + _mark(cells.get(f"{f['grp']}|{f['react']}")),
           f"- {TOUCH_AR[t]}:" + _mark(cells.get(f"{f['grp']}|t:{t}")),
           f"- {SESSION_AR.get(f['session'], f['session'])}:" + _mark(cells.get(f"{f['grp']}|s:{f['session']}"))]
    return {"grade": g, "hold": c["hold"], "big": c.get("big"), "n": c["n"], "why": [w.rstrip(":") for w in why],
            "grp": f["grp"], "react": f["react"], "touch": t, "session": f["session"]}


def lines(z: dict | None) -> list[str]:
    """سطور الرسالة (فصحى مبسطة)."""
    if not z:
        return []
    if z["grade"] == "عادية":      # لا فرق مؤكد عن 50%: سطر واحد يكفي
        return [f"🟡 قوة المنطقة: عادية. في {z['n']} حالة مشابهة خلال سنتين ارتد السعر أولاً في {z['hold']:.0%} منها "
                f"وكسر في {1 - z['hold']:.0%}، أي قريب من رمي العملة؛ فلا تعتمد على المنطقة وحدها."]
    icon = {"قوية": "🟢", "عادية": "🟡", "ضعيفة": "🔴"}[z["grade"]]
    tail = {"قوية": "أعلى من رمي العملة بفرق مؤكد", "ضعيفة": "أقل من رمي العملة بفرق مؤكد",
            "عادية": "قريب من رمي العملة، فلا أفضلية واضحة للمنطقة وحدها"}[z["grade"]]
    return [f"{icon} قوة المنطقة: {z['grade']}"] + z["why"] + [
        f"من تاريخ سنتين: في {z['n']} حالة مشابهة ارتد السعر أولاً في {z['hold']:.0%} منها وكسر في {1 - z['hold']:.0%} ({tail}).",
        "(ارتد أولاً = تحرك 1.5 ضعف متوسط الشمعة باتجاه الارتداد قبل أن يتحرك مثلها باتجاه الكسر · نسب تاريخية وليست ضماناً)"]
