"""
إيجنتز إضافية بالذكاء الاصطناعي (كلها اختيارية من config.yaml → llm):

  1) السجل (journal): يحفظ كل فرصة تظهر وحالتها الأخيرة → مادة للتقييم والتعلم.
  2) حارس الأخبار (news_watch): كل ساعة يقرأ العناوين الجديدة؛ إذا ظهر خبر مفاجئ قوي يرسل تنبيهًا فوريًا.
  3) تقرير المساء (evening_report): ماذا حصل اليوم، وهل كانت خطة الصباح صحيحة، ودرس اليوم.
  4) المدرب الأسبوعي (weekly_coach): كل سبت يراجع إشارات الأسبوع ونتائجها ويقترح تحسينات.
     يقترح فقط — لا يغيّر الاستراتيجية أبدًا.

تجربة فورية:
  python -m agents.extras news      حارس الأخبار الآن
  python -m agents.extras evening   تقرير المساء الآن
  python -m agents.extras coach     المدرب الأسبوعي الآن
  python -m agents.extras research  باحث الاستراتيجية الآن
"""
from __future__ import annotations

from core.timefmt import hm as _hm

import copy
import json
import sys
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd

from core import llm
from core.notify import telegram_send
from core.sessions import BAGHDAD, is_market_closed

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
JOURNAL = REPORTS / "journal_setups.json"
STATE = REPORTS / "extras_state.json"
PLANS = REPORTS / "plans"
REVIEWS = REPORTS / "reviews"

STATUS_AR = {"waiting_confirmation": "تنتظر تأكيد", "no_confirmation": "ما تأكدت", "waiting_entry": "تنتظر الدخول",
             "in_trade": "داخل الصفقة", "win_tp1": "ربحت (الهدف الأول)", "loss": "خسرت (ضرب الوقف)",
             "missed": "فاتت (راح للهدف بدون دخول)", "invalidated": "انلغت قبل الدخول", "expired": "خلصت بدون دخول"}


# ------------------------------------------------------------------ أدوات مشتركة
def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _ask(cfg: dict, model_key: str, system: str, user: str, default_model: str, max_tokens: int = 1500):
    c = copy.deepcopy(cfg)
    c.setdefault("llm", {})["model"] = cfg.get("llm", {}).get(model_key, default_model)
    t = llm.ask_claude(c, system, user, max_tokens)
    if not t or t.startswith("[خطأ"):
        return None, t
    return t, None


def _model_main(cfg):  # المخ الأساسي (الأذكى)
    return cfg.get("llm", {}).get("model", "claude-sonnet-5-5")


# ------------------------------------------------------------------ 1) السجل
def journal_update(out: dict) -> int:
    """يحفظ كل فرصة (حسب وقت الكسر والاتجاه) مع آخر حالة وصلت لها."""
    j = _read(JOURNAL, {})
    n = 0
    for r in out.get("results", []):
        for s in r.get("setups", []):
            sw = s.get("sweep") or {}
            t = pd.Timestamp(sw.get("time"))
            key = f"{s['side']}|{t:%Y-%m-%d %H:%M}"
            plan = s.get("plan") or {}
            rec = j.get(key, {"first_seen": str(pd.Timestamp.now(tz=BAGHDAD))[:16]})
            rec.update({
                "side": s["side"], "sweep_time": f"{t:%Y-%m-%d %H:%M}", "level": sw.get("level"),
                "source": sw.get("source"), "status": s.get("status"), "score": s.get("score"),
                "grade": s.get("grade"),
                "missing": [x["name"] for x in (s.get("checklist") or []) if not x.get("ok")],
                "entry": plan.get("entry"), "sl": plan.get("sl"),
                "tp1": (plan.get("targets") or [{}])[0].get("price") if plan else None,
                "rr": (plan.get("targets") or [{}])[0].get("rr") if plan else None,
            })
            j[key] = rec
            n += 1
    # نحتفظ بآخر 60 يوم فقط
    cutoff = (pd.Timestamp.now(tz=BAGHDAD) - pd.Timedelta(days=60)).strftime("%Y-%m-%d")
    j = {k: v for k, v in j.items() if v["sweep_time"][:10] >= cutoff}
    _write(JOURNAL, j)
    return n


