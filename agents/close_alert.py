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


def trend(data: dict | None) -> tuple:
    """(الاتجاه، عدد الأيام المستعمل فعلاً) مقارنة بمتوسط متحرك، لا بفرق نقطتين."""
    try:
        c = (data or {})["d1"]["close"]
        n = min(LOOK, len(c))
        if n < 60:
            return 0, 0
        sma, px = float(c.iloc[-n:].mean()), float(c.iloc[-1])
        return (1 if px > sma else (-1 if px < sma else 0)), n
    except Exception:
        return 0, 0


def tag_line(data: dict | None, op: dict) -> str:
    t, n = trend(data)
    sd = str(op.get("side", "")).strip().lower()
    if not t or sd not in ("buy", "sell"):
        return ""
    s = 1 if sd == "buy" else -1
    if s == t:
        return "\n✅ مع اتجاه %d يوم" % n
    return "\n⚠️ ضد اتجاه %d يوم — تاريخياً أفضليته صفر" % n


def _log(name: str) -> dict:
    try:
        return json.loads((REPORTS / f"{name}_log.json").read_text("utf-8"))
    except Exception:
        return {}


def _verdict_of(t, name: str = "") -> str | None:
    """حكم نفس النظام ونفس الوقت فقط — الأنظمة الثلاثة تتشارك نفس t."""
    try:
        hit = [r for r in json.loads(VLOG.read_text("utf-8"))
               if str(r.get("t")) == str(t) and (not name or r.get("system") == name)]
        return hit[-1].get("verdict") if hit else None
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
                     "%s من %s  →  %s" % (SIDE.get(str(tr.get("side", "")).strip().lower(), "?"),
                                          tr.get("entry"), RES.get(r, r)),
                     "المحصلة: %s R" % tr.get("R"),
                     "فُتحت %s" % tr.get("t"),
                     "أُغلقت %s" % tr.get("exit_t")]
            v = _verdict_of(tr.get("t"), name)
            if v:
                lines.append("حكم Claude قبل الدخول: %s" % v)
            msgs.append("\n".join(lines))
    return msgs, keys
