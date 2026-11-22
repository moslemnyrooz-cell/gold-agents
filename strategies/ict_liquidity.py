"""
استراتيجية: تشيك ليست ICT — سيولة ودعم ومقاومة (من ملفك PDF).

الفكرة بجملة: السعر يبني قاعدة فيها قمم/قيعان متساوية (سيولة) → يكسر طرفًا منها كسرًا وهميًا
→ تأتي شمعة اندفاعية قوية بالعكس تكسر هيكل القاعدة → ندخل عند رجوع السعر لـ FVG/Order Block
والوقف خلف الكسر الوهمي.

المخرجات:
- watch_zones : مناطق "انتبه هنا" — سيولة لم تُسحب بعد، وماذا ننتظر عندها.
- setups      : فرص اكتمل فيها الكسر الوهمي (+ التأكيد أو ننتظره)، مع تقييم الخطوات السبع والدخول والوقف واللوت.
"""
from __future__ import annotations

from core.timefmt import hm as _hm

import pandas as pd

from core import ict
from core.news import news_blackout
from core.risk import build_trade_plan
from core.sessions import SESSION_AR, asia_ranges, label_sessions, session_windows_baghdad
from .base import Strategy

DEFAULTS = {
    "swing_len": 3,            # قوة القمة/القاع على فريم الدخول (شموع يمين ويسار)
    "minor_swing_len": 2,      # قمم/قيعان داخلية لكسر هيكل القاعدة
    "trend_swing_len": 3,
    "eq_tol_atr": 0.25,        # تسامح القمم المتساوية = 0.25 × ATR
    "eq_tol_min": 1.0,         # بالدولار
    "pool_window": 300,        # كم شمعة للخلف نبحث فيها عن السيولة
    "sweep_max_excess_atr": 0.8,  # الكسر الوهمي = تجاوز بسيط (≤ 0.8 ATR)
    "sweep_lookback": 40,      # كم شمعة للخلف نبحث عن كسر وهمي حديث (للتحليل اللحظي)
    "disp_within": 8,          # التأكيد يجب أن يأتي خلال 8 شموع من الكسر الوهمي
    "disp_body_atr": 1.0,      # جسم شمعة التأكيد ≥ 1 × ATR
    "disp_min_body_ratio": 0.55,
    "fvg_min_atr": 0.15,
    "sr_tol_atr_d1": 0.12,     # دمج مستويات الدعم/المقاومة اليومية
    "sr_near_atr_d1": 0.15,    # "قريب من دعم/مقاومة تاريخي"
    "sl_buffer": 1.0,          # هامش إضافي خلف الوقف بالدولار (+ السبريد)
    "entry_wait_bars": 16,     # إذا لم يرجع السعر لمنطقة الدخول خلال هذه الشموع → الفرصة انتهت
    "entry_mode": "ce",        # ce = منتصف الـ FVG/OB ، edge = أول حافة
    "news_blackout_min": 30,
    "watch_max_atr": 6.0,      # لا نعرض مناطق أبعد من 6 × ATR عن السعر
    "watch_per_side": 2,
}


def _dir_ar(side):
    return "بيع" if side == "sell" else "شراء"