def journal_between(start: str, end: str) -> list[dict]:
    j = _read(JOURNAL, {})
    return sorted([v for v in j.values() if start <= v["sweep_time"][:10] <= end], key=lambda v: v["sweep_time"])


def _journal_text(items: list[dict]) -> str:
    if not items:
        return "لا توجد فرص مسجلة."
    L = []
    for v in items:
        L.append(f"- {v['sweep_time']} {('بيع' if v['side'] == 'sell' else 'شراء')} عند {v['level']} ({v['source']}) "
                 f"| النتيجة: {STATUS_AR.get(v['status'], v['status'])} | الخطوات {v['score']}/7 تقييم {v['grade']}"
                 + (f" | ناقص: {', '.join(v['missing'][:3])}" if v.get("missing") else "")
                 + (f" | دخول {v['entry']} وقف {v['sl']} هدف {v['tp1']}" if v.get("entry") else ""))
    return "\n".join(L)


# ------------------------------------------------------------------ 2) حارس الأخبار
NEWS_SYSTEM = """أنت حارس أخبار للذهب (XAUUSD). تستلم عناوين أخبار جديدة ظهرت آخر ساعات.
قرر: هل يوجد خبر **مفاجئ وقوي** ممكن يحرك الذهب بقوة الآن؟ (مثل: حرب/هجوم/تصعيد كبير، قرار أو تصريح مفاجئ من الفيدرالي،
رقم اقتصادي أمريكي بعيد جدًا عن المتوقع، أزمة بنوك، رسوم جمركية كبيرة مفاجئة).
الأخبار العادية والتحليلات والتوقعات **ليست** تنبيهًا. كن صارمًا: معظم الوقت الجواب لا.
اكتب النصوص بالفصحى المبسطة، جملة قصيرة لكل حقل. لا تخترع أخبارًا. أجب JSON فقط:
{"alert": true/false, "headline_ar": "ترجمة مختصرة للخبر", "effect": "up|down|unclear",
 "why_ar": "جملة واحدة: سبب تأثيره على الذهب", "advice_ar": "جملة واحدة: ماذا يفعل المتداول"}"""


def _pub(h) -> pd.Timestamp | None:
    try:
        return pd.Timestamp(parsedate_to_datetime(h.get("published"))).tz_convert(BAGHDAD)
    except Exception:
        return None


def news_watch(cfg: dict, now: pd.Timestamp, headlines: list[dict] | None = None, force: bool = False) -> str:
    lc = cfg.get("llm", {})
    if not (lc.get("news_watch") or force):
        return "off"
    st = _read(STATE, {})
    last = st.get("news_last")
    if not force and last and now - pd.Timestamp(last) < pd.Timedelta(minutes=int(lc.get("news_every_min", 60)) - 2):
        return "not time"
    if headlines is None:
        from agents.team import NewsAgent
        headlines = NewsAgent().run(cfg, now)["headlines"]
    seen = set(st.get("news_seen", []))
    fresh = []
    for h in headlines:
        if h.get("error") or h["title"] in seen:
            continue
        p = _pub(h)
        if p is None or now - p < pd.Timedelta(hours=3):
            fresh.append(h)
    st["news_last"] = str(now)
    st["news_seen"] = (list(seen) + [h["title"] for h in headlines if not h.get("error")])[-300:]
    day = now.strftime("%Y-%m-%d")
    if st.get("news_day") != day:
        st["news_day"], st["news_alerts"] = day, 0
    _write(STATE, st)
    if not fresh:
        return "no new headlines"
    if st.get("news_alerts", 0) >= int(lc.get("news_max_alerts", 4)):
        return "daily alert limit"
    payload = "\n".join(f"- {h['title']} ({h.get('source', '')})" for h in fresh[:20])
    t, err = _ask(cfg, "news_model", NEWS_SYSTEM, payload, "claude-haiku-5-5", 600)
    if not t:
        return f"failed: {err}"
    try:
        d = json.loads(t[t.index("{"): t.rindex("}") + 1])
    except Exception:
        return "bad json"
    if not d.get("alert"):
        return f"checked {len(fresh)} headlines — nothing urgent"
    eff = {"up": "قد يرفع الذهب", "down": "قد يخفض الذهب"}.get(d.get("effect"), "قد يسبب حركة قوية في أي اتجاه")
    msg = (f"📰 تنبيه خبر مهم\n{d.get('headline_ar', '')}\n\n"
           f"ماذا يعني؟ {eff}. {d.get('why_ar', '')}\n"
           "الأخبار المهمة تحرك السعر بسرعة وبعنف، وقد تضرب وقف الخسارة بسهولة.\n\n"
           f"ماذا أفعل الآن؟ {d.get('advice_ar', 'انتظر 15–30 دقيقة حتى يهدأ السوق قبل أي دخول.')}")
    telegram_send(cfg, msg)
    st = _read(STATE, {})
    st["news_alerts"] = st.get("news_alerts", 0) + 1
    _write(STATE, st)
    return "ALERT sent"


