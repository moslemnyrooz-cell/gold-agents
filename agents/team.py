"""
فريق الإيجنتز — كل إيجنت له مهمة واحدة واضحة، والمنسّق (Orchestrator) يجمع نتائجهم.

  1. إيجنت البيانات      MarketDataAgent  → يجلب الشموع (M15 / H1 / H4 / D1) والسبريد
  2. إيجنت الأخبار       NewsAgent        → التقويم الاقتصادي + عناوين الأخبار + تحليلها بالذكاء الاصطناعي
  3. إيجنت الاستراتيجية  StrategyAgent    → يطبق كل استراتيجية مفعّلة (الخطوات السبع) ويخرج المناطق والفرص
  4. إيجنت المخاطرة      RiskAgent        → بوابات المنع: خبر قريب، سوق مغلق، أوقات خطرة، حد الصفقات اليومي
  5. إيجنت المحلل       AnalystAgent     → (Claude) يكتب الخلاصة بالعربي المبسط بدون تغيير أي رقم
  6. إيجنت الإشعارات     NotifierAgent    → رسالة + صورة شارت إلى تيليجرام، ويحفظ التقرير
"""
from __future__ import annotations

from core.timefmt import hm as _hm

import json
import traceback
from datetime import datetime
from pathlib import Path

import pandas as pd

from core import chart, llm, news
from core.data import get_candles, mt5_tick, resample
from core.notify import telegram_send
from core.sessions import BAGHDAD, NEW_YORK, is_market_closed
from strategies import load_strategies

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"


def _jsonable(o):
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.strftime("%Y-%m-%d %H:%M")
    if hasattr(o, "item"):
        return o.item()
    if hasattr(o, "__dict__"):
        return {k: v for k, v in o.__dict__.items() if not k.startswith("_")}
    return str(o)


# ============================================================ 1. البيانات
# الفريمات الكبيرة ما تتغير كل 15 دقيقة → نخزنها حتى نوفر طلبات Twelve Data للمراقبة اللحظية
_CACHE: dict = {}
_TTL = {"H1": 60, "H4": 60, "D1": 360}  # دقائق


def _cached(cfg: dict, tf: str, bars: int):
    if cfg["data"]["source"] != "twelvedata" or tf not in _TTL:
        return get_candles(cfg, tf, bars)
    now = pd.Timestamp.now(tz="UTC")
    hit = _CACHE.get(tf)
    # H1 يتجدد مع بداية كل ساعة (شمعة جديدة سكّرت)، والباقي حسب المدة
    same_day = hit and hit[0].tz_convert(BAGHDAD).date() == now.tz_convert(BAGHDAD).date()
    if hit and (now - hit[0]) < pd.Timedelta(minutes=_TTL[tf]) and (tf != "H1" or hit[0].hour == now.hour) \
            and (tf != "D1" or same_day):
        return hit[1]
    df = get_candles(cfg, tf, bars)
    _CACHE[tf] = (now, df)
    return df


