"""
تشغيل فريق الإيجنتز.

  python run.py --once                 تحليل واحد الآن (للتجربة)
  python run.py --demo                 تحليل على بيانات حقيقية محفوظة (بدون أي مفاتيح)
  python run.py --loop                 يحلل تلقائيًا بعد إغلاق كل شمعة (كل 15 دقيقة)
  python run.py --loop --serve         + يستقبل تنبيهات TradingView (webhook) بنفس الوقت
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import pandas as pd
import yaml

from agents.team import Orchestrator
from core.sessions import BAGHDAD, is_market_closed, session_of

ROOT = Path(__file__).resolve().parent


def load_cfg(path: str) -> dict:
    p = ROOT / path
    if not p.exists():
        sys.exit(f"لم أجد {path}. انسخ config.example.yaml باسم config.yaml وعدّل القيم.")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def demo_cfg() -> dict:
    cfg = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    cfg["data"]["source"] = "csv"
    cfg["timeframes"] = {"entry": "H1", "trend": "H4", "trend_delta": "4h"}
    cfg["news"]["enabled"] = False
    cfg["llm"]["enabled"] = False
    return cfg


def print_result(out: dict):
    print("\n".join(out["log"]))
    print("=" * 70)
    print(out["text"])
    print("=" * 70)
    print(f"التقرير: {out['report']}\nالصورة: {out['image']}")


def loop(orch: Orchestrator, cfg: dict):
    every = cfg.get("schedule", {}).get("every_minutes", 15)
    only_kz = cfg.get("schedule", {}).get("only_killzones", False)
    print(f"Agents running: analysis every {every} min after each candle close. Keep this window open "
          f"(Ctrl+C to stop). Reports go to Telegram.", flush=True)
    try:  # لوحة النتائج (صفحة ويب برابط سري)
        from agents.dashboard import start_server
        start_server(cfg)
    except Exception as ex:
        print(f"dashboard error: {type(ex).__name__}: {ex}", flush=True)
    try:  # إيجنت الأسئلة: يجاوب الأعضاء بالتلكرام (خيط منفصل)
        from agents.chat_bot import start_thread
        start_thread(cfg)
    except Exception as ex:
        print(f"chat bot error: {type(ex).__name__}: {ex}", flush=True)
    try:  # المراقبة اللحظية: تنبيه قبل وأثناء لمس المستويات بدون انتظار إغلاق الشمعة
        from agents.live_watch import start_thread as start_live
        start_live(cfg)
    except Exception as ex:
        print(f"live watch error: {type(ex).__name__}: {ex}", flush=True)
    while True:
        now = pd.Timestamp.now(tz=BAGHDAD)
        nxt = (now.floor(f"{every}min") + pd.Timedelta(minutes=every) + pd.Timedelta(seconds=DELAY))
        time.sleep(max(1, (nxt - now).total_seconds()))  # ننتظر 20 ثانية بعد الإغلاق حتى تكتمل البيانات
        if is_market_closed(pd.Timestamp.now(tz=BAGHDAD)):
            try:  # المدرب الأسبوعي يشتغل والسوق مسكّر (السبت)
                from agents.extras import when_closed
                for x in when_closed(cfg, pd.Timestamp.now(tz=BAGHDAD)):
                    if "sent" in x or "error" in x or "failed" in x:
                        print(f"[{pd.Timestamp.now(tz=BAGHDAD):%H:%M}] {x}", flush=True)
            except Exception as ex:
                print(f"extras error: {type(ex).__name__}: {ex}", flush=True)
            continue
        if only_kz and session_of(pd.Timestamp.now(tz=BAGHDAD)) == "other":
            continue
        try:
            out = orch.run_once("schedule")
            try:  # خطة اليوم (مرة يوميًا قبل لندن) — لا تؤثر على التحليل إذا فشلت
                from agents.daily_plan import maybe_send_plan
                plan = maybe_send_plan(cfg, out)
                if plan.startswith("plan sent") or plan.startswith("plan failed"):
                    print(f"[{pd.Timestamp.now(tz=BAGHDAD):%H:%M}] daily plan: {plan}", flush=True)
            except Exception as ex:
                print(f"daily plan error: {type(ex).__name__}: {ex}", flush=True)
            try:  # السجل + حارس الأخبار + تقرير المساء
                from agents.extras import after_run
                for x in after_run(cfg, out, pd.Timestamp.now(tz=BAGHDAD)):
                    if "sent" in x or "error" in x or "failed" in x:
                        print(f"[{pd.Timestamp.now(tz=BAGHDAD):%H:%M}] {x}", flush=True)
            except Exception as ex:
                print(f"extras error: {type(ex).__name__}: {ex}", flush=True)
            r = out["results"][0]
            # بالإنجليزي لأن نافذة ويندوز تعرض العربي مقلوبًا — التقرير العربي الكامل يصل تيليجرام
            print(f"[{pd.Timestamp.now(tz=BAGHDAD):%H:%M}] OK  price {r['context']['price']}  "
                  f"zones {len(r['watch_zones'])}  live setups {len(r['live_setups'])}  "
                  f"telegram {'sent' if out['telegram'] else 'no change'}" + _lag(nxt), flush=True)
        except Exception as ex:  # خطأ إنترنت مؤقت لا يوقف النظام
            print(f"[{pd.Timestamp.now(tz=BAGHDAD):%H:%M}] ERROR {type(ex).__name__}: {ex}", flush=True)


DELAY = 3           # seconds after the candle closes before a cycle starts


def _lag(nxt) -> str:
    """How long after the candle close the alerts went out, and how much of it was analysis."""
    try:
        from agents.extras import TIMING
        start = nxt.timestamp()
        return "  alerts +%.0fs (analysis %.0fs)" % (TIMING["alerts"] - start + DELAY, TIMING["start"] - start)
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--serve", action="store_true")
    a = ap.parse_args()
    cfg = demo_cfg() if a.demo else load_cfg(a.config)
    orch = Orchestrator(cfg)
    if a.demo or a.once:
        print_result(orch.run_once("manual"))
        return
    if a.serve:
        from webhook_server import create_app
        app = create_app(orch, cfg)
        w = cfg.get("webhook", {})
        threading.Thread(target=lambda: app.run(host=w.get("host", "0.0.0.0"), port=w.get("port", 8000)),
                         daemon=True).start()
        print(f"Webhook يستمع على المنفذ {w.get('port', 8000)} — المسار /tradingview")
    if a.loop:
        loop(orch, cfg)
    elif a.serve:
        while True:
            time.sleep(3600)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
