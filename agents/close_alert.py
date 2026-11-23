"""إشعار نتيجة الصفقة، ووسم اتجاه 200 يوم على كل دخول."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
VLOG = REPORTS / "verdicts.json"
LOOK = 200

NAMES = {"asia": "نطاق آسيا", "score": "المؤشرات", "breakout": "الاختراق"}
SIDE = {"buy": "شراء", "sell": "بيع"}
RES = {"win": "ربح ✅", "loss": "خسارة ❌", "timeout": "انتهى الوقت ⏱"}


def trend(data: dict | None) -> int:
    """+1 صاعد، -1 نازل، 0 غير معروف — من شموع اليوم."""
    try:
        c = (data or {})["d1"]["close"]
        n = min(LOOK, len(c) - 1)
        if n < 60:
            return 0
        diff = float(c.iloc[-1]) - float(c.iloc[-1 - n])
        return 1 if diff > 0 else (-1 if diff < 0 else 0)
    except Exception:
        return 0


def tag_line(data: dict | None, op: dict) -> str:
    t = trend(data)
    if not t:
        return ""
    s = 1 if str(op.get("side")) == "buy" else -1
    if s == t:
        return "\n✅ مع اتجاه 200 يوم"
    return "\n⚠️ ضد اتجاه 200 يوم — تاريخياً أفضليته صفر"


def _log(name: str) -> dict:
    try:
        return json.loads((REPORTS / f"{name}_log.json").read_text("utf-8"))
    except Exception:
        return {}


def _verdict_of(t) -> str | None:
    try:
        for r in json.loads(VLOG.read_text("utf-8")):
            if r.get("t") == t:
                return r.get("verdict")
    except Exception:
        pass
    return None


def keys_now() -> list:
    """كل مفاتيح الصفقات المغلقة الموجودة الآن - للتهيئة الأولى."""
    out = []
    for name in ("asia", "score", "breakout"):
        for tr in (_log(name).get("trades") or []):
            out.append("close|%s|%s" % (name, tr.get("t")))
    return out


def close_msgs(seen) -> tuple:
    """رسائل الصفقات المغلقة الي ما انرسلت بعد، مع مفاتيحها."""
    msgs, keys = [], []
    for name in ("asia", "score", "breakout"):
        for tr in (_log(name).get("trades") or []):
            k = "close|%s|%s" % (name, tr.get("t"))
            if k in seen:
                continue
            keys.append(k)
            r = str(tr.get("result", ""))
            lines = ["📊 نتيجة — %s" % NAMES.get(name, name),
                     "%s من %s  →  %s" % (SIDE.get(str(tr.get("side")), ""),
                                          tr.get("entry"), RES.get(r, r)),
                     "المحصلة: %s R" % tr.get("R"),
                     "فُتحت %s" % tr.get("t"),
                     "أُغلقت %s" % tr.get("exit_t")]
            v = _verdict_of(tr.get("t"))
            if v:
                lines.append("حكم Claude قبل الدخول: %s" % v)
            msgs.append("\n".join(lines))
    return msgs, keys
