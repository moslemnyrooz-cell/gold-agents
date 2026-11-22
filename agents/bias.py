"""
الاتجاه العام لليوم وللأسبوع (Bias) — حسابات ثابتة بدون ذكاء اصطناعي.

لكل فريم (يومي من شموع D1، وأسبوعي من تجميع D1 لأسابيع) نشوف 3 أشياء:
  1. الهيكل: آخر كسر (BOS/CHoCH) بإغلاق الشمعة — صاعد لو هابط.
  2. آخر شمعة مكتملة: سكّرت فوق قمة اللي قبلها (+1)، تحت قاعها (-1)، لو جوّا نطاقها (0).
  3. وين السعر هسه من نطاق الشمعة اللي قبل (فوق المنتصف = غالي/Premium، تحت = رخيص/Discount) — للمعلومة.

المجموع (1 + 2): موجب = صاعد 📈، سالب = هابط 📉، صفر = متذبذب ↔️.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core import ict
from core.sessions import BAGHDAD

ROOT = Path(__file__).resolve().parent.parent
BIAS_JSON = ROOT / "reports" / "bias.json"
AR = {"bull": "صاعد", "bear": "هابط", "range": "غير محسوم"}


def _tf_bias(df: pd.DataFrame, price: float, name: str) -> dict:
    if df is None or len(df) < 8:
        return {"bias": "range", "why": ["البيانات غير كافية"], "name": name}
    sw = ict.find_swings(df, 2, 2)
    st = ict.market_structure(df, sw)
    why, score = [], 0
    if st["trend"] in ("bull", "bear"):
        score += 1 if st["trend"] == "bull" else -1
        ev = st["last_event"]
        why.append(f"الهيكل {'صاعد' if st['trend'] == 'bull' else 'هابط'} (آخر كسر {ev.kind} عند {ev.level:.0f})")
    else:
        why.append("الهيكل غير واضح")
    last, prev = df.iloc[-1], df.iloc[-2]
    if last.close > prev.high:
        score += 1
        why.append(f"آخر شمعة أغلقت فوق قمة سابقتها ({prev.high:.0f})")
    elif last.close < prev.low:
        score -= 1
        why.append(f"آخر شمعة أغلقت تحت قاع سابقتها ({prev.low:.0f})")
    else:
        why.append(f"آخر شمعة أغلقت داخل نطاق سابقتها ({prev.low:.0f}–{prev.high:.0f})")
    rng_h, rng_l = float(last.high), float(last.low)
    mid = (rng_h + rng_l) / 2
    pos = "premium" if price > mid else "discount"
    bias = "bull" if score > 0 else "bear" if score < 0 else "range"
    return {"bias": bias, "score": score, "why": why, "name": name,
            "prev_high": round(rng_h, 2), "prev_low": round(rng_l, 2), "mid": round(mid, 2), "pos": pos}


def compute(data: dict, price: float, now: pd.Timestamp | None = None) -> dict:
    """اتجاه الأسبوع واليوم حسب قواعدك الجديدة (core.weekly_bias و core.daily_bias).
    bull/bear = الشروط كلها متحققة (مؤكد) · range = غير محسوم (القواعد القديمة على هيكل الشموع اليومية انحذفت)."""
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    from core import daily_bias as db, weekly_bias as wb
    d = {**data, "price": price}

    def one(fn, name, side_of):
        try:
            r = fn(d, now)
        except Exception:
            r = {"status": "none"}
        side = side_of(r)
        st = r.get("status", "none")
        bias = ("bull" if side == "buy" else "bear") if st == "confirmed" and side else "range"
        why = {"confirmed": "كل الشروط متحققة", "initial": f"{'صاعد' if side == 'buy' else 'هابط'} مبدئياً، الشروط لم تكتمل",
               "broken": "أُلغي لأن المستوى المحمي انكسر"}.get(st, "الشروط لم تبدأ بعد")
        return {"bias": bias, "status": st, "why": [why], "name": name}
    day = one(db.compute, "اليوم", lambda r: (r.get("sweep") or {}).get("side"))
    week = one(wb.compute, "الأسبوع", lambda r: r.get("side"))
    b_d, b_w = day["bias"], week["bias"]
    if b_d == b_w and b_d != "range":
        summary, strength = f"الأسبوع واليوم {AR[b_d]}ان ومؤكدان", "قوي"
    elif b_d != "range" and b_w != "range":
        summary, strength = f"تعارض: اليوم {AR[b_d]} والأسبوع {AR[b_w]}", "ضعيف"
    elif b_d != "range":
        summary, strength = f"اليوم {AR[b_d]} مؤكد، والأسبوع غير محسوم", "متوسط"
    elif b_w != "range":
        summary, strength = f"الأسبوع {AR[b_w]} مؤكد، واليوم غير محسوم", "متوسط"
    else:
        summary, strength = "الأسبوع واليوم غير محسومين (شروط القواعد لم تكتمل)", "ضعيف"
    out = {"day": day, "week": week, "summary": summary, "strength": strength,
           "updated": f"{now:%Y-%m-%d %H:%M}"}
    try:
        BIAS_JSON.parent.mkdir(exist_ok=True)
        BIAS_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    except Exception:
        pass
    return out


def load() -> dict | None:
    try:
        return json.loads(BIAS_JSON.read_text(encoding="utf-8"))
    except Exception:
        return None


def lines(b: dict | None) -> list[str]:
    """سطرين للرسائل."""
    if not b:
        return []
    return [f"الاتجاه: الأسبوع {AR[b['week']['bias']]}، اليوم {AR[b['day']['bias']]} — {b['summary']}"]


def alignment(trade: str, b: dict | None) -> str:
    """هل الصفقة مع الاتجاه العام؟ trade = buy / sell.
    سطر للمعلومة فقط وبدون نصيحة: اختبار 22 شهر على فرص CISD (11 نوفمبر 2026) ما أظهر فرق مؤكد
    بين الصفقات اللي مع الاتجاه العام واللي عكسه (ربح 29% مقابل 34%)."""
    if not b:
        return ""
    want = "bull" if trade == "buy" else "bear"
    d, w = b["day"]["bias"], b["week"]["bias"]
    if d == want and w == want:
        return "الاتجاه العام (للمعلومة): الصفقة مع اتجاه اليوم والأسبوع."
    if d == want:
        return "الاتجاه العام (للمعلومة): الصفقة مع اتجاه اليوم (الأسبوع " + AR[w] + ")."
    if d == "range":
        return "الاتجاه العام (للمعلومة): اتجاه اليوم غير محسوم (الأسبوع " + AR[w] + ")."
    return "الاتجاه العام (للمعلومة): الصفقة عكس اتجاه اليوم (الأسبوع " + AR[w] + ")."


def text_for_ai(b: dict | None) -> str:
    if not b:
        return ""
    return (f"الأسبوع: {b['week']['bias']} — " + "؛ ".join(b["week"]["why"]) + "\n"
            f"اليوم: {b['day']['bias']} — " + "؛ ".join(b["day"]["why"]) + "\n" + b["summary"])