class MarketDataAgent:
    name = "إيجنت البيانات"

    def run(self, cfg: dict) -> dict:
        tf = cfg["timeframes"]
        bars = cfg["data"].get("bars", {})
        entry = get_candles(cfg, tf["entry"], bars.get("entry", 1500))
        # drop the still-forming candle (data source returns it)
        step = pd.Timedelta(minutes={"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60}.get(tf["entry"], 15))
        if len(entry) > 1 and entry.index[-1] + step > pd.Timestamp.now(tz=entry.index.tz or BAGHDAD):
            entry = entry.iloc[:-1]
        trend = _cached(cfg, tf["trend"], bars.get("trend", 500)) if tf["trend"] != tf["entry"] else entry
        try:
            h4 = trend if tf["trend"] == "H4" else _cached(cfg, "H4", bars.get("h4", 500))
        except Exception:
            h4 = resample(entry, "H4")
        try:
            d1 = _cached(cfg, "D1", bars.get("d1", 250))
        except Exception:
            d1 = resample(entry, "D1")
        d1 = d1[d1.index.normalize() < entry.index[-1].normalize()]  # اليوم الحالي غير مكتمل
        tick = mt5_tick(cfg["data"].get("mt5_symbol", "XAUUSD")) if cfg["data"]["source"] == "mt5" else None
        spread = tick["spread"] if tick else cfg["risk"].get("assumed_spread", 0.3)
        if tick:
            cfg["risk"]["contract_size"] = tick["contract_size"]
        out = {"entry": entry, "trend": trend, "h4": h4, "d1": d1, "spread": spread, "tick": tick}
        try:
            from core.rules_report import set_data
            set_data(out)
        except Exception:
            pass
        return out


# ============================================================ 2. الأخبار
class NewsAgent:
    name = "إيجنت الأخبار"

    def run(self, cfg: dict, now: pd.Timestamp) -> dict:
        ncfg = cfg.get("news", {})
        out = {"events": [], "upcoming": [], "headlines": [], "sentiment": None, "errors": []}
        if not ncfg.get("enabled", True):
            return out
        try:
            out["events"] = news.economic_calendar(tuple(ncfg.get("currencies", ["USD"])))
            out["upcoming"] = news.upcoming(out["events"], now, ncfg.get("lookahead_hours", 24))
        except Exception as ex:
            out["errors"].append(f"التقويم الاقتصادي: {type(ex).__name__}: {ex}")
        try:
            out["headlines"] = news.headlines(ncfg.get("rss_feeds", []), ncfg.get("keywords", []))
        except Exception as ex:
            out["errors"].append(f"عناوين الأخبار: {type(ex).__name__}")
        return out

    def sentiment(self, cfg: dict, out: dict) -> None:
        """يستدعي Claude فقط عندما ستُرسل رسالة فعلًا (توفير التكلفة)."""
        if not cfg.get("llm", {}).get("enabled"):
            return
        try:
            out["sentiment"] = llm.news_sentiment(cfg, out["headlines"], out["upcoming"])
        except Exception as ex:
            out["errors"].append(f"تحليل الأخبار: {type(ex).__name__}")


# ============================================================ 3. الاستراتيجيات
class StrategyAgent:
    name = "إيجنت الاستراتيجية"

    def run(self, cfg: dict, data: dict, news_out: dict, now) -> list[dict]:
        results = []
        for strat in load_strategies(cfg):
            ctx = {**data, "cfg": cfg, "now": now, "news_events": news_out["events"]}
            r = strat.analyze(ctx)
            r["_description"] = strat.description()
            results.append(r)
        return results


# ============================================================ 4. المخاطرة (بوابات المنع)
class RiskAgent:
    name = "إيجنت المخاطرة"

    def run(self, cfg: dict, now: pd.Timestamp, news_out: dict, data: dict) -> list[dict]:
        gates = []
        ny = now.tz_convert(NEW_YORK)
        if is_market_closed(now):
            gates.append({"block": True, "why": "السوق مغلق (عطلة نهاية الأسبوع)"})
        if ny.weekday() == 6 or (ny.weekday() == 0 and ny.hour < 1):
            gates.append({"block": True, "why": "أول ساعات بعد افتتاح الأسبوع — سبريد عالي وحركة غير طبيعية"})
        if ny.weekday() == 4 and ny.hour >= 16:
            gates.append({"block": True, "why": "آخر ساعة قبل إغلاق الجمعة"})
        if any(e.startswith("التقويم") for e in news_out.get("errors", [])) and not news_out.get("events"):
            gates.append({"block": True, "why": "تعذّر جلب تقويم الأخبار، فما نعرف إذا أكو خبر قوي قريب — لا دخول حتى يرجع"})
        nb = news.news_blackout(news_out["events"], now, cfg["risk"].get("news_blackout_min", 30))
        if nb:
            gates.append({"block": True, "why": f"خبر قوي {nb['title']} الساعة {_hm(nb['time'])} بغداد "
                                               f"({nb['minutes_from_now']:+d} دقيقة) — ممنوع الدخول ±30 دقيقة"})
        max_spread = cfg["risk"].get("max_spread", 0.6)
        if data.get("spread") and data["spread"] > max_spread:
            gates.append({"block": True, "why": f"السبريد {data['spread']}$ أعلى من الطبيعي ({max_spread}$)"})
        journal = REPORTS / "journal.csv"  # سجل صفقاتك اليدوي (اختياري)
        if journal.exists():
            j = pd.read_csv(journal)
            today = j[j["date"] == now.strftime("%Y-%m-%d")]
            if len(today) >= cfg["risk"].get("max_trades_per_day", 2):
                gates.append({"block": True, "why": f"وصلت حد الصفقات اليومي ({len(today)})"})
            if len(today) >= 2 and (today["result"].tail(2) == "loss").all():
                gates.append({"block": True, "why": "خسارتان متتاليتان اليوم — توقف حتى الغد"})
        return gates


# ============================================================ 5. المحلل (Claude)
class AnalystAgent:
    name = "إيجنت المحلل"

    def run(self, cfg, results, news_out, gates, image: str | None = None) -> str | None:
        if not cfg.get("llm", {}).get("enabled", True):
            return None
        texts = []
        for r in results:
            compact = {k: v for k, v in r.items() if not k.startswith("_") and k != "setups"}
            compact["gates"] = gates
            compact["upcoming_news"] = news_out["upcoming"]
            js = json.dumps(compact, ensure_ascii=False, default=_jsonable)[:14000]
            t = llm.analyst_summary(cfg, r["_description"], js, news_out.get("sentiment"),
                                    image if r is results[0] else None)
            if t and not t.startswith("[خطأ"):
                texts.append(t)
        return "\n\n".join(texts) or None


# ============================================================ 6. الإشعارات
STATUS_AR = {
    "waiting_confirmation": "⏳ حصل الكسر الوهمي — ننتظر شمعة التأكيد",
    "no_confirmation": "❌ لم يأتِ تأكيد — ملغاة",
    "waiting_entry": "🟢 تأكيد مكتمل — ننتظر رجوع السعر لمنطقة الدخول",
    "in_trade": "📈 السعر لمس الدخول — الصفقة (لو دخلت) جارية",
    "win_tp1": "✅ وصلت الهدف الأول",
    "loss": "🛑 ضربت الوقف",
    "missed": "↗️ تحرك للهدف بدون رجوع للدخول — فاتت",
    "invalidated": "🚫 السعر تجاوز الوقف قبل الدخول — ملغاة",
    "expired": "⌛ انتهى وقت الانتظار",
}
TREND_AR = {"bull": "صاعد", "bear": "هابط", "range": "عرضي"}
SRC_AR = {"EQH": "قمم متساوية", "EQL": "قيعان متساوية", "asia": "حد آسيا", "cbdr": "حد CBDR", "PDH": "قمة أمس",
          "PDL": "قاع أمس", "swing": "قمة/قاع"}


def format_report(cfg, now, results, news_out, gates, analyst_text) -> str:
    L = []
    for r in results:
        c = r["context"]
        live = r["live_setups"]
        ms = int((cfg.get("signals") or {}).get("min_score", 5))
        ready = sorted([s for s in live if s["status"] == "waiting_entry" and s["score"] >= ms
                        and __import__("core.risk", fromlist=["entry_ok"]).entry_ok(s, float((cfg.get("signals") or {}).get("max_sl", 15)))], key=lambda s: -s["score"])
        if not (cfg.get("strategy") or {}).get("legacy_7step", False):
            ready = []   # نموذج الـ 7 خطوات مؤرشف — التوصيات الآن من نموذج CISD فقط
        blocked = any(g["block"] for g in gates)
        if ready and not blocked:
            s = ready[0]
            action = f"سيناريو {s['side_ar']} مشروط ({s['score']}/7)"
        else:
            action = "انتظار" + (" — يوجد مانع (انظر التحذيرات)" if blocked else " — الخطة غير مفعّلة بعد")
        L.append(f"🟡 الذهب XAUUSD — {r['name_ar']}")
        L.append(f"🕒 آخر شمعة مغلقة: {c['last_candle']:%Y-%m-%d %H:%M} بغداد ({cfg['timeframes']['entry']})")
        L.append(f"➡️ التصرف المقترح الآن: {action}")
        L.append("")
        L.append(f"السعر: {c['price']} | الاتجاه ({cfg['timeframes']['trend']}): {TREND_AR[c['trend']]} — {c['trend_event']}")
        L.append(f"البنية: {c['sequence']}")
        if c.get("bias"):
            from agents.bias import lines as bias_lines
            L.extend(bias_lines(c["bias"]))
        pdz = c["pd"]
        L.append(f"النطاق: {pdz['low']} ← {pdz['high']} | منتصفه {pdz['eq']} | السعر في "
                 f"{'Premium (غالي — أفضل للبيع)' if pdz['zone'] == 'premium' else 'Discount (رخيص — أفضل للشراء)'} {pdz['pct']}%")
        st = c["sessions_today"]
        L.append(f"الجلسة الآن: {c['session_now']} | CBDR {st['cbdr'][0]}-{st['cbdr'][1]} · آسيا {st['asia'][0]}-{st['asia'][1]} · لندن "
                 f"{st['london_kz'][0]}-{st['london_kz'][1]} · نيويورك {st['ny_kz'][0]}-{st['ny_kz'][1]}")
        if c.get("sr_near"):
            L.append("دعم/مقاومة تاريخي قريب: " + "، ".join(f"{x['level']} ({x['touches']}×)" for x in c["sr_near"][:4]))
        L.append("")
        L.append("📍 مناطق المراقبة (السيولة التي لم تُسحب بعد):")
        for n, z in enumerate(r["watch_zones"][:4], 1):
            src = "+".join(SRC_AR.get(s, s) for s in z["sources"].split("+"))
            tags = [("✅ مع الاتجاه" if z["trend_aligned"] else "⚠️ عكس الاتجاه"),
                    ("✅ منطقة سعرية مناسبة" if z["pd_ok"] else "⚠️ منطقة سعرية غير مناسبة")]
            if z["near_sr"]:
                tags.append(f"✅ دعم/مقاومة تاريخي {z['near_sr']}")
            tw = "لمسة" if z["touches"] == 1 else "لمستان" if z["touches"] == 2 else "لمسات"
            L.append(f"{n}) {z['level']} — {src} ({(str(z['touches']) + ' ') if z['touches'] != 2 else ''}{tw}، سيولة "
                     f"{'خارجية' if z['scope'] == 'external' else 'داخلية'}) — يبعد {z['distance']}$")
            L.append(f"   إذا سُحبت → فرصة {z['trade_ar']} | {' · '.join(tags)} | تقييم {z['score']}/8")
            L.append(f"   ننتظر: {z['wait_for']}")
        recent = [s for s in r["setups"] if s["status"] not in ("no_confirmation",)][-3:]
        if recent:
            L.append("")
            L.append("🎯 الفرص الأخيرة:")
            for s in recent:
                L.append(f"• {s['side_ar']} بعد سحب {SRC_AR.get(s['sweep']['source'], s['sweep']['source'])} "
                         f"{s['sweep']['level']} ({s['sweep']['time']:%m-%d %H:%M}) — {STATUS_AR[s['status']]} "
                         f"— الخطوات {s['score']}/7 تقييم {s['grade']}")
                for ck in s["checklist"]:
                    L.append(f"   {'✅' if ck['ok'] else '❌'} {ck['n']}. {ck['name']}: {ck['detail']}")
                if s.get("plan") and s["status"] in ("waiting_entry", "in_trade") and s["score"] < ms:
                    L.append("   ⛔ خطوات ناقصة → الاستراتيجية لا تنطبق. للمتابعة والتعلّم فقط، ليست فرصة دخول.")
                elif s.get("plan") and s["status"] in ("waiting_entry", "in_trade"):
                    p = s["plan"]
                    tps = " | ".join(f"{t['price']} (R:R {t['rr']})" for t in p["targets"])
                    L.append(f"   ▶ دخول {p['entry']} · وقف {p['sl']} · أهداف {tps} · لوت {p['size']['lot']} "
                             f"(مخاطرة {p['size']['real_risk']}$)")
    if gates:
        L.append("")
        L.append("⛔ تحذيرات إيجنت المخاطرة:")
        L += [f"• {g['why']}" for g in gates]
    if news_out["upcoming"]:
        L.append("")
        L.append("📰 أخبار قادمة (بغداد):")
        for e in news_out["upcoming"][:6]:
            L.append(f"• {e['time']:%a %H:%M} — {e['title']} ({e['impact']}) توقع {e.get('forecast') or '-'} سابق {e.get('previous') or '-'}")
    if news_out.get("sentiment"):
        s = news_out["sentiment"]
        L.append(f"🧠 قراءة الأخبار: {s.get('bias')} ({s.get('confidence', '')}) — {s.get('summary_ar', '')}")
    if news_out["errors"]:
        L.append("ℹ️ " + " | ".join(news_out["errors"]))
    if analyst_text:
        L.append("")
        L.append("🤖 خلاصة المحلل:")
        L.append(analyst_text)
    L.append("")
    L.append("⚠️ تحليل آلي للمساعدة وليس توصية. القرار والتنفيذ لك. جرّب على الديمو أولًا.")
    return "\n".join(L)


class NotifierAgent:
    name = "إيجنت الإشعارات"

    def __init__(self):
        self.state_file = REPORTS / "state.json"

    def _state(self):
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def should_send(self, cfg, results, trigger) -> tuple[bool, str]:
        """لا نرسل نفس الشيء كل 15 دقيقة: نرسل عند فرصة جديدة/تغيّر حالتها، أو بداية جلسة، أو تنبيه TradingView."""
        mode = cfg.get("telegram", {}).get("send_mode", "changes")
        if trigger == "schedule" and mode in (False, "off", "alerts", "none"):
            return False, "التقرير الدوري متوقف (تنبيهات فقط)"   # التحليل يبقى ينحفظ لزر /status واللوحة
        if trigger != "schedule" or mode == "always":
            return True, trigger
        st = self._state()
        keys = sorted(f"{r['strategy']}|{s['side']}|{s['sweep']['time']:%Y%m%d%H%M}|{s['status']}"
                      for r in results for s in r["live_setups"])
        last_candle = results[0]["context"]["last_candle"]
        sess = results[0]["context"]["session_now"]
        new_session = sess != st.get("session") and sess != "خارج الجلسات الرئيسية"
        changed = keys != st.get("keys")
        st.update({"keys": keys, "session": sess, "last_candle": f"{last_candle}"})
        REPORTS.mkdir(exist_ok=True)
        self.state_file.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        if changed:
            return True, "تغيّر في الفرص"
        if new_session:
            return True, "بداية جلسة"
        return False, "لا جديد"

    def run(self, cfg, data, results, text, trigger, decision=None) -> dict:
        REPORTS.mkdir(exist_ok=True)
        stamp = datetime.now(BAGHDAD).strftime("%Y%m%d_%H%M")
        txt = REPORTS / f"report_{stamp}.txt"
        txt.write_text(text, encoding="utf-8")
        (REPORTS / "latest.txt").write_text(text, encoding="utf-8")
        img = str(REPORTS / "latest.png")
        try:      # نفس شارت التنبيهات ونفس المستويات، حتى كل الصور تتطابق
            from agents.snap import _levels
            chart.alert_chart(data["entry"], img, float(results[0]["context"]["price"]), _levels(), None)
        except Exception:
            try:
                chart.draw(data["entry"], results[0], img, title=f"XAUUSD {cfg['timeframes']['entry']}")
            except Exception:
                img = None
        send, why = decision or self.should_send(cfg, results, trigger)
        sent = telegram_send(cfg, text, img) if send else False
        return {"report": str(txt), "image": img, "telegram": sent, "reason": why}


# ============================================================ المنسّق
class Orchestrator:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        from core.sessions import set_sessions
        set_sessions(cfg)  # أوقات الجلسات من config (نفسها للتنبيهات والخطوة 4)
        self.data_agent = MarketDataAgent()
        self.news_agent = NewsAgent()
        self.strategy_agent = StrategyAgent()
        self.risk_agent = RiskAgent()
        self.analyst = AnalystAgent()
        self.notifier = NotifierAgent()

    def run_once(self, trigger: str = "schedule", tv_payload: dict | None = None) -> dict:
        cfg = self.cfg
        log = []
        data = self.data_agent.run(cfg)
        if trigger == "schedule":
            try:
                from agents.extras import fast_run
                fast_run(cfg, data)
            except Exception as ex:
                print(f"fast path error: {type(ex).__name__}: {ex}", flush=True)
        log.append(f"{self.data_agent.name}: {len(data['entry'])} شمعة {cfg['timeframes']['entry']}، سبريد {data['spread']}")
        now = pd.Timestamp.now(tz=BAGHDAD) if cfg["data"]["source"] != "csv" else data["entry"].index[-1]
        news_out = self.news_agent.run(cfg, now)
        log.append(f"{self.news_agent.name}: {len(news_out['events'])} حدث، {len(news_out['headlines'])} عنوان")
        results = self.strategy_agent.run(cfg, data, news_out, now)
        log.append(f"{self.strategy_agent.name}: {sum(len(r['watch_zones']) for r in results)} منطقة، "
                   f"{sum(len(r['live_setups']) for r in results)} فرصة حية")
        try:  # الاتجاه العام لليوم والأسبوع
            from agents.bias import compute as compute_bias
            for r in results:
                r["context"]["bias"] = compute_bias(data, r["context"]["price"], now if cfg["data"]["source"] != "csv" else None)
        except Exception:
            log.append("الاتجاه العام: خطأ — " + traceback.format_exc(limit=1))
        gates = self.risk_agent.run(cfg, now, news_out, data)
        if tv_payload:
            gates.insert(0, {"block": False, "why": f"تنبيه من TradingView: {tv_payload.get('event', '')} "
                                                    f"{tv_payload.get('side', '')} @ {tv_payload.get('price', '')}"})
        decision = self.notifier.should_send(cfg, results, trigger)
        analyst_text = None
        if decision[0]:  # الذكاء الاصطناعي يُستدعى فقط عندما سنرسل رسالة → تكلفة أقل بكثير
            self.news_agent.sentiment(cfg, news_out)
            img = None
            if cfg.get("llm", {}).get("vision"):  # Claude يشوف الشارت بعينه
                try:
                    REPORTS.mkdir(exist_ok=True)
                    img = str(REPORTS / "vision.png")
                    chart.draw(data["entry"], results[0], img, title=f"XAUUSD {cfg['timeframes']['entry']}")
                except Exception:
                    img = None
            try:
                analyst_text = self.analyst.run(cfg, results, news_out, gates, img)
            except Exception:
                log.append("المحلل: خطأ — " + traceback.format_exc(limit=1))
        full = format_report(cfg, now, results, news_out, gates, analyst_text)
        REPORTS.mkdir(exist_ok=True)
        (REPORTS / "latest_full.txt").write_text(full, encoding="utf-8")
        from agents.simple_report import format_simple
        text = full if cfg.get("telegram", {}).get("style") == "full" else format_simple(cfg, now, results, news_out, gates, analyst_text, data)
        out = self.notifier.run(cfg, data, results, text, trigger, decision)
        log.append(f"{self.notifier.name}: تيليجرام={out['telegram']} ({out['reason']})")
        if out.get("telegram"):          # توصية الدخول بالتقرير تنسجل حتى نبلغ بنتيجتها لاحقاً
            try:
                from agents import outcomes
                from core.risk import entry_ok
                sig = cfg.get("signals") or {}
                for r in (results if (cfg.get("strategy") or {}).get("legacy_7step", False) else []):
                    for s in r["live_setups"]:
                        if s["status"] == "waiting_entry" and s["score"] >= int(sig.get("min_score", 5)) \
                                and s.get("plan") and entry_ok(s, float(sig.get("max_sl", 15))):
                            p = s["plan"]
                            outcomes.add("report", s["side"], p["entry"], p["sl"], p["targets"][0]["price"],
                                         s["sweep"]["time"], f"{s['score']}/7")
            except Exception as ex:
                log.append(f"outcomes: {type(ex).__name__}")
        return {"text": text, "results": results, "log": log, "news": news_out, "data": data, **out}