class ICTLiquidity(Strategy):
    key = "ict_liquidity"
    name_ar = "تشيك ليست ICT — سيولة ودعم ومقاومة"
    description_file = "user_rules.md"

    def __init__(self, params=None):
        super().__init__({**DEFAULTS, **(params or {})})

    # ------------------------------------------------------------------ تحضير
    def prepare(self, ctx: dict) -> dict:
        p = self.params
        e, t, d1 = ctx["entry"], ctx["trend"], ctx["d1"]
        st = {
            "atr": ict.atr(e),
            "sw": ict.find_swings(e, p["swing_len"], p["swing_len"]),
            "sw_minor": ict.find_swings(e, p["minor_swing_len"], p["minor_swing_len"]),
            "tsw": ict.find_swings(t, p["trend_swing_len"], p["trend_swing_len"]),
            "sessions": label_sessions(e),
            "asia": asia_ranges(e),
            "cbdr": asia_ranges(e, name="cbdr"),
            "days": self._trading_days(e),
        }
        st["tstruct"] = ict.market_structure(t, st["tsw"])
        st["_trend_df"] = t
        d1_atr = float(ict.atr(d1).iloc[-1]) if len(d1) else float(st["atr"].iloc[-1]) * 8
        st["d1_atr"] = d1_atr
        h4 = ctx.get("h4") if ctx.get("h4") is not None else t
        st["sr"] = ict.historical_sr([(d1, 1), (h4, 3)], p["sr_tol_atr_d1"] * d1_atr)
        # طول الشمعة = الفرق الأكثر تكراراً (فجوة الويكند أو الاستراحة اليومية ما تخرّبه)
        st["entry_delta"] = (e.index.to_series().diff().dropna().mode().iloc[0] if len(e) > 2
                             else pd.Timedelta("15min"))
        st["trend_delta"] = pd.Timedelta(ctx["cfg"]["timeframes"].get("trend_delta", "4h"))
        return st

    @staticmethod
    def _trading_days(e: pd.DataFrame) -> list[dict]:
        """يوم التداول يبدأ 17:00 نيويورك. نحتاجه لقمة وقاع اليوم السابق (PDH/PDL)."""
        key = (e.index.tz_convert("America/New_York") + pd.Timedelta(hours=7)).date
        out = []
        for d, g in e.groupby(key):
            idx = [e.index.get_loc(x) for x in g.index]
            out.append({"date": d, "high": float(g.high.max()), "low": float(g.low.min()),
                        "first_i": idx[0], "last_i": idx[-1]})
        return out

    def trend_at(self, st: dict, ts: pd.Timestamp, entry_delta) -> dict:
        evs = [ev for ev in st["tstruct"]["events"] if ev.time + st["trend_delta"] <= ts + entry_delta]
        if not evs:
            return {"trend": "range", "event": None}
        return {"trend": evs[-1].direction, "event": evs[-1]}

    # ------------------------------------------------------------------ السيولة عند لحظة j
    def pools_at(self, e: pd.DataFrame, st: dict, j: int) -> list[ict.LiquidityPool]:
        p = self.params
        a = float(st["atr"].iloc[j - 1])
        tol = max(p["eq_tol_min"], p["eq_tol_atr"] * a)
        lo = max(0, j - p["pool_window"])
        sw = [s for s in st["sw"] if lo <= s.i and s.confirmed_at < j]
        pools = ict.equal_levels(e, sw, tol, upto=j)
        eq_levels = {(pl.side, round(pl.level)) for pl in pools}
        for sp in ict.single_swing_pools(sw, j, last_n=3):
            if (sp.side, round(sp.level)) not in eq_levels:
                pools.append(sp)
        for src in ("cbdr", "asia"):
            for ar in st.get(src, []):
                end_i = e.index.get_loc(ar["end"])
                if lo <= end_i < j - 1:
                    pools.append(ict.LiquidityPool("high", round(ar["high"], 2), 1, end_i, end_i, src, times=[ar["start"]]))
                    pools.append(ict.LiquidityPool("low", round(ar["low"], 2), 1, end_i, end_i, src, times=[ar["start"]]))
        cur = next((n for n, d in enumerate(st["days"]) if d["first_i"] <= j - 1 <= d["last_i"]), None)
        if cur:  # اليوم السابق المكتمل (وليس اليوم الحالي)
            d = st["days"][cur - 1]
            pools.append(ict.LiquidityPool("high", round(d["high"], 2), 1, d["last_i"], d["last_i"], "PDH"))
            pools.append(ict.LiquidityPool("low", round(d["low"], 2), 1, d["last_i"], d["last_i"], "PDL"))
        rh, rl = ict.dealing_range(st["tsw"], st["_trend_df"], self._trend_upto(st, e.index[j - 1]))
        for pl in pools:
            ict.update_pool_status(e, pl, tol, upto=j)
            if (pl.side == "high" and pl.level >= rh - tol) or (pl.side == "low" and pl.level <= rl + tol) \
                    or pl.source in ("PDH", "PDL"):
                pl.scope = "external"
        return pools

    def _trend_upto(self, st, ts):
        t = st["_trend_df"]
        n = int((t.index + st["trend_delta"] <= ts + st["entry_delta"]).sum())
        return max(n, 1)

    # ------------------------------------------------------------------ تقييم كسر وهمي → فرصة
    def evaluate_sweep(self, ctx, st, sw: ict.Sweep, upto: int) -> dict:
        p, e = self.params, ctx["entry"]
        side, j = sw.trade_side, sw.i
        A = st["atr"]
        # هيكل القاعدة: آخر قاع داخلي (للبيع) أو قمة داخلية (للشراء) قبل الكسر الوهمي
        kind = "low" if side == "sell" else "high"
        minors = [s for s in st["sw_minor"] if s.kind == kind and s.confirmed_at <= j and s.i >= j - 20]
        if minors:
            base_level = minors[-1].price
        else:
            seg = e.iloc[max(0, j - 10):j]
            base_level = float(seg.low.min() if side == "sell" else seg.high.max())
        disp = ict.find_displacement(e, j, side, A, base_level, p["disp_within"], p["disp_body_atr"],
                                     p["disp_min_body_ratio"], upto)
        trend = self.trend_at(st, e.index[j], st["entry_delta"])
        rh, rl = ict.dealing_range(st["tsw"], st["_trend_df"], self._trend_upto(st, e.index[j]))
        setup = {
            "side": side, "side_ar": _dir_ar(side), "strategy": self.key,
            "sweep": {"time": e.index[j], "level": sw.pool.level, "source": sw.pool.source,
                      "touches": sw.pool.touches, "scope": sw.pool.scope, "extreme": round(sw.extreme, 2),
                      "excess": sw.excess, "i": j},
            "base_level": round(base_level, 2),
            "trend": trend["trend"], "dealing_range": {"high": round(rh, 2), "low": round(rl, 2)},
            "displacement": None, "fvg": None, "ob": None, "plan": None,
        }
        if disp is None:
            waited = upto - 1 - j
            setup["status"] = "waiting_confirmation" if waited < p["disp_within"] else "no_confirmation"
            setup["checklist"] = self.checklist(ctx, st, setup)
            return setup

        setup["displacement"] = {"time": disp.time, "move": disp.move, "candles": disp.candles,
                                 "broke": disp.broke_level, "end_i": disp.end}
        d = "bear" if side == "sell" else "bull"
        fvgs = [g for g in ict.find_fvgs(e, j, disp.end + 1, p["fvg_min_atr"] * float(A.iloc[disp.end]))
                if g.direction == d]
        ob = ict.find_order_block(e, disp.start, d)
        if fvgs:
            g = fvgs[0]
            setup["fvg"] = {"top": round(g.top, 2), "bottom": round(g.bottom, 2), "time": g.time}
        if ob:
            setup["ob"] = {"top": round(ob["top"], 2), "bottom": round(ob["bottom"], 2), "time": ob["time"]}
        zone = setup["fvg"] or setup["ob"]
        if zone is None:
            entry = float(e.close.values[disp.end])
        elif p["entry_mode"] == "edge":
            entry = zone["bottom"] if side == "sell" else zone["top"]
        else:
            entry = (zone["top"] + zone["bottom"]) / 2
        # OTE: فيبوناتشي على موجة الإزاحة (من ذيل السحب لنهاية الشمعة الدافعة) — الدخول عند 0.705
        from core.ote import h4_wicks, in_macro, ote_check
        if side == "sell":
            leg_hi, leg_lo = float(sw.extreme), float(e.low.values[j:disp.end + 1].min())
        else:
            leg_lo, leg_hi = float(sw.extreme), float(e.high.values[j:disp.end + 1].max())
        zl = [(g.bottom, g.top, "FVG") for g in fvgs]
        if ob:
            zl.append((ob["bottom"], ob["top"], "أوردر بلوك"))
        zl += h4_wicks(ctx.get("h4"), side, e.index[j])
        ote = ote_check(side, leg_hi, leg_lo, zl, tol=0.1 * float(A.iloc[disp.end]))
        setup["ote"] = ote
        if ote["ok"]:
            entry = ote["entry"]
        # الماكرو: شمعة السحب أو الشمعة الدافعة لازم تتقاطع مع دقائق الماكرو
        win = None
        for k in [j] + list(range(disp.start, disp.end + 1)):
            win = in_macro(e.index[k], e.index[k] + st["entry_delta"])
            if win:
                break
        setup["macro"] = {"ok": win is not None, "window": win}
        # الأهداف: سيولة داخلية أولًا ثم خارجية بالاتجاه المعاكس
        pools = self.pools_at(e, st, disp.end + 1)
        tside = "low" if side == "sell" else "high"
        targets = [(f"{pl.source} {pl.scope}", pl.level) for pl in pools if pl.side == tside and pl.status == "intact"]
        targets.append(("نهاية النطاق (سيولة خارجية)", rl if side == "sell" else rh))
        spread = ctx.get("spread") or 0.3
        risk_cfg = ctx["cfg"]["risk"]
        setup["plan"] = build_trade_plan(side, entry, sw.extreme, p["sl_buffer"] + spread, targets, risk_cfg)
        setup.update(self.track(e, setup, disp.end, upto))
        setup["checklist"] = self.checklist(ctx, st, setup)
        return setup

    def track(self, e, setup, after_i, upto) -> dict:
        """ماذا حدث بعد التأكيد؟ (رجع للدخول؟ ضرب الوقف أم الهدف؟) — يُستخدم للحالة اللحظية والباك تست."""
        plan, side = setup["plan"], setup["side"]
        entry, sl, tp1 = plan["entry"], plan["sl"], plan["targets"][0]["price"]
        h, l = e.high.values, e.low.values
        entered_i = None
        for k in range(after_i + 1, upto):
            if entered_i is None:
                if (side == "sell" and h[k] >= sl) or (side == "buy" and l[k] <= sl):
                    return {"status": "invalidated", "status_i": k}
                if (side == "sell" and l[k] <= tp1) or (side == "buy" and h[k] >= tp1):
                    return {"status": "missed", "status_i": k}
                if (side == "sell" and h[k] >= entry) or (side == "buy" and l[k] <= entry):
                    entered_i = k
                elif k - after_i >= self.params["entry_wait_bars"]:
                    return {"status": "expired", "status_i": k}
            if entered_i is not None:
                hit_sl = (side == "sell" and h[k] >= sl) or (side == "buy" and l[k] <= sl)
                hit_tp = (side == "sell" and l[k] <= tp1) or (side == "buy" and h[k] >= tp1)
                if hit_sl:  # إذا الاثنين بنفس الشمعة نحسبها خسارة (تحفظًا)
                    return {"status": "loss", "status_i": k, "entered_i": entered_i}
                if hit_tp and k > entered_i:
                    return {"status": "win_tp1", "status_i": k, "entered_i": entered_i}
        if entered_i is not None:
            return {"status": "in_trade", "entered_i": entered_i}
        return {"status": "waiting_entry"}

    # ------------------------------------------------------------------ الخطوات السبع
    def checklist(self, ctx, st, s) -> list[dict]:
        p, e = self.params, ctx["entry"]
        side, sw = s["side"], s["sweep"]
        want = "bear" if side == "sell" else "bull"
        steps = []
        # 1 الاتجاه
        tr = s["trend"]
        tr_ar = {"bull": "صاعد", "bear": "هابط", "range": "عرضي/غير واضح"}[tr]
        ok1 = tr == want
        steps.append({"n": 1, "name": "الاتجاه الأكبر", "ok": ok1, "partial": tr == "range",
                      "detail": f"الاتجاه على فريم {ctx['cfg']['timeframes']['trend']}: {tr_ar} — "
                                + ("مع الصفقة" if ok1 else "عكس الصفقة" if tr != "range" else "لا يوجد اتجاه واضح")})
        # 2 السيولة
        strong = sw["touches"] >= 2 or sw["source"] in ("asia", "cbdr", "PDH", "PDL")
        src_ar = {"EQH": "قمم متساوية", "EQL": "قيعان متساوية", "asia": "حد قاعدة آسيا", "cbdr": "حد رينج CBDR",
                  "PDH": "قمة اليوم السابق", "PDL": "قاع اليوم السابق", "swing": "قمة/قاع منفرد"}[sw["source"]]
        steps.append({"n": 2, "name": "السيولة", "ok": strong, "partial": not strong,
                      "detail": f"{src_ar} عند {sw['level']} ({ {1: '1 لمسة', 2: 'لمستان'}.get(sw['touches'], str(sw['touches']) + ' لمسات') }، سيولة "
                                f"{'خارجية' if sw['scope'] == 'external' else 'داخلية'})"})
        # 3 دعم/مقاومة تاريخي
        near = ict.nearest_sr(st["sr"], sw["level"], p["sr_near_atr_d1"] * st["d1_atr"], before=sw["time"])
        steps.append({"n": 3, "name": "دعم/مقاومة تاريخي", "ok": near is not None, "partial": False,
                      "detail": (f"قريب من مستوى يومي {near['level']} تكرر {near['touches']} مرات"
                                 if near else "لا يوجد مستوى تاريخي قريب — وزن أقل")})
        # 4 الجلسة
        sess = st["sessions"]
        sw_sess = sess.iloc[sw["i"]]
        base_seg = sess.iloc[max(0, sw["i"] - 6):sw["i"]]
        base_asia = base_seg.isin(["asia", "cbdr"]).mean() >= 0.5 if len(base_seg) else False
        ok4 = sw_sess in ("london_kz", "ny_kz")
        steps.append({"n": 4, "name": "الجلسة", "ok": ok4, "partial": False,
                      "detail": f"الكسر الوهمي في: {SESSION_AR[sw_sess]}"
                                + (" — والقاعدة تكونت بآسيا/CBDR (نمط قوي)" if base_asia and ok4 else "")
                                + (" — سحب رينج آسيا/CBDR ببداية لندن = نمط Judas Swing" if sw["source"] in ("asia", "cbdr") and sw_sess == "london_kz" else "")
                                + ("" if ok4 else " — سيولة ضعيفة، تحذير")})
        # 5 الكسر الوهمي
        steps.append({"n": 5, "name": "الكسر الوهمي", "ok": True, "partial": False,
                      "detail": f"فتيل وصل {sw['extreme']} (تجاوز {sw['excess']}$ فقط) ثم أغلق داخل المستوى "
                                f"— {sw['time']:%m-%d %H:%M} بغداد"})
        # 6 شمعة التأكيد
        dp = s["displacement"]
        steps.append({"n": 6, "name": "شمعة التأكيد", "ok": dp is not None, "partial": False,
                      "detail": (f"{dp['candles']} شمعة اندفاعية تحركت {dp['move']}$ وأغلقت خلف هيكل القاعدة "
                                 f"{dp['broke']} — {dp['time']:%m-%d %H:%M}" if dp else
                                 f"لم تأتِ بعد. المطلوب: شمعة قوية {'هابطة تغلق تحت' if side == 'sell' else 'صاعدة تغلق فوق'} "
                                 f"{s['base_level']}")})
        # 7 المخاطرة
        pl = s["plan"]
        if pl:
            ok7 = pl["rr_ok"] and pl["size"]["lot"] > 0
            det = (f"دخول {pl['entry']} | وقف {pl['sl']} ({pl['sl_distance']}$) | "
                   f"هدف1 {pl['targets'][0]['price']} (R:R {pl['targets'][0]['rr']}) | لوت {pl['size']['lot']}")
            if not pl["rr_ok"]:
                det += f" — العائد أقل من {pl['min_rr']}:1"
            if pl["size"]["note"]:
                det += " — " + pl["size"]["note"]
        else:
            ok7, det = False, "يُحسب بعد شمعة التأكيد"
        steps.append({"n": 7, "name": "إدارة المخاطرة", "ok": ok7, "partial": pl is None, "detail": det})

        # عوامل التقاطع (القاعدة الذهبية)
        bonus = []
        if pl:
            pd_ = ict.premium_discount(s["dealing_range"]["high"], s["dealing_range"]["low"], pl["entry"])
            good_pd = (side == "sell" and pd_["zone"] == "premium") or (side == "buy" and pd_["zone"] == "discount")
            bonus.append({"name": "Premium/Discount", "ok": good_pd,
                          "detail": f"الدخول عند {pd_['pct']}% من النطاق ({'غالي' if pd_['zone'] == 'premium' else 'رخيص'}) — منتصف النطاق {pd_['eq']}"})
        if s.get("ote"):
            o = s["ote"]
            bonus.append({"name": "OTE (فيبوناتشي)", "ok": o["ok"],
                          "detail": (f"منطقة OTE {o['zone'][0]}-{o['zone'][1]}، {o['why']}" if o.get("zone") else o["why"])})
        if s.get("macro"):
            w = s["macro"]["window"]
            bonus.append({"name": "دقائق الماكرو", "ok": s["macro"]["ok"],
                          "detail": f"ضمن ماكرو {_hm(w[0])}-{_hm(w[1])}" if w else "الحركة صارت خارج أوقات الماكرو"})
        bonus.append({"name": "Order Block", "ok": s["ob"] is not None,
                      "detail": f"{s['ob']['bottom']}-{s['ob']['top']}" if s["ob"] else "غير موجود"})
        bonus.append({"name": "FVG", "ok": s["fvg"] is not None,
                      "detail": f"{s['fvg']['bottom']}-{s['fvg']['top']}" if s["fvg"] else "غير موجودة"})
        # الأخبار وقت الكسر
        if ctx.get("news_events"):
            nb = news_blackout(ctx["news_events"], sw["time"], p["news_blackout_min"])
            if nb:
                bonus.append({"name": "تحذير خبر", "ok": False,
                              "detail": f"الكسر حصل قرب خبر {nb['title']} ({_hm(nb['time'])}) — الحركة قد تكون عشوائية"})
        s["bonus"] = bonus
        passed = sum(1 for x in steps if x["ok"])
        s["score"] = passed
        s["bonus_score"] = sum(1 for b in bonus if b["ok"])
        s["grade"] = ("A" if passed == 7 and s["bonus_score"] >= 2 else
                      "B" if passed >= 6 else "C" if passed >= 5 else "D")
        return steps

    # ------------------------------------------------------------------ البحث عن الفرص
    def find_sweeps(self, ctx, st, start: int, end: int) -> list[ict.Sweep]:
        e, p = ctx["entry"], self.params
        out, seen = [], set()
        for j in range(max(start, 30), end):
            pools = [pl for pl in self.pools_at(e, st, j) if pl.status == "intact"]
            a = float(st["atr"].iloc[j])
            for pl in pools:
                s = ict.detect_sweep_at(e, j, pl, a, p["sweep_max_excess_atr"]) or \
                    ict.two_candle_sweep(e, j, pl, a, p["sweep_max_excess_atr"])
                if s:
                    key = (s.trade_side, j)
                    if key in seen:  # أكثر من سيولة سُحبت بنفس الشمعة → نأخذ الأقوى
                        prev = next(x for x in out if (x.trade_side, x.i) == key)
                        if (pl.touches, pl.scope == "external") > (prev.pool.touches, prev.pool.scope == "external"):
                            out[out.index(prev)] = s
                        continue
                    seen.add(key)
                    out.append(s)
        return out

    def watch_zones(self, ctx, st, upto) -> list[dict]:
        e, p = ctx["entry"], self.params
        price = float(e.close.iloc[upto - 1])
        a = float(st["atr"].iloc[upto - 1])
        pools = [pl for pl in self.pools_at(e, st, upto) if pl.status == "intact"]
        trend = self.trend_at(st, e.index[upto - 1], st["entry_delta"])["trend"]
        rh, rl = ict.dealing_range(st["tsw"], st["_trend_df"], self._trend_upto(st, e.index[upto - 1]))
        pd_now = ict.premium_discount(rh, rl, price)
        minors_low = [s for s in st["sw_minor"] if s.kind == "low" and s.confirmed_at < upto]
        minors_high = [s for s in st["sw_minor"] if s.kind == "high" and s.confirmed_at < upto]
        zones = []
        for side in ("high", "low"):
            cand = [pl for pl in pools if pl.side == side and ((pl.level > price) if side == "high" else (pl.level < price))]
            cand.sort(key=lambda pl: abs(pl.level - price))
            # ندمج المستويات القريبة جدًا من بعض
            merged = []
            for pl in cand:
                if merged and abs(pl.level - merged[-1][0].level) <= max(1.0, 0.3 * a):
                    merged[-1].append(pl)
                else:
                    merged.append([pl])
            merged = [g for g in merged if abs(g[0].level - price) <= p["watch_max_atr"] * a] or merged[:1]
            for grp in merged[:p["watch_per_side"] + 1]:
                lead = max(grp, key=lambda x: (x.touches, x.scope == "external"))
                lvl = max(x.level for x in grp) if side == "high" else min(x.level for x in grp)
                trade = "sell" if side == "high" else "buy"
                aligned = (trend == "bear" and trade == "sell") or (trend == "bull" and trade == "buy")
                lvl_pd = ict.premium_discount(rh, rl, lvl)["zone"]
                pd_ok = (trade == "sell" and lvl_pd == "premium") or (trade == "buy" and lvl_pd == "discount")
                near = ict.nearest_sr(st["sr"], lvl, p["sr_near_atr_d1"] * st["d1_atr"])
                touches = sum(x.touches for x in grp)
                score = (2 if aligned else 0) + (1 if pd_ok else 0) + (1 if near else 0) + min(touches, 3) \
                        + (1 if lead.scope == "external" else 0)
                base = (minors_low[-1].price if trade == "sell" and minors_low else
                        minors_high[-1].price if trade == "buy" and minors_high else None)
                if base is not None and abs(base - lvl) > 2.5 * a:
                    base = None  # القاعدة ستتكون لاحقًا قرب المستوى
                srcs = "+".join(sorted({x.source for x in grp}))
                zones.append({
                    "level": round(lvl, 2), "side": side, "trade_if_swept": trade, "trade_ar": _dir_ar(trade),
                    "sources": srcs, "touches": touches, "scope": lead.scope,
                    "distance": round(abs(lvl - price), 2), "distance_atr": round(abs(lvl - price) / a, 1),
                    "trend_aligned": aligned, "pd_ok": pd_ok, "near_sr": near["level"] if near else None,
                    "score": score,
                    "wait_for": (f"فتيل {'فوق' if side == 'high' else 'تحت'} {lvl:.2f} بفارق بسيط ثم إغلاق "
                                 f"{'تحته' if side == 'high' else 'فوقه'}، ثم شمعة اندفاعية "
                                 f"{'هابطة تغلق تحت' if trade == 'sell' else 'صاعدة تغلق فوق'} "
                                 + (f"{base:.2f}" if base else ("آخر قاع داخلي يتكون" if trade == "sell" else "آخر قمة داخلية تتكون")
                                    + " قبل الكسر")) + " — داخل جلسة لندن أو نيويورك فقط",
                })
        zones.sort(key=lambda z: (-z["score"], z["distance"]))
        return zones, {"price": round(price, 2), "trend": trend, "pd": pd_now, "atr": round(a, 2)}

    # ------------------------------------------------------------------ نقطة الدخول الرئيسية
    def analyze(self, ctx: dict) -> dict:
        e = ctx["entry"]
        upto = ctx.get("upto") or len(e)
        st = self.prepare(ctx)
        st["_trend_df"] = ctx["trend"]
        zones, now_ctx = self.watch_zones(ctx, st, upto)
        sweeps = self.find_sweeps(ctx, st, upto - self.params["sweep_lookback"], upto)
        setups = [self.evaluate_sweep(ctx, st, s, upto) for s in sweeps]
        live = [s for s in setups if s["status"] in ("waiting_confirmation", "waiting_entry", "in_trade")]
        trend_ev = self.trend_at(st, e.index[upto - 1], st["entry_delta"])["event"]
        now = ctx.get("now") or e.index[upto - 1]
        blackout = news_blackout(ctx.get("news_events") or [], now, self.params["news_blackout_min"])
        context = {
            **now_ctx,
            "trend_event": (f"{trend_ev.kind} {'صاعد' if trend_ev.direction == 'bull' else 'هابط'} عند {trend_ev.level:.2f} "
                            f"({trend_ev.time:%m-%d %H:%M})" if trend_ev else "لا يوجد"),
            "sequence": st["tstruct"]["sequence"],
            "last_candle": e.index[upto - 1],
            "session_now": SESSION_AR[st["sessions"].iloc[upto - 1]],
            "sessions_today": session_windows_baghdad(e.index[upto - 1]),
            "asia_today": ({k: (round(v, 2) if isinstance(v, float) else v) for k, v in st["asia"][-1].items()}
                           if st["asia"] else None),
            "sr_near": sorted([x for x in st["sr"] if abs(x["level"] - now_ctx["price"]) < 3 * st["d1_atr"]],
                              key=lambda x: abs(x["level"] - now_ctx["price"]))[:6],
            "news_blackout": blackout,
        }
        return {"strategy": self.key, "name_ar": self.name_ar, "context": context,
                "watch_zones": zones[:6], "setups": setups, "live_setups": live}
