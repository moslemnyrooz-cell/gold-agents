"""
💬 إيجنت الأسئلة: الأعضاء يكتبون سؤال بالبوت، وClaude يجاوب باللهجة العراقية على آخر تحليل.

- يجاوب فقط الأشخاص الموجودين في telegram.chat_id (البوت يبقى خاص).
- حد أسئلة يومي لكل شخص (llm.chat_daily_limit) حتى ما ينصرف الرصيد.
- أوامر: /start /help  ·  /status آخر تحليل  ·  /plan خطة اليوم
- الأشخاص الغرباء اللي يدخلون على البوت ينحفظون في reports/unknown_users.json (بدون رد).

يشتغل كخيط (thread) داخل run.py --loop. تجربة منفصلة:  python -m agents.chat_bot
"""
from __future__ import annotations

import copy
import json
import sys
import threading
import time
from pathlib import Path

import pandas as pd
import requests

from agents.session_watch import levels_text
from agents.bias import load as load_bias, text_for_ai
from agents.breaker import active_text
from core import llm
from core.notify import telegram_send
from core.sessions import BAGHDAD

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
USAGE = REPORTS / "chat_usage.json"
UNKNOWN = REPORTS / "unknown_users.json"
STATUS_USAGE = REPORTS / "status_usage.json"
STATUS_LOCK = threading.Lock()

KB = json.loads('{"keyboard": [[{"text": "\\u062a\\u062d\\u0644\\u064a\\u0644 \\u0627\\u0644\\u0622\\u0646"}], [{"text": "\\u0646\\u0637\\u0627\\u0642 \\u0622\\u0633\\u064a\\u0627"}, {"text": "\\u0627\\u0644\\u0645\\u0624\\u0634\\u0631\\u0627\\u062a"}], [{"text": "\\u0627\\u0644\\u0627\\u062e\\u062a\\u0631\\u0627\\u0642"}, {"text": "\\u0646\\u0638\\u0627\\u0645 \\u0623\\u0648\\u0633"}], [{"text": "\\u0627\\u0644\\u0646\\u062a\\u0627\\u0626\\u062c"}, {"text": "\\u0633\\u064a\\u0627\\u0642 \\u0627\\u0644\\u0633\\u0648\\u0642"}], [{"text": "\\u0646\\u0638\\u0627\\u0645 \\u0646\\u0637\\u0627\\u0642 \\u0646\\u064a\\u0648\\u064a\\u0648\\u0631\\u0643"}]], "resize_keyboard": true, "is_persistent": true}')
BTN = json.loads('{"\\u062a\\u062d\\u0644\\u064a\\u0644 \\u0627\\u0644\\u0622\\u0646": "/status", "\\u0646\\u0637\\u0627\\u0642 \\u0622\\u0633\\u064a\\u0627": "/asia", "\\u0627\\u0644\\u0645\\u0624\\u0634\\u0631\\u0627\\u062a": "/score", "\\u0627\\u0644\\u0627\\u062e\\u062a\\u0631\\u0627\\u0642": "/breakout", "\\u0627\\u0644\\u0646\\u062a\\u0627\\u0626\\u062c": "/stats", "\\u0633\\u064a\\u0627\\u0642 \\u0627\\u0644\\u0633\\u0648\\u0642": "/context", "\\u0646\\u0638\\u0627\\u0645 \\u0623\\u0648\\u0633": "/aws", "\\u0646\\u0638\\u0627\\u0645 \\u0646\\u0637\\u0627\\u0642 \\u0646\\u064a\\u0648\\u064a\\u0648\\u0631\\u0643": "/nyr"}')

