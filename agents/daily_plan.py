"""
إيجنت «خطة اليوم» (Claude): مرة واحدة كل يوم تداول قبل جلسة لندن، يكتب سيناريوهات اليوم:
الصاعد، الهابط، أثر الأخبار القادمة، وما يلغي الخطة. يفكر للأمام بشكل مشروط («إذا... فـ...»)
بدون ادعاء معرفة المستقبل، ولا يغيّر أي رقم من أرقام المحرك.

الإعدادات (config.yaml):
  llm:
    anthropic_api_key: ...
    daily_plan: true      # تفعيل الخطة اليومية
    plan_hour: 9          # الساعة (بغداد) — قبل افتتاح لندن
    plan_model: claude-haiku-5-5

تجربة فورية:  python -m agents.daily_plan --now
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pandas as pd

from core import llm
from core.notify import telegram_send
from core.sessions import BAGHDAD, is_market_closed

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "reports" / "daily_plan_state.json"

SYSTEM = """أنت مخطط تداول للذهب تكتب «خطة اليوم» لمتداول مبتدئ.
تستلم بيانات حسابية دقيقة (لا تغيّر أي رقم ولا تخترع مستويات) والأخبار القادمة.
اكتب بالعربية الفصحى المبسطة حصرًا، بجمل قصيرة ومباشرة، بلا حشو ولا مقدمات ولا تكرار ولا إيموجي. اذكر الزبدة فقط.
القارئ مبتدئ لا يعرف مصطلحات التداول: اشرح كل مصطلح فني (مثل سحب سيولة، بريكر بلوك، أوردر بلوك، FVG، MSS، R) بكلمات بسيطة بين قوسين عند أول ذكر، وقل صراحةً ماذا يفعل القارئ (يدخل، ينتظر، أو لا يتداول). اكتب الأوقات بنظام 12 ساعة (مثلاً 5:00 مساءً بدل 17:00).
الشكل المطلوب بالضبط (7 أسطر كحد أقصى):
خطة اليوم — الذهب
الخلاصة: (جملة واحدة: ماذا نفعل اليوم: نبحث عن شراء أم بيع أم ننتظر، ولماذا)
الاتجاه: الأسبوع ... · اليوم ... (من general_bias_week_and_day)
الشراء: إذا ... قرب ... (من المستويات المعطاة فقط)
البيع: إذا ... قرب ...
الأخبار: (الوقت واسم الخبر المهم فقط، أو «لا توجد أخبار مهمة»)
الإلغاء: (مستوى إغلاق واضح)
بيانات أمريكية أقوى من المتوقع تضغط على الذهب عادةً، وأضعف منها تدعمه عادةً. لا تذكر نسب نجاح."""


def _load():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _session_levels() -> list:
    try:
        from agents.session_watch import LEVELS_JSON
        return json.loads(LEVELS_JSON.read_text(encoding="utf-8"))["levels"]
    except Exception:
        return []


def _macros():
    from core.ote import macro_windows_baghdad
    from core.timefmt import hm
    import pandas as _pd
    now = _pd.Timestamp.now(tz=BAGHDAD)
    return [f"{hm(a)} - {hm(b)}" for a, b in macro_windows_baghdad(now) if a.date() == now.date()]


def build_input(result: dict, news_out: dict) -> str:
    c = result["context"]
    zones = [{"level": z["level"], "above_price": z["side"] == "high", "trade_if_swept": z["trade_if_swept"],
              "with_trend": z["trend_aligned"], "near_historic_level": z["near_sr"], "distance_usd": z["distance"]}
             for z in result["watch_zones"][:4]]
    news = [{"time_baghdad": e["time"].strftime("%a %H:%M"), "title": e["title"], "impact": e["impact"],
             "forecast": e.get("forecast"), "previous": e.get("previous")}
            for e in news_out.get("upcoming", [])[:8]]
    payload = {
        "price": c["price"], "trend": c["trend"], "last_structure_break": c["trend_event"],
        "structure": c["sequence"], "range": {"high": c["pd"]["high"], "low": c["pd"]["low"], "mid": c["pd"]["eq"],
                                              "price_position": c["pd"]["zone"]},
        "historic_levels_near": [x["level"] for x in c.get("sr_near", [])[:5]],
        "watch_levels": zones, "sessions_baghdad": c["sessions_today"],
        "session_highs_lows": _session_levels(),
        "general_bias_week_and_day": (__import__("agents.bias", fromlist=["text_for_ai"]).text_for_ai(c.get("bias"))),
        "active_breaker_blocks": (__import__("agents.breaker", fromlist=["active_text"]).active_text()),
        "ict_macro_times_baghdad_today": _macros(),
        "upcoming_news": news,
        "headlines": [h["title"] for h in news_out.get("headlines", []) if not h.get("error")][:12],
    }
    return json.dumps(payload, ensure_ascii=False, default=str)


NIGHT_NOTE = """
هذه «خطة الليل» الأولية؛ الفرص الفعلية تبدأ مع جلسة لندن الساعة 14:00.
اجعل العنوان: خطة الليل — الذهب (أولية)
وأضف في النهاية: التحديث النهائي الساعة 9:00 صباحًا."""

UPDATE_NOTE = """
هذا التحديث النهائي قبل لندن، وخطة الليل مرفقة للمقارنة.
اجعل العنوان: خطة اليوم النهائية — الذهب
وأضف بعد العنوان سطر: التغيير عن الليل: (جملة واحدة، أو «لا تغيير مهم»)"""


def plan_hours(lcfg: dict) -> list[int]:
    hrs = lcfg.get("plan_hours") or [lcfg.get("plan_hour", 9)]
    return sorted(int(h) for h in (hrs if isinstance(hrs, list) else [hrs]))


def make_plan(cfg: dict, result: dict, news_out: dict, mode: str = "single", night_text: str = "") -> str | None:
    c = copy.deepcopy(cfg)
    c.setdefault("llm", {})["model"] = cfg.get("llm", {}).get("plan_model", "claude-haiku-5-5")
    system = SYSTEM + (NIGHT_NOTE if mode == "night" else UPDATE_NOTE if mode == "update" else "")
    user = build_input(result, news_out)
    if mode == "update" and night_text:
        user += "\n\n## خطة الليل (للمقارنة)\n" + night_text[:2000]
    return llm.ask_claude(c, system, user, 900)


def maybe_send_plan(cfg: dict, out: dict, now: pd.Timestamp | None = None, force: bool = False) -> str:
    """تُستدعى بعد كل تحليل. plan_hours: [2, 9] = خطة الليل أول ما يفتح السوق + تحديث نهائي قبل لندن."""
    lcfg = cfg.get("llm", {})
    if not (lcfg.get("daily_plan") or force):
        return "plan off"
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    day = now.strftime("%Y-%m-%d")
    hours = plan_hours(lcfg)
    st = _load()
    sent = st.get("sent", []) if st.get("date") == day else []
    due = [h for h in hours if now.hour >= h]
    if force:
        slot = due[-1] if due else hours[0]
    else:
        if is_market_closed(now) or not due:
            return "not time"
        slot = due[-1]  # إذا فاتت أكثر من وحدة (مثلًا إعادة تشغيل) نرسل الأحدث بس
        if slot in sent or (sent and max(sent) >= slot):
            return "already sent"
    plans = ROOT / "reports" / "plans"
    night_file = plans / f"{day}_night.txt"
    if len(hours) == 1:
        mode = "single"
    elif slot == hours[0]:
        mode = "night"
    else:
        mode = "update"
    news_out = out.get("news") or {}
    if not news_out:
        from agents.team import NewsAgent
        news_out = NewsAgent().run(cfg, now)
    night_text = night_file.read_text(encoding="utf-8") if night_file.exists() else ""
    if mode == "update" and not night_text:  # ما انرسلت خطة ليل (مثلًا السيرفر كان طافي) → خطة عادية
        mode = "single"
    text = make_plan(cfg, out["results"][0], news_out, mode, night_text)
    if not text or text.startswith("[خطأ"):
        return f"plan failed: {text}"
    telegram_send(cfg, text)
    plans.mkdir(parents=True, exist_ok=True)  # تُستخدم بتقرير المساء والمدرب الأسبوعي والأسئلة
    (night_file if mode == "night" else plans / f"{day}.txt").write_text(text, encoding="utf-8")
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({"date": day, "sent": sorted(set(sent + [slot]))}), encoding="utf-8")
    return f"plan sent ({mode})"


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from agents.team import MarketDataAgent, NewsAgent, StrategyAgent
    from run import load_cfg
    cfg = load_cfg("config.yaml")
    now = pd.Timestamp.now(tz=BAGHDAD)
    data = MarketDataAgent().run(cfg)
    news_out = NewsAgent().run(cfg, now)
    results = StrategyAgent().run(cfg, data, news_out, now)
    print(maybe_send_plan(cfg, {"results": results, "news": news_out}, now, force="--now" in sys.argv))
