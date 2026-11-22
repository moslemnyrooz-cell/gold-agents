"""
إيجنت المخاطرة (الخطوة 7): الوقف يُحدد قبل الدخول، وحجم اللوت محسوب من نسبة مخاطرة ثابتة.

صيغة اللوت:  اللوت = مبلغ المخاطرة ÷ (مسافة الوقف بالدولار × حجم العقد)
مثال: رصيد 1000$، مخاطرة 1% = 10$، وقف 8$، عقد 100 أونصة → 10 ÷ 800 = 0.0125 → 0.01 لوت
"""
from __future__ import annotations

import math


def lot_size(balance: float, risk_pct: float, sl_distance: float, contract_size: float = 100,
             lot_step: float = 0.01, min_lot: float = 0.01) -> dict:
    risk_amount = balance * risk_pct / 100
    if sl_distance <= 0:
        return {"lot": 0, "risk_amount": risk_amount, "note": "مسافة الوقف غير صالحة"}
    raw = risk_amount / (sl_distance * contract_size)
    lot = math.floor(raw / lot_step) * lot_step  # نقرّب للأسفل دائمًا حتى لا نتجاوز المخاطرة
    note = ""
    if lot < min_lot:
        actual = min_lot * sl_distance * contract_size
        note = (f"أصغر لوت ({min_lot}) سيخاطر بـ {actual:.2f}$ = {actual / balance * 100:.1f}% من الحساب — "
                f"أكبر من حدك. الأفضل تخطي الصفقة أو انتظار وقف أقرب.")
        lot = 0
    real_risk = lot * sl_distance * contract_size
    return {"lot": round(lot, 2), "risk_amount": round(risk_amount, 2),
            "real_risk": round(real_risk, 2), "raw_lot": round(raw, 4), "note": note}


def rr(entry: float, sl: float, tp: float) -> float:
    risk = abs(entry - sl)
    return round(abs(tp - entry) / risk, 2) if risk > 0 else 0.0


def build_trade_plan(side: str, entry: float, sweep_extreme: float, buffer: float,
                     targets: list[tuple[str, float]], risk_cfg: dict) -> dict:
    sl = sweep_extreme + buffer if side == "sell" else sweep_extreme - buffer
    dist = abs(entry - sl)
    # هدف أقرب من 1:1 لا يستحق المخاطرة (هذه سيولة صغيرة وليست هدفًا)
    min_tp_rr = risk_cfg.get("min_tp_rr", 1.0)
    valid_targets = [(n, p) for n, p in targets if (p < entry if side == "sell" else p > entry)
                     and rr(entry, sl, p) >= min_tp_rr]
    seen, uniq = set(), []
    for n, p in sorted(valid_targets, key=lambda t: abs(t[1] - entry)):
        if round(p, 1) not in seen:
            seen.add(round(p, 1)); uniq.append((n, p))
    valid_targets = uniq
    valid_targets.sort(key=lambda t: abs(t[1] - entry))
    tps = [{"name": n, "price": round(p, 2), "rr": rr(entry, sl, p)} for n, p in valid_targets[:3]]
    if not tps:  # لا يوجد هدف سيولة واضح → هدف افتراضي 2R
        p = entry - 2 * dist if side == "sell" else entry + 2 * dist
        tps = [{"name": "2R (لا توجد سيولة واضحة)", "price": round(p, 2), "rr": 2.0}]
    size = lot_size(risk_cfg["balance"], risk_cfg["risk_pct"], dist,
                    risk_cfg.get("contract_size", 100), risk_cfg.get("lot_step", 0.01),
                    risk_cfg.get("min_lot", 0.01))
    min_rr = risk_cfg.get("min_rr", 1.5)
    return {"side": side, "entry": round(entry, 2), "sl": round(sl, 2), "sl_distance": round(dist, 2),
            "targets": tps, "rr_ok": tps[0]["rr"] >= min_rr, "min_rr": min_rr, "size": size}


def entry_ok(s: dict, max_sl: float = 15.0) -> bool:
    """شروط إلزامية لأي توصية/دخول مهما كانت الدرجة (من نتائج الباك تست):
    الخطوة 4 (الكسر بجلسة لندن أو نيويورك) + الخطوة 7 (وقف وعائد ولوت) + الوقف ≤ max_sl دولار."""
    p = s.get("plan") or {}
    if not p:
        return False
    # قواعد OTE والماكرو إلزامية (إذا التحليل حسبها)
    if "ote" in s and not (s["ote"] or {}).get("ok"):
        return False
    if "macro" in s and not (s["macro"] or {}).get("ok"):
        return False
    ck = {c["n"]: c for c in s.get("checklist") or []}
    if ck:
        if not (ck.get(4, {}).get("ok") and ck.get(7, {}).get("ok")):
            return False
    elif not (p.get("rr_ok", True) and float((p.get("size") or {}).get("lot", 0)) > 0):
        return False
    dist = p.get("sl_distance")
    if dist is None and p.get("entry") is not None and p.get("sl") is not None:
        dist = abs(float(p["entry"]) - float(p["sl"]))
    return dist is None or float(dist) <= max_sl
