"""خروج مرحلي للصفقات الافتراضية.

50% تُغلق عند 1R ويُنقل الوقف إلى سعر الدخول، 30% عند 2R، والـ20% الباقية
بوقف متحرك يبعد 1R عن أفضل سعر. الوقف يُفحص أولاً داخل كل شمعة (أسوأ افتراض)،
نفس اصطلاح الفحص التاريخي. الصفقات المفتوحة قبل SINCE تكمل بقاعدة الهدف
الواحد الي انرسلت بيها، حتى ما تتغير قاعدة صفقة بنص عمرها.

فحص 22 شهراً على إشارات نظام المؤشرات: المراحل ما تزيد الربح (الفرق +0.0004R
للصفقة، t = 0.01) لكنها تقلل التذبذب وأقصى تراجع (18.6R -> 11.3R).
"""
from __future__ import annotations

SINCE = "2026-11-24 13:10"
LEGS = ((1.0, 0.5), (2.0, 0.3))      # (مضاعف R، النسبة المغلقة)
TRAIL = 1.0                           # بُعد الوقف المتحرك بالـR للجزء الباقي
REST = round(1.0 - sum(f for _, f in LEGS), 2)


def staged(op: dict) -> bool:
    return "d0" in op or str(op.get("t", "")) >= SINCE


def base(op: dict) -> tuple:
    """(الدخول، الوقف الأصلي، مسافة 1R، إشارة الاتجاه)."""
    e = float(op["entry"])
    sl = float(op.get("sl0", op["sl"]))
    return e, sl, abs(e - sl), (1 if str(op.get("side")) == "buy" else -1)


def targets(op: dict) -> list:
    e, _, d, s = base(op)
    return [round(e + s * r * d, 2) for r, _ in LEGS]


def arm(op: dict) -> dict:
    """يجهّز الصفقة للخروج المرحلي (مرة واحدة)."""
    if "d0" not in op:
        e, sl, d, _ = base(op)
        op.update({"sl0": sl, "d0": round(d, 2) or 0.01, "rem": 1.0, "racc": 0.0,
                   "legs": [], "best": e, "tp": targets(op)[-1]})
    return op


def step(op: dict, h: float, l: float, c: float, when: str, last: bool = False) -> tuple:
    """شمعة مغلقة واحدة. يرجّع (النتيجة، R قبل التكلفة) إذا انغلقت الصفقة كلها، وإلا (None, None)."""
    arm(op)
    e, d = float(op["entry"]), float(op["d0"])
    s = 1 if op["side"] == "buy" else -1
    stop = float(op["sl"])
    if (l <= stop) if s > 0 else (h >= stop):                     # الوقف أولاً دائماً
        op["racc"] += op["rem"] * s * (stop - e) / d
        op["rem"], op["how"] = 0.0, ("sl", "be", "trail")[len(op["legs"])]
        return ("win" if op["racc"] > 0 else "loss"), op["racc"]
    while len(op["legs"]) < len(LEGS):
        r, frac = LEGS[len(op["legs"])]
        px = e + s * r * d
        if not ((h >= px) if s > 0 else (l <= px)):
            break
        op["racc"] += frac * r
        op["rem"] = round(op["rem"] - frac, 4)
        op["legs"].append({"n": len(op["legs"]) + 1, "t": when, "px": round(px, 2)})
        if len(op["legs"]) == 1:
            op["sl"] = round(e, 2)                                 # تعادل بعد الهدف الأول
    if len(op["legs"]) == len(LEGS):
        op["best"] = float(max(op["best"], h) if s > 0 else min(op["best"], l))
        ns = op["best"] - s * TRAIL * d
        op["sl"] = round(max(op["sl"], ns) if s > 0 else min(op["sl"], ns), 2)
    if last:
        op["racc"] += op["rem"] * s * (float(c) - e) / d
        op["rem"], op["how"] = 0.0, "timeout"
        return "timeout", op["racc"]
    return None, None


def record(op: dict) -> dict:
    """حقول إضافية لسجل الصفقة المغلقة."""
    return {"sl": op["sl0"], "exit": "staged", "legs": op.get("legs", []),
            "how": op.get("how", "sl"), "sl_exit": op["sl"]}
