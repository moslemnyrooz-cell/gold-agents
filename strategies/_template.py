"""
قالب استراتيجية جديدة — انسخ هذا الملف باسم جديد (مثلاً my_strategy.py) واتبع الخطوات:

1) غيّر key و name_ar واكتب ملف شرح .md بنفس الاسم.
2) اكتب القواعد داخل analyze() باستخدام أدوات core/ict.py (القمم والقيعان، السيولة، FVG، OB...).
3) أضفها في strategies/__init__.py داخل REGISTRY.
4) فعّلها في config.yaml:
     strategies:
       - key: ict_liquidity
       - key: my_strategy

الإيجنت المنسق سيشغّل كل الاستراتيجيات المفعّلة ويعرض نتائجها في نفس الرسالة.
"""
from core import ict
from .base import Strategy


class MyStrategy(Strategy):
    key = "my_strategy"
    name_ar = "اسم استراتيجيتي"
    description_file = "my_strategy.md"

    def analyze(self, ctx: dict) -> dict:
        e = ctx["entry"]
        price = float(e.close.iloc[-1])
        swings = ict.find_swings(e, 3, 3)
        # ... قواعدك هنا ...
        return {
            "strategy": self.key, "name_ar": self.name_ar,
            "context": {"price": price},
            "watch_zones": [],   # [{"level":..., "trade_if_swept": "buy"/"sell", "wait_for": "...", "score": ...}]
            "setups": [],        # نفس شكل setups في ict_liquidity.py
            "live_setups": [],
        }
