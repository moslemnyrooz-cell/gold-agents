"""
كل استراتيجية = ملف بايثون (القواعد الحسابية) + ملف .md (شرح الاستراتيجية بالكلام للذكاء الاصطناعي).
لإضافة استراتيجية جديدة: انسخ _template.py وغيّر analyze() ثم أضفها في config.yaml تحت strategies.
"""
from __future__ import annotations

from pathlib import Path


class Strategy:
    key = "base"
    name_ar = "استراتيجية"
    description_file = None  # اسم ملف md بنفس المجلد

    def __init__(self, params: dict | None = None):
        self.params = params or {}

    def description(self) -> str:
        if not self.description_file:
            return ""
        p = Path(__file__).parent / self.description_file
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def analyze(self, ctx: dict) -> dict:
        """
        ctx = {"entry": df, "trend": df, "d1": df, "cfg": dict, "now": Timestamp,
               "news_events": list, "spread": float|None, "upto": int|None}
        يرجع: {"context": {...}, "watch_zones": [...], "setups": [...]}
        """
        raise NotImplementedError
