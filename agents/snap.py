"""صورة الشارت اللي ترافق كل تنبيه (المستويات + المستوى المعني مظلل بالأصفر)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
SNAPS = ROOT / "reports" / "snaps"
LEVELS = ROOT / "reports" / "live_levels.json"


def _levels() -> list:
    try:
        items = json.loads(LEVELS.read_text(encoding="utf-8")).get("items", [])
    except Exception:
        return []
    out = []
    for i in items:
        lab = i.get("label", "")
        out.append((float(i["price"]), lab, "up" if i.get("up") else "down"))
    return out


def snap(df: pd.DataFrame | None, price: float, highlight=None, note: str = "") -> str | None:
    """يرجع مسار الصورة أو None إذا فشل الرسم (الرسالة تنرسل بدون صورة)."""
    if df is None or len(df) < 10:
        return None
    try:
        from core.chart import alert_chart
        SNAPS.mkdir(parents=True, exist_ok=True)
        for old in sorted(SNAPS.glob("*.png"))[:-30]:   # نخلي آخر 30 صورة بس
            old.unlink(missing_ok=True)
        path = SNAPS / f"{int(time.time() * 1000)}.png"
        return alert_chart(df, str(path), float(price), _levels(), highlight, note=note)
    except Exception:
        return None