# ------------------------------------------------------------------ 3) تقرير المساء
EVENING_SYSTEM = """أنت مدرب تداول تكتب «تقرير المساء» لمتداول مبتدئ.
تستلم: حركة الذهب اليوم، وخطة الصباح، والفرص ونتائجها.
اكتب بالعربية الفصحى المبسطة حصرًا، بجمل قصيرة ومباشرة، بلا حشو ولا مقدمات ولا تكرار ولا إيموجي. اذكر الزبدة فقط.
القارئ مبتدئ لا يعرف مصطلحات التداول: اشرح كل مصطلح فني (مثل سحب سيولة، بريكر بلوك، أوردر بلوك، FVG، MSS، R) بكلمات بسيطة بين قوسين عند أول ذكر، وقل صراحةً ماذا يفعل القارئ (يدخل، ينتظر، أو لا يتداول). اكتب الأوقات بنظام 12 ساعة (مثلاً 5:00 مساءً بدل 17:00).
الشكل المطلوب بالضبط (5 أسطر):
تقرير المساء — الذهب
الخلاصة: (جملة واحدة: ماذا حدث اليوم)
الخطة: (صحّت / صحّ نصفها / لم تصح — والسبب بكلمات قليلة، أو «لا توجد خطة»)
الفرص: (العدد والنتيجة)
درس اليوم: (درس عملي واحد)
لا تخترع أرقامًا ولا تضمن ربحًا."""


def evening_report(cfg: dict, now: pd.Timestamp, entry: pd.DataFrame | None = None, force: bool = False) -> str:
    lc = cfg.get("llm", {})
    if not (lc.get("evening_report") or force):
        return "off"
    day = now.strftime("%Y-%m-%d")
    st = _read(STATE, {})
    if not force:
        if now.hour < int(lc.get("evening_hour", 23)) or st.get("evening_day") == day:
            return "not time"
    if entry is None:
        from agents.team import MarketDataAgent
        entry = MarketDataAgent().run(cfg)["entry"]
    d = entry[entry.index.strftime("%Y-%m-%d") == day]
    if d.empty:
        d = entry[entry.index.strftime("%Y-%m-%d") == entry.index[-1].strftime("%Y-%m-%d")]
    o, h, l, c = float(d.open.iloc[0]), float(d.high.max()), float(d.low.min()), float(d.close.iloc[-1])
    hi_t, lo_t = d.high.idxmax(), d.low.idxmin()
    stats = (f"افتتاح {o:.2f}، أعلى {h:.2f} (الساعة {_hm(hi_t)})، أدنى {l:.2f} (الساعة {_hm(lo_t)})، "
             f"الآن {c:.2f}، التغير {c - o:+.2f} دولار، المدى {h - l:.2f} دولار (توقيت بغداد).")
    pf = PLANS / f"{day}.txt"
    nf = PLANS / f"{day}_night.txt"
    plan = (pf.read_text(encoding="utf-8") if pf.exists() else
            nf.read_text(encoding="utf-8") if nf.exists() else "لا توجد خطة صباح اليوم.")
    user = (f"## حركة اليوم\n{stats}\n\n## خطة الصباح\n{plan}\n\n"
            f"## الفرص اليوم\n{_journal_text(journal_between(day, day))}")
    t, err = _ask(cfg, "evening_model", EVENING_SYSTEM, user, _model_main(cfg), 1500)
    if not t:
        return f"failed: {err}"
    telegram_send(cfg, t)
    REVIEWS.mkdir(parents=True, exist_ok=True)
    (REVIEWS / f"{day}.txt").write_text(t, encoding="utf-8")
    st = _read(STATE, {})
    st["evening_day"] = day
    _write(STATE, st)
    return "evening sent"


