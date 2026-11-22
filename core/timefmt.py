"""وقت بنظام 12 ساعة للرسائل: 5:00 مساءً بدل 17:00."""
from __future__ import annotations


def hm(t) -> str:
    h, m = int(t.hour), int(t.minute)
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {'صباحاً' if h < 12 else 'مساءً'}"