HELP = """بوت تحليل الذهب (XAUUSD)

🔔 يوصلك تلقائياً بدون ما تطلب:
⏳ اقتراب — السعر قرّب من مستوى مهم. راقب فقط.
🔔 توصية دخول — الاتجاه، الدخول، الوقف، الهدف، واللوت.
📊 نتيجة — عند إغلاق الصفقة: ربح أو خسارة وبكم.

ومع كل توصية دخول يجي وسم:
✅ مع اتجاه 200 يوم  |  ⚠️ ضد اتجاه 200 يوم

الأوامر:
/status — تحليل جديد لحظة الطلب
/asia — نظام نطاق آسيا
/score — نظام المؤشرات (شراء 65 فأكثر، بيع 35 فأقل)
/breakout — نظام اختراق 55 شمعة
/aws — نظام أوس: كسر قوي لمستوى ثم إعادة اختبار
/nyr — نطاق نيويورك: كسر نطاق جلسة نيويورك للبارحة باتجاه اليومي
/stats — نتائج التوصيات (آخر 7 أيام)
/context — سياق السوق من Claude مع بحث بالأخبار (يحتاج حوالي 40 ثانية)
/help — هذه الرسالة

التحليل آلي وليس نصيحة مالية. النظام تحت القياس — ديمو فقط، والقرار والمسؤولية عليك."""

SYSTEM = """أنت مساعد تداول ذهب (XAUUSD) داخل بوت تيليجرام، تجاوب أعضاء مبتدئين يتعلمون على حساب ديمو.
تستلم: آخر تحليل من البوت (أرقام دقيقة)، خطة اليوم، آخر تقرير مسا، وقواعد المستخدم المعتمدة (CISD على 5 دقائق بعد منطقة اهتمام، OTE، الماكرو، الجلسات، Judas، البريكر، اتجاه اليوم). نموذج الـ 7 خطوات القديم مؤرشف ولا تقترحه.

قواعد:
- اكتب بالعربية الفصحى المبسطة حصرًا، بجمل قصيرة ومباشرة، بلا حشو ولا مقدمات ولا تكرار ولا إيموجي. اذكر الزبدة فقط.
- 5 أسطر كحد أقصى.
- لا تخترع أسعار أو مستويات أو أخبار. استخدم بس الأرقام الموجودة، واذكر وقت آخر تحليل إذا سأل عن السعر.
- إذا ما عندك المعلومة قل بصراحة.
- لا تعطي أوامر شراء/بيع مباشرة، ولا تضمن ربح، ولا نسب نجاح. ذكّر إن القرار إله وإن البوت مو نصيحة مالية عند الحاجة.
- إذا السؤال مو عن التداول أو الذهب، جاوب باختصار ولطف ورجّعه للموضوع."""


def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _txt(p: Path, n: int) -> str:
    try:
        return p.read_text(encoding="utf-8")[:n]
    except Exception:
        return ""


def allowed_ids(cfg: dict) -> set[str]:
    chat = cfg.get("telegram", {}).get("chat_id")
    items = chat if isinstance(chat, list) else str(chat).split(",")
    return {str(c).strip() for c in items if str(c).strip()}


