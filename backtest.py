"""
باك تست — يملأ جدول الباك تست الموجود في ملفك (PDF) تلقائيًا من البيانات التاريخية.

  python backtest.py --demo                       على البيانات المحفوظة
  python backtest.py --entry M15 --bars 5000      من Twelve Data (يحتاج config.yaml)

لكل كسر وهمي تاريخي: يسجل الخطوات السبع، ثم يتابع ماذا حدث بعدها (هدف أول أو وقف).
الكسر الوهمي والتأكيد والدخول تُحسب فقط من الشموع التي كانت مغلقة وقتها (بدون رؤية المستقبل).
بعد 8-10 صفوف قارن الأعمدة: أي شرط يفرق فعلًا بين الرابحة والخاسرة؟
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import yaml

from agents.team import MarketDataAgent
from core.sessions import SESSION_AR
from run import demo_cfg
from strategies.ict_liquidity import ICTLiquidity

ROOT = Path(__file__).resolve().parent
TREND_AR = {"bull": "صاعد", "bear": "هابط", "range": "عرضي"}
RESULT_AR = {"win_tp1": "ربح (هدف 1)", "loss": "خسارة (وقف)", "missed": "فاتت (لم يرجع للدخول)",
             "invalidated": "ملغاة قبل الدخول", "expired": "انتهى الانتظار", "in_trade": "ما زالت مفتوحة",
             "waiting_entry": "تنتظر الدخول", "no_confirmation": "بدون تأكيد", "waiting_confirmation": "تنتظر التأكيد"}


def run_backtest(cfg: dict, data: dict | None = None, extra_params: dict | None = None) -> pd.DataFrame:
    data = data or MarketDataAgent().run(cfg)
    base = next((s.get("params") for s in cfg.get("strategies", []) if s["key"] == "ict_liquidity"), None) or {}
    strat = ICTLiquidity({**base, **(extra_params or {})})
    ctx = {**data, "cfg": cfg, "news_events": [], "upto": len(data["entry"])}
    st = strat.prepare(ctx)
    e = data["entry"]
    sweeps = strat.find_sweeps(ctx, st, 50, len(e))
    rows = []
    for sw in sweeps:
        s = strat.evaluate_sweep(ctx, st, sw, len(e))
        ck = {c["n"]: c for c in s["checklist"]}
        pools = strat.pools_at(e, st, sw.i)
        price = float(e.close.iloc[sw.i - 1])
        above = min([p.level for p in pools if p.side == "high" and p.level > price and p.status == "intact"], default=None)
        below = max([p.level for p in pools if p.side == "low" and p.level < price and p.status == "intact"], default=None)
        base_sess = st["sessions"].iloc[max(0, sw.i - 6):sw.i].mode()
        plan = s.get("plan") or {}
        r_mult = None
        if s["status"] == "win_tp1":
            r_mult = plan["targets"][0]["rr"]
        elif s["status"] == "loss":
            r_mult = -1.0
        rows.append({
            "التاريخ": f"{sw.time:%Y-%m-%d %H:%M}",
            "الفريم": cfg["timeframes"]["entry"],
            "الاتجاه": s["side_ar"],
            "اتجاه الفريم الأكبر": TREND_AR[s["trend"]],
            "دعم/مقاومة قريب": ck[3]["detail"] if ck[3]["ok"] else "لا",
            "سيولة علوية": above, "سيولة سفلية": below,
            "جلسة تكون القاعدة": SESSION_AR[base_sess.iloc[0]] if len(base_sess) else "",
            "جلسة الكسر": SESSION_AR[st["sessions"].iloc[sw.i]],
            "شكل الكسر الوهمي": f"{sw.pool.source} {sw.pool.level} تجاوز {sw.excess}$",
            "قوة شمعة التأكيد": (f"{s['displacement']['move']}$ ({s['displacement']['candles']} شمعة)"
                                 if s["displacement"] else "لا يوجد"),
            "الخطوات المحققة": f"{s['score']}/7", "التقييم": s["grade"],
            "دخول": plan.get("entry"), "وقف": plan.get("sl"),
            "هدف1": plan["targets"][0]["price"] if plan else None,
            "النتيجة": RESULT_AR.get(s["status"], s["status"]), "R": r_mult,
        })
    return pd.DataFrame(rows)


def summary(df: pd.DataFrame) -> str:
    if df.empty:
        return "لا توجد حالات كسر وهمي في هذه الفترة."
    L = [f"عدد حالات الكسر الوهمي: {len(df)}"]
    traded = df[df["R"].notna()]
    L.append(f"حالات اكتمل فيها الدخول وانتهت (ربح/خسارة): {len(traded)}")
    for g in ["A", "B", "C", "D"]:
        t = traded[traded["التقييم"] == g]
        if len(t):
            wins = (t["R"] > 0).sum()
            L.append(f"  تقييم {g}: {len(t)} صفقة — ربح {wins} / خسارة {len(t) - wins} — مجموع {t['R'].sum():+.2f}R")
    L.append("⚠️ العينة صغيرة = النتيجة غير موثوقة إحصائيًا. تحتاج 30+ صفقة على الأقل قبل الحكم.")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--entry")
    ap.add_argument("--bars", type=int)
    a = ap.parse_args()
    cfg = demo_cfg() if a.demo else yaml.safe_load((ROOT / a.config).read_text(encoding="utf-8"))
    if a.entry:
        cfg["timeframes"]["entry"] = a.entry
    if a.bars:
        cfg["data"].setdefault("bars", {})["entry"] = a.bars
    df = run_backtest(cfg)
    out = ROOT / "reports" / "backtest.csv"
    out.parent.mkdir(exist_ok=True)
    df.to_csv(out, index=False, encoding="utf-8-sig")  # utf-8-sig حتى يفتح بالعربي في Excel
    print(summary(df))
    print(f"\nالجدول الكامل: {out}")


if __name__ == "__main__":
    main()