# ------------------------------------------------------------------ 4) المدرب الأسبوعي
COACH_SYSTEM = """أنت مدرب تداول خبير بمفاهيم ICT تراجع أسبوع متداول مبتدئ يستخدم استراتيجية من 7 خطوات على الذهب.
تستلم: شرح الاستراتيجية، والفرص ونتائجها، والخطط والتقارير.
اكتب بالعربية الفصحى المبسطة حصرًا، بجمل قصيرة ومباشرة، بلا حشو ولا مقدمات ولا تكرار ولا إيموجي. اذكر الزبدة فقط.
القارئ مبتدئ لا يعرف مصطلحات التداول: اشرح كل مصطلح فني (مثل سحب سيولة، بريكر بلوك، أوردر بلوك، FVG، MSS، R) بكلمات بسيطة بين قوسين عند أول ذكر، وقل صراحةً ماذا يفعل القارئ (يدخل، ينتظر، أو لا يتداول). اكتب الأوقات بنظام 12 ساعة (مثلاً 5:00 مساءً بدل 17:00).
الشكل المطلوب بالضبط (6 أسطر):
المراجعة الأسبوعية — الذهب
الخلاصة: (جملة واحدة: كيف كان الأسبوع)
الأرقام: (عدد الفرص: ربح / خسارة / فاتت / أُلغيت — من البيانات فقط)
نقطة القوة: (جملة)
نقطة الضعف: (جملة: الخطوة التي سببت أغلب الخسائر أو الفرص الضائعة)
هدف الأسبوع القادم: (أمر واحد)
لا تخترع أرقامًا. إن كانت البيانات قليلة فاذكر ذلك."""


