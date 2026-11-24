"""من عنده صفقة مفتوحة الآن — للقراءة فقط، بلا منع.

الأنظمة الثلاثة اتجاهية على نفس الأداة، فإذا فتحت معاً يصير التعرّض ثلاثة
أضعاف بنفس الاتجاه بينما المخاطرة المعلنة 1%. هذا الملف لا يمنع أي نظام —
الأنظمة تبقى حرة حتى تبقى المقارنة بينها نظيفة — لكنه يعطي رسالة الدخول
سطراً يقول إن أكو صفقة مفتوحة بنظام آخر وشكد صار التعرّض الكلي.

يقرأ سجلات الأنظمة مباشرة: بلا ملف حالة جديد وبلا مزامنة.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
NAMES = ("asia", "score", "breakout", "aws", "nyr")
NAMES_AR = {"asia": "نطاق آسيا", "score": "المؤشرات", "breakout": "الاختراق", "aws": "نظام أوس", "nyr": "نظام نطاق نيويورك"}


def _opens(d) -> list:
    op = (d or {}).get("open")
    if isinstance(op, dict):
        return [op]
    if isinstance(op, list):
        return [x for x in op if isinstance(x, dict)]
    return []


def others(exclude: str = "") -> list:
    """[(اسم النظام, عدد صفقاته المفتوحة)] لكل نظام غير المستثنى."""
    out = []
    for n in NAMES:
        if n == exclude:
            continue
        try:
            d = json.loads((REPORTS / (n + "_log.json")).read_text("utf-8"))
        except Exception:
            continue
        k = len(_opens(d))
        if k:
            out.append((n, k))
    return out


def holder(exclude: str = "") -> str:
    o = others(exclude)
    return o[0][0] if o else ""


def busy(exclude: str = "") -> bool:
    return bool(others(exclude))


def exposure_line(cfg: dict, exclude: str = "") -> str:
    """سطر تحذير التعرّض الكلي، أو نص فارغ إذا ما أكو صفقة ثانية مفتوحة."""
    o = others(exclude)
    if not o:
        return ""
    try:
        pct = float(((cfg or {}).get("risk") or {}).get("risk_pct", 1))
    except Exception:
        pct = 1.0
    total = (1 + sum(k for _, k in o)) * pct
    who = "، ".join(NAMES_AR.get(n, n) for n, _ in o)
    return "\n⚠️ توجد صفقة مفتوحة بنظام آخر (%s) — التعرّض الكلي %g%%" % (who, total)