class ChatBot:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        tg = cfg.get("telegram", {})
        self.base = f"https://api.telegram.org/bot{str(tg.get('bot_token')).strip()}"
        self.offset = None
        self.history: dict[str, list[dict]] = {}

    # --------------------------------------------------------------- تيليجرام
    def _api(self, method: str, _t: int = 30, **params):
        r = requests.post(f"{self.base}/{method}", data=params, timeout=_t)
        return r.json()

    def reply(self, cid: str, text: str, img: str | None = None) -> None:
        c = copy.deepcopy(self.cfg)
        c["telegram"]["chat_id"] = cid
        c["telegram"]["force"]=True
        telegram_send(c, text, img)

    def setup(self) -> None:
        """أوامر البوت بالقائمة + نتجاهل الرسائل القديمة اللي وصلت قبل التشغيل."""
        try:
            cmds = [{"command": "status", "description": "تحليل الذهب الآن"},
                    {"command": "stats", "description": "نتائج توصيات البوت"},
                    {"command": "plan", "description": "خطة اليوم"},
                    {"command": "patterns", "description": "النماذج المكتشفة من تاريخ الذهب"},
                    {"command": "setups", "description": "سجل الفرص ونتائجها"},
                    {"command": "score", "description": "السجل الصامت: المؤشرات، الاختراق، ICT، كسر آسيا"},
                    {"command": "help", "description": "شلون أستخدم البوت"}]
            self._api("setMyCommands", commands=json.dumps(cmds, ensure_ascii=False))
            old = self._api("getUpdates", _t=20, offset=-1).get("result", [])
            if old:
                self.offset = old[-1]["update_id"] + 1
        except requests.RequestException:
            pass

    # --------------------------------------------------------------- الحدود
    def _quota_ok(self, cid: str) -> bool:
        day = pd.Timestamp.now(tz=BAGHDAD).strftime("%Y-%m-%d")
        u = _read(USAGE, {})
        if u.get("day") != day:
            u = {"day": day, "counts": {}}
        n = u["counts"].get(cid, 0)
        if n >= int(self.cfg.get("llm", {}).get("chat_daily_limit", 15)):
            return False
        u["counts"][cid] = n + 1
        _write(USAGE, u)
        return True

    # --------------------------------------------------------------- /status: تحليل لحظة الطلب
    def status(self, cid: str) -> tuple:
        """يرجع (النص، مسار صورة الشارت أو None)."""
        last = REPORTS / "latest.png"
        t = self._status(cid)
        if isinstance(t, tuple):
            return t
        return t, (str(last) if last.exists() else None)

    def _status(self, cid: str):
        """تحليل كامل جديد وقت الضغط (بدون إرسال للجميع وبدون ذكاء اصطناعي). حدود حتى رصيد البيانات ما يخلص:
        إذا آخر تحليل عمره أقل من 3 دقائق نرجعه نفسه · 15 طلب باليوم لكل شخص · 40 للكل."""
        from core.sessions import is_market_closed
        from core.timefmt import hm
        latest = REPORTS / "latest.txt"
        old = _txt(latest, 3600)
        now = pd.Timestamp.now(tz=BAGHDAD)
        age = (time.time() - latest.stat().st_mtime) / 60 if latest.exists() else 1e9
        if is_market_closed(now):
            return "السوق مغلق الآن (عطلة نهاية الأسبوع). هذا آخر تحليل:\n\n" + (old or "لا يوجد تحليل بعد.")
        if age < 3 and old:
            return f"تحليل قبل {max(1, int(age))} دقيقة (لم يتغير شيء يُذكر منذها):\n\n" + old
        day = f"{now:%Y-%m-%d}"
        u = _read(STATUS_USAGE, {})
        if u.get("day") != day:
            u = {"day": day, "all": 0, "by": {}}
        if u["all"] >= 40 or u["by"].get(cid, 0) >= 15:
            return (f"وصلنا حد التحليل اللحظي لهذا اليوم (حفاظاً على رصيد البيانات). هذا آخر تحليل (قبل {int(age)} دقيقة):\n\n"
                    + (old or "لا يوجد تحليل بعد."))
        try:
            self._api("sendChatAction", _t=10, chat_id=cid, action="typing")
        except Exception:
            pass
        with STATUS_LOCK:
            try:
                from agents.simple_report import format_simple
                from agents.team import Orchestrator
                if getattr(self, "_orch", None) is None:
                    self._orch = Orchestrator(self.cfg)
                o, cfg, used, px = self._orch, self.cfg, 1, None
                data = o.data_agent.run(cfg)
                if cfg["data"].get("source") == "twelvedata":
                    try:                       # السعر الحالي من الشمعة اللي بعدها ما سكّرت
                        from core.data import fetch_twelvedata
                        px = float(fetch_twelvedata(cfg["data"]["symbol"], "M1", 2,
                                                    str(cfg["data"]["twelvedata_api_key"]).strip()).close.iloc[-1])
                        data["price"] = px
                        used += 1
                    except Exception:
                        px = None
                now = pd.Timestamp.now(tz=BAGHDAD)
                news_out = o.news_agent.run(cfg, now)
                results = o.strategy_agent.run(cfg, data, news_out, now)
                try:
                    from agents.bias import compute as compute_bias
                    for r in results:
                        r["context"]["bias"] = compute_bias(data, px or r["context"]["price"], now)
                except Exception:
                    pass
                gates = o.risk_agent.run(cfg, now, news_out, data)
                text = format_simple(cfg, now, results, news_out, gates, None, data)
                try:
                    from agents.pattern_miner import _count_credits
                    _count_credits(used)
                except Exception:
                    pass
                u["all"] += 1
                u["by"][cid] = u["by"].get(cid, 0) + 1
                _write(STATUS_USAGE, u)
                head = f"⏱ تحليل لحظي — الساعة {hm(now)}" + (f" · السعر الآن {px:.2f}" if px else "")
                img = None
                try:       # صورة الشارت بنفس مستويات التنبيهات
                    from agents.snap import _levels
                    from core.chart import alert_chart
                    img = alert_chart(data["entry"], str(REPORTS / "status.png"),
                                      float(px or data["entry"].close.iloc[-1]), _levels(), None)
                except Exception:
                    img = None
                return (head + "\n(التحليل مبني على الشموع المغلقة، والسعر أعلاه هو السعر الحالي)\n\n" + text,
                        str(img) if img else None)
            except Exception as ex:
                return (f"تعذّر التحليل اللحظي الآن ({type(ex).__name__}). هذا آخر تحليل (قبل {int(age)} دقيقة):\n\n"
                        + (old or "لا يوجد تحليل بعد."))

    # --------------------------------------------------------------- الأسئلة
    def context(self) -> str:
        day = pd.Timestamp.now(tz=BAGHDAD).strftime("%Y-%m-%d")
        reviews = sorted((REPORTS / "reviews").glob("20*.txt")) if (REPORTS / "reviews").exists() else []
        latest = REPORTS / "latest_full.txt"
        when = (pd.Timestamp(latest.stat().st_mtime, unit="s", tz="UTC").tz_convert(BAGHDAD).strftime("%a %H:%M")
                if latest.exists() else "غير معروف")
        return (f"## الوقت الآن (بغداد): {pd.Timestamp.now(tz=BAGHDAD):%a %Y-%m-%d %H:%M}\n"
                f"## آخر تحليل (تحدّث {when})\n{_txt(latest, 6000) or 'ماكو تحليل بعد'}\n\n"
                f"## خطة اليوم\n{_txt(REPORTS / 'plans' / f'{day}.txt', 2000) or _txt(REPORTS / 'plans' / f'{day}_night.txt', 2000) or 'ماكو خطة اليوم بعد'}\n\n"
                f"## قمم وقيعان الجلسات (CBDR 02-08، آسيا 09-12، لندن 14-17، نيويورك 17-19 بغداد)\n{levels_text() or 'ماكو بعد'}\n\n"
                f"## الاتجاه العام (أسبوع/يوم)\n{text_for_ai(load_bias()) or 'ماكو بعد'}\n\n"
                f"## البريكر بلوكات النشطة\n{active_text() or 'ماكو'}\n\n"
                f"## آخر تقرير مسا\n{_txt(reviews[-1], 1500) if reviews else 'ماكو'}\n\n"
                f"## الاستراتيجية\n{_txt(ROOT / 'strategies' / 'user_rules.md', 6000)}")

    def answer(self, cid: str, question: str) -> str:
        c = copy.deepcopy(self.cfg)
        c.setdefault("llm", {})["model"] = self.cfg.get("llm", {}).get("chat_model", "claude-sonnet-5-5")
        hist = self.history.get(cid, [])[-6:]
        t = llm.ask_claude(c, SYSTEM + "\n\n" + self.context(), question, 1500, history=hist)
        if not t or t.startswith("[خطأ"):
            return "😕 صار خلل بسيط، جرّب بعد دقيقة."
        self.history[cid] = (hist + [{"role": "user", "content": question},
                                     {"role": "assistant", "content": t}])[-6:]
        return t

    def handle(self, msg: dict) -> None:
        chat = msg.get("chat", {})
        cid = str(chat.get("id"))
        text = (msg.get("text") or "").strip()
        if cid not in allowed_ids(self.cfg):  # شخص غريب: نحفظه بس، بدون رد
            u = _read(UNKNOWN, {})
            u[cid] = {"name": " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x),
                      "username": chat.get("username"), "last_text": text[:50],
                      "time": f"{pd.Timestamp.now(tz=BAGHDAD):%Y-%m-%d %H:%M}"}
            _write(UNKNOWN, u)
            return
        if not text:
            return
        text = BTN.get(text, text)
        cmd = text.split()[0].split("@")[0].lower()
        if cmd in ("/start", "/help"):
            self._api("sendMessage", chat_id=cid, text=HELP, reply_markup=json.dumps(KB))
        elif cmd == "/status":
            self.reply(cid, *self.status(cid))
        elif cmd == "/stats":
            from agents.outcomes import stats_text
            self.reply(cid, stats_text(7))
        elif cmd == "/setups":
            from agents.setup_log import summary_text as setups_text
            self.reply(cid, setups_text(30)[:3800])
        elif cmd == "/asia":
            from agents.asia_log import summary_text as _t
            self.reply(cid, _t()[:3900])
        elif cmd == "/score":
            from agents.score_log import summary_text as _t
            self.reply(cid, _t()[:3900])
        elif cmd == "/breakout":
            from agents.breakout_log import summary_text as _t
            self.reply(cid, _t()[:3900])
        elif cmd == "/aws":
            from agents.aws_log import summary_text as _t
            self.reply(cid, _t()[:3900])
        elif cmd == "/nyr":
            from agents.nyr_log import summary_text as _t
            self.reply(cid, _t()[:3900])
        elif cmd == "/context":
            from agents.market_context import context_text
            self.reply(cid, '⏳ جاري البحث')
            self.reply(cid, context_text(self.cfg)[:3900])
        elif cmd == "/plan":
            day = pd.Timestamp.now(tz=BAGHDAD).strftime("%Y-%m-%d")
            self.reply(cid, _txt(REPORTS / "plans" / f"{day}.txt", 3800) or _txt(REPORTS / "plans" / f"{day}_night.txt", 3800)
                       or "لا توجد خطة بعد؛ خطة الليل الساعة 2:00 والنهائية الساعة 9:00 في أيام التداول.")
        elif not self.cfg.get("llm", {}).get("chat_questions", False):
            self.reply(cid, "الأسئلة متوقفة حاليًا. استخدم /plan للخطة أو /status لآخر تحليل.")
        elif not self._quota_ok(cid):
            self.reply(cid, "انتهى حد الأسئلة لهذا اليوم.")
        else:
            try:
                self._api("sendChatAction", _t=10, chat_id=cid, action="typing")
            except requests.RequestException:
                pass
            self.reply(cid, self.answer(cid, text[:1500]))

    def loop(self) -> None:
        self.setup()
        while True:
            try:
                params = {"timeout": 50, "allowed_updates": json.dumps(["message"])}
                if self.offset:
                    params["offset"] = self.offset
                res = self._api("getUpdates", _t=60, **params)
                if not res.get("ok", True) or res.get("result") is None:
                    time.sleep(10)          # 409 (نسخة ثانية شغالة) أو توكن غلط: لا نعيد بسرعة
                    continue
                for u in res.get("result", []):
                    self.offset = u["update_id"] + 1
                    if u.get("message"):
                        try:
                            self.handle(u["message"])
                        except Exception as ex:
                            print(f"chat error: {type(ex).__name__}: {ex}", flush=True)
            except Exception as ex:  # انقطاع نت مؤقت
                print(f"chat poll error: {type(ex).__name__}", flush=True)
                time.sleep(10)


def start_thread(cfg: dict) -> threading.Thread | None:
    if not cfg.get("llm", {}).get("chat_bot"):
        return None
    t = threading.Thread(target=ChatBot(cfg).loop, daemon=True, name="chat_bot")
    t.start()
    print("Chat bot: commands on Telegram (questions " + ("on" if cfg.get("llm", {}).get("chat_questions") else "off") + ")", flush=True)
    return t


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from run import load_cfg
    ChatBot(load_cfg("config.yaml")).loop()