def weekly_coach(cfg: dict, now: pd.Timestamp, force: bool = False) -> str:
    lc = cfg.get("llm", {})
    if not (lc.get("weekly_coach") or force):
        return "off"
    week = f"{now.isocalendar().year}-W{now.isocalendar().week}"
    st = _read(STATE, {})
    if not force:
        if now.weekday() != int(lc.get("coach_weekday", 5)) or now.hour < int(lc.get("coach_hour", 12)) \
                or st.get("coach_week") == week:
            return "not time"
    start = (now - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    end = now.strftime("%Y-%m-%d")
    items = journal_between(start, end)
    counts = pd.Series([STATUS_AR.get(v["status"], v["status"]) for v in items]).value_counts().to_dict() if items else {}
    texts = []
    for folder, label in ((PLANS, "خطة صباح"), (REVIEWS, "تقرير مساء")):
        for f in sorted(folder.glob("*.txt")) if folder.exists() else []:
            if start <= f.stem <= end:
                texts.append(f"### {label} {f.stem}\n{f.read_text(encoding='utf-8')[:1200]}")
    desc = ROOT / "strategies" / "user_rules.md"
    strategy = desc.read_text(encoding="utf-8")[:6000] if desc.exists() else ""
    user = (f"## الاستراتيجية\n{strategy}\n\n## الفرص ({start} إلى {end})\nالعدد حسب النتيجة: "
            f"{json.dumps(counts, ensure_ascii=False)}\n{_journal_text(items)}\n\n## الخطط والتقارير\n"
            + ("\n\n".join(texts)[:12000] or "لا يوجد"))
    t, err = _ask(cfg, "coach_model", COACH_SYSTEM, user, _model_main(cfg), 2500)
    if not t:
        return f"failed: {err}"
    telegram_send(cfg, t)
    REVIEWS.mkdir(parents=True, exist_ok=True)
    (REVIEWS / f"coach_{week}.txt").write_text(t, encoding="utf-8")
    st = _read(STATE, {})
    st["coach_week"] = week
    _write(STATE, st)
    return "coach sent"


# ------------------------------------------------------------------ 5) باحث الاستراتيجية الأسبوعي
VARIANTS = [
    ("الإعدادات الحالية", {}),
    ("دخول من حافة المنطقة بدل المنتصف", {"entry_mode": "edge"}),
    ("شمعة تأكيد أضعف (0.8 ATR)", {"disp_body_atr": 0.8}),
    ("شمعة تأكيد أقوى (1.3 ATR)", {"disp_body_atr": 1.3}),
    ("وقف أوسع (+2$)", {"sl_buffer": 2.0}),
    ("كسر وهمي أصغر بس (0.5 ATR)", {"sweep_max_excess_atr": 0.5}),
    ("كسر وهمي أكبر مسموح (1.2 ATR)", {"sweep_max_excess_atr": 1.2}),
    ("انتظار أطول للرجوع للدخول (24 شمعة)", {"entry_wait_bars": 24}),
]

RESEARCH_SYSTEM = """أنت باحث استراتيجيات. تستلم نتائج باك تست لنفس الاستراتيجية على الذهب بعدة إعدادات على نفس البيانات.
اكتب بالعربية الفصحى المبسطة حصرًا، بجمل قصيرة ومباشرة، بلا حشو ولا مقدمات ولا تكرار ولا إيموجي. اذكر الزبدة فقط.
القارئ مبتدئ لا يعرف مصطلحات التداول: اشرح كل مصطلح فني (مثل سحب سيولة، بريكر بلوك، أوردر بلوك، FVG، MSS، R) بكلمات بسيطة بين قوسين عند أول ذكر، وقل صراحةً ماذا يفعل القارئ (يدخل، ينتظر، أو لا يتداول). اكتب الأوقات بنظام 12 ساعة (مثلاً 5:00 مساءً بدل 17:00).
الشكل المطلوب بالضبط (5 أسطر):
باحث الاستراتيجية — الذهب
الخلاصة: (جملة واحدة)
الحالية: (عدد الصفقات، والنتيجة بوحدات R)
الأفضل: (اسم التعديل ونتيجته، أو «لا يوجد تعديل أفضل بوضوح»)
التوصية: (نبقى على الحالية، أو نجرب التعديل على الديمو أسبوعين أولًا)
إن كانت الصفقات أقل من 30 فاذكر أن العينة صغيرة. R = مضاعف المخاطرة. لا تخترع أرقامًا."""


def _bt_stats(df) -> dict:
    if df is None or df.empty:
        return {"sweeps": 0, "trades": 0}
    t = df[df["R"].notna()]
    full = t[t["الخطوات المحققة"] == "7/7"]
    return {"sweeps": int(len(df)), "trades": int(len(t)), "wins": int((t["R"] > 0).sum()),
            "losses": int((t["R"] < 0).sum()), "total_R": round(float(t["R"].sum()), 2),
            "trades_7of7": int(len(full)), "wins_7of7": int((full["R"] > 0).sum()),
            "total_R_7of7": round(float(full["R"].sum()), 2)}


def weekly_research(cfg: dict, now: pd.Timestamp, force: bool = False) -> str:
    lc = cfg.get("llm", {})
    if not (lc.get("weekly_research") or force):
        return "off"
    week = f"{now.isocalendar().year}-W{now.isocalendar().week}"
    st = _read(STATE, {})
    if not force:
        if now.weekday() != int(lc.get("research_weekday", 5)) or now.hour < int(lc.get("research_hour", 14)) \
                or st.get("research_week") == week:
            return "not time"
    import backtest
    from agents.team import MarketDataAgent
    c = copy.deepcopy(cfg)
    c["data"].setdefault("bars", {}).update({"entry": 5000, "trend": 1300})
    data = MarketDataAgent().run(c)
    e = data["entry"]
    results = []
    for name, params in VARIANTS:
        try:
            results.append({"name": name, "params": params, **_bt_stats(backtest.run_backtest(c, data, params))})
        except Exception as ex:
            results.append({"name": name, "error": f"{type(ex).__name__}: {ex}"})
    info = {"from": f"{e.index[0]:%Y-%m-%d}", "to": f"{e.index[-1]:%Y-%m-%d}", "bars": len(e),
            "timeframe": c["timeframes"]["entry"]}
    _write(REPORTS / f"research_{week}.json", {"info": info, "results": results})
    user = json.dumps({"data": info, "variants": results}, ensure_ascii=False)
    t, err = _ask(cfg, "research_model", RESEARCH_SYSTEM, user, _model_main(cfg), 2000)
    if not t:
        return f"failed: {err}"
    telegram_send(cfg, t)
    st = _read(STATE, {})
    st["research_week"] = week
    _write(STATE, st)
    return "research sent"


# ------------------------------------------------------------------ نقطة الربط مع run.py
SKIP = {"ictlog", "patterns", "mine"}

FAST = ("score", "breakout", "asia", "aws", "nyr", "alerts")
TIMING = {}


def _first(hooks):
    """System logs and their alerts go first: nothing slow sits between a signal and its message."""
    return sorted(hooks, key=lambda h: (h[0] not in FAST, FAST.index(h[0]) if h[0] in FAST else 0))


def fast_run(cfg: dict, data: dict) -> None:
    """Score, breakout, Asia, Aws and their alerts, straight after the candles arrive.

    Called from run_once before the news and strategy agents, which take ten seconds or more.
    after_run skips these hooks for the cycle once this has run."""
    import time
    import pandas as pd
    now = pd.Timestamp.now(tz="Asia/Baghdad")
    mods = {"score": "agents.score_log", "breakout": "agents.breakout_log",
            "asia": "agents.asia_log", "aws": "agents.aws_log", "nyr": "agents.nyr_log"}
    for name in FAST:
        try:
            if name == "alerts":
                r = __import__("agents.entry_alert", fromlist=["check"]).check(cfg, data or {}, now)
            else:
                r = __import__(mods[name], fromlist=["update"]).update(data or {}, now)
            if "sent" in str(r):
                print(f"[{now:%H:%M}] {name}: {r}", flush=True)
        except Exception as ex:
            print(f"[{now:%H:%M}] {name} error: {type(ex).__name__}: {ex}", flush=True)
    TIMING["alerts"] = time.time()
    TIMING["fast_done"] = True


def after_run(cfg: dict, out: dict, now: pd.Timestamp) -> list[str]:
    """تُستدعى بعد كل تحليل (السوق مفتوح). كل جزء مستقل: خطأ واحد لا يوقف الباقي."""
    log = []
    TIMING["start"] = __import__("time").time()
    TIMING["skip_fast"] = TIMING.pop("fast_done", False)
    for name, fn in _first((("journal", lambda: f"{journal_update(out)} setups"),
                     ("sessions", lambda: __import__("agents.session_watch", fromlist=["run"]).run(
                         cfg, (out.get("data") or {}).get("entry"), now)),
                     ("breaker", lambda: __import__("agents.breaker", fromlist=["run"]).run(
                         cfg, (out.get("data") or {}).get("entry"), now)),
                     ("outcomes", lambda: __import__("agents.outcomes", fromlist=["update"]).update(
                         (out.get("data") or {}).get("entry"), cfg)),
                     ("setups", lambda: __import__("agents.setup_log", fromlist=["update"]).update(
                         (out.get("data") or {}).get("entry"))),
                     ("scenarios", lambda: __import__("agents.scenarios", fromlist=["update"]).update(
                         (out.get("data") or {}).get("entry"))),
                     ("score", lambda: __import__("agents.score_log", fromlist=["update"]).update(
                         out.get("data") or {}, now)),
                     ("breakout", lambda: __import__("agents.breakout_log", fromlist=["update"]).update(
                         out.get("data") or {}, now)),
                     ("ictlog", lambda: __import__("agents.ict_log", fromlist=["update"]).update(
                         (out.get("data") or {}).get("entry"), 15, 45)),
                     ("asia", lambda: __import__("agents.asia_log", fromlist=["update"]).update(
                         out.get("data") or {}, now)),
                     ("aws", lambda: __import__("agents.aws_log", fromlist=["update"]).update(
                         out.get("data") or {}, now)),
                     ("nyr", lambda: __import__("agents.nyr_log", fromlist=["update"]).update(
                         out.get("data") or {}, now)),
                     ("alerts", lambda: __import__("agents.entry_alert", fromlist=["check"]).check(
                         cfg, out.get("data") or {}, now)),
                     ("live", lambda: __import__("agents.live_watch", fromlist=["build"]).build(cfg, out, now)),
                     ("bias", lambda: __import__("core.daily_bias", fromlist=["alert"]).alert(
                         cfg, out.get("data") or {}, now)),
                     ("patterns", lambda: __import__("agents.pattern_miner", fromlist=["scan"]).scan(
                         cfg, (out.get("data") or {}).get("entry"), now)),
                     ("news", lambda: news_watch(cfg, now, (out.get("news") or {}).get("headlines"))),
                     ("evening", lambda: evening_report(cfg, now, (out.get("data") or {}).get("entry"))),
                     ("dashboard", lambda: str(__import__("agents.dashboard", fromlist=["build"]).build(cfg))))):
        if name in SKIP or (TIMING.get('skip_fast') and name in FAST):
            continue
        try:
            log.append(f"{name}: {fn()}")
            if name == "alerts":
                TIMING["alerts"] = __import__("time").time()
        except Exception as ex:
            log.append(f"{name} error: {type(ex).__name__}: {ex}")
    return log


def when_closed(cfg: dict, now: pd.Timestamp) -> list[str]:
    """تُستدعى والسوق مسكّر (عطلة الأسبوع)."""
    out = []
    for name, fn in (("coach", weekly_coach), ("research", weekly_research),
                     ("mine", lambda c, n: __import__("agents.pattern_miner", fromlist=["weekly_mine"]).weekly_mine(c, n)),
                     ("zones", lambda c, n: __import__("agents.zone_study", fromlist=["weekly"]).weekly(c, n)),
                     ("stats", lambda c, n: __import__("agents.outcomes", fromlist=["weekly"]).weekly(c, n)),
                     ("dashboard", lambda c, n: str(__import__("agents.dashboard", fromlist=["build"]).build(c)))):
        if name in SKIP or (TIMING.get('skip_fast') and name in FAST):
            continue
        try:
            out.append(f"{name}: {fn(cfg, now)}")
        except Exception as ex:
            out.append(f"{name} error: {type(ex).__name__}: {ex}")
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from run import load_cfg
    cfg = load_cfg("config.yaml")
    now = pd.Timestamp.now(tz=BAGHDAD)
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "news":
        print(news_watch(cfg, now, force=True))
    elif what == "evening":
        print(evening_report(cfg, now, force=True))
    elif what == "coach":
        print(weekly_coach(cfg, now, force=True))
    elif what == "research":
        print(weekly_research(cfg, now, force=True))
    else:
        print(__doc__)
