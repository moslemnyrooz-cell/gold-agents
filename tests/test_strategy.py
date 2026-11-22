"""
اختبارات: python -m pytest -q
تبني سيناريو "كتابي" كامل (اتجاه صاعد → قاعدة آسيا بقيعان متساوية → كسر وهمي بلندن
→ شمعة اندفاعية → رجوع للـ FVG → وصول الهدف) وتتأكد أن المحرك يكتشف كل خطوة.
"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.data import resample  # noqa: E402
from core.risk import lot_size  # noqa: E402
from core.sessions import BAGHDAD, session_of, session_windows_baghdad  # noqa: E402
from strategies.ict_liquidity import ICTLiquidity  # noqa: E402

CFG = {"timeframes": {"entry": "M15", "trend": "H1", "trend_delta": "1h"},
       "risk": {"balance": 10000, "risk_pct": 1, "contract_size": 100, "min_rr": 1.5}}


def build_scenario():
    rows = []
    t = pd.Timestamp("2026-11-09 02:00", tz=BAGHDAD)  # الاثنين بعد الافتتاح
    p = 3900.0
    # 1) اتجاه صاعد متعرج: 24 شمعة صعود، 12 هبوط (قمم وقيعان مرتفعة على H1)
    k = 0
    while t < pd.Timestamp("2026-11-11 04:00", tz=BAGHDAD):
        up = k % 36 < 24
        o = p
        c = p + (1.2 if up else -1.0)
        rows.append((t, o, max(o, c) + 0.8, min(o, c) - 0.8, c))
        p, t, k = c, t + pd.Timedelta("15min"), k + 1
    top = p
    # 2) قاعدة آسيا (04:00-08:00 بغداد) بقيعان متساوية عند base_low
    base_low = top - 10
    pattern = [(-3, 0), (-3, 0), (-2, 1), (2, 0), (3, 0), (1, 0), (-2, 0), (-3, 0), (-2, 1.3),
               (2, 0), (3, 0), (1, 0), (-1, 0), (-2, 0), (2, 0), (1, 0), (-1, 0), (1, 0), (-1, 0), (1, 0),
               (0.5, 0), (-0.5, 0), (0.5, 0), (-0.5, 0), (0.5, 0), (-0.5, 0), (0.5, 0)]
    q = top
    for mv, touch in pattern:
        o = q
        c = q + mv
        lo = min(o, c) - 0.6
        if touch:
            lo = base_low + (0.3 if touch > 1 else 0.0)  # لمستان شبه متساويتان
            c = max(c, lo + 2.5)
        rows.append((t, o, max(o, c) + 0.6, lo, c))
        q, t = c, t + pd.Timedelta("15min")
    while t.hour < 10:  # نكمل حتى افتتاح لندن (10:00 بغداد شتاءً)
        rows.append((t, q, q + 0.8, q - 0.8, q + 0.1))
        q, t = q + 0.1, t + pd.Timedelta("15min")
    # 3) كسر وهمي: فتيل تحت القيعان المتساوية بـ 1.5$ ثم إغلاق فوقها
    o = q
    rows.append((t, o, o + 0.5, base_low - 1.5, base_low + 2.0)); t += pd.Timedelta("15min")
    sweep_bar_high = o + 0.5
    # 4) شمعة اندفاعية صاعدة قوية تكسر هيكل القاعدة وتترك FVG
    o = base_low + 2.0
    rows.append((t, o, o + 17, o - 0.3, o + 16.5)); t += pd.Timedelta("15min")
    o2 = o + 16.5
    rows.append((t, o2, o2 + 4, o2 - 1.0, o2 + 3)); t += pd.Timedelta("15min")
    fvg_bottom, fvg_top = sweep_bar_high, o2 - 1.0
    # 5) رجوع لمنتصف الـ FVG
    q = o2 + 3
    ce = (fvg_bottom + fvg_top) / 2
    for _ in range(4):
        c = q - (q - ce) / 2 - 0.5
        rows.append((t, q, q + 0.5, c - 0.5, c)); q, t = c, t + pd.Timedelta("15min")
    rows.append((t, q, q + 0.5, ce - 0.5, ce + 1)); q, t = ce + 1, t + pd.Timedelta("15min")
    # 6) انطلاق للأعلى نحو السيولة
    for _ in range(14):
        rows.append((t, q, q + 4, q - 0.5, q + 3.5)); q, t = q + 3.5, t + pd.Timedelta("15min")
    df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close"]).set_index("t")
    return df, base_low, (fvg_bottom, fvg_top)


def run(df, upto=None):
    return ICTLiquidity().analyze({"entry": df, "trend": resample(df, "H1"), "d1": resample(df, "D1"),
                                   "cfg": CFG, "news_events": [], "spread": 0.3, "upto": upto})


def test_full_setup_detected_and_wins():
    df, base_low, fvg = build_scenario()
    r = run(df)
    buys = [s for s in r["setups"] if s["side"] == "buy" and s["displacement"]]
    assert buys, "يجب اكتشاف فرصة شراء مؤكدة"
    s = buys[0]
    assert abs(s["sweep"]["level"] - base_low) < 0.5
    assert s["sweep"]["source"] in ("EQL", "asia")
    assert s["fvg"] is not None
    assert s["plan"]["sl"] < s["sweep"]["extreme"]
    assert s["status"] == "win_tp1", s["status"]
    names = {c["n"]: c["ok"] for c in s["checklist"]}
    assert names[1] and names[4] and names[5] and names[6]


def test_waiting_confirmation_state():
    df, base_low, _ = build_scenario()
    sweep_i = int((df.low == base_low - 1.5).values.argmax())
    r = run(df, upto=sweep_i + 1)  # نحلل لحظة الكسر الوهمي فقط
    live = [s for s in r["live_setups"] if s["side"] == "buy"]
    assert live and live[0]["status"] == "waiting_confirmation"


def test_no_lookahead():
    """نتيجة التحليل عند شمعة معيّنة لا تتغير إذا أضفنا شموعًا بعدها."""
    df, _, _ = build_scenario()
    n = len(df) - 10
    a = run(df.iloc[:n])
    b = run(df, upto=n)
    assert [z["level"] for z in a["watch_zones"]] == [z["level"] for z in b["watch_zones"]]


def test_sessions_dst():
    winter = pd.Timestamp("2026-11-10 12:00", tz=BAGHDAD)
    summer = pd.Timestamp("2026-07-10 12:00", tz=BAGHDAD)
    assert session_windows_baghdad(winter)["london_kz"] == ("10:00", "13:00")
    assert session_windows_baghdad(winter)["ny_kz"] == ("15:00", "18:00")
    assert session_windows_baghdad(winter)["asia"] == ("04:00", "08:00")
    assert session_windows_baghdad(summer)["london_kz"] == ("09:00", "12:00")
    assert session_of(pd.Timestamp("2026-11-10 02:45", tz=BAGHDAD)) == "other"  # مثال الصفقة الخاسرة 2:30-3:00 فجرًا


def test_lot_size():
    r = lot_size(1000, 1, 8, 100)
    assert r["lot"] == 0.01 and r["real_risk"] == 8.0
    r = lot_size(1000, 1, 14, 100)  # أصغر لوت يخاطر بأكثر من الحد
    assert r["lot"] == 0 and r["note"]
