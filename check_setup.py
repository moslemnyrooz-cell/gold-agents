"""
فحص الإعداد — شغّله بعد وضع المفاتيح، وبعد نقل المشروع لأي جهاز أو سيرفر جديد:

    python check_setup.py

(الرسائل بالإنجليزي لأن نافذة ويندوز السوداء تعرض العربي بشكل مقلوب)
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OK, BAD = "✅", "❌"
results = []


def check(name, fn):
    try:
        results.append((OK, name, fn() or ""))
    except Exception as ex:
        results.append((BAD, name, str(ex) or type(ex).__name__))


def libs():
    import flask, matplotlib, numpy, pandas, requests, yaml  # noqa: F401
    return f"Python {sys.version.split()[0]}"


def main():
    check("Libraries", libs)
    import yaml
    p = ROOT / "config.yaml"
    if not p.exists():
        print(f"{BAD} config.yaml not found — copy config.example.yaml to config.yaml")
        return
    cfg = yaml.safe_load(p.read_text(encoding="utf-8"))

    def td():
        from core.data import fetch_twelvedata
        key = str(cfg["data"].get("twelvedata_api_key", "")).strip()
        if key.startswith("PUT_"):
            raise RuntimeError("Twelve Data key not set in config.yaml")
        if not key.isascii() or not key.isalnum():
            raise RuntimeError("The key has extra characters (spaces/Arabic letters). Paste ONLY the key, "
                               f"it should be {len(key.encode('ascii', 'ignore'))} English letters/numbers")
        import pandas as pd
        from core.sessions import is_market_closed
        df = fetch_twelvedata(cfg["data"]["symbol"], "M15", 400, key)  # 400 = يكفي لتجاوز عطلة نهاية الأسبوع
        closed = " (market closed now - weekend)" if is_market_closed(pd.Timestamp.now(tz="UTC")) else ""
        return f"key OK - last candle {df.index[-1]:%Y-%m-%d %H:%M} Baghdad, price {df.close.iloc[-1]:.2f}{closed}"
    check("Twelve Data (prices)", td)

    def cal():
        from core.news import economic_calendar
        return f"{len(economic_calendar())} important USD events this week"
    check("Economic calendar (news)", cal)

    def tg():
        from core.notify import telegram_send
        t = cfg.get("telegram", {})
        if str(t.get("bot_token", "")).startswith("PUT_") or str(t.get("chat_id", "")).startswith("PUT_"):
            raise RuntimeError("bot_token / chat_id not set in config.yaml")
        if not telegram_send(cfg, "✅ رسالة تجربة من فريق إيجنتز الذهب — الربط يعمل."):
            raise RuntimeError("send failed — check the token and press Start in your bot")
        return "test message sent — check Telegram"
    check("Telegram", tg)

    if cfg["data"]["source"] == "mt5":
        def mt5c():
            from core.data import fetch_mt5, mt5_tick
            df = fetch_mt5(cfg["data"]["mt5_symbol"], "M15", 5, cfg["data"].get("mt5_server_utc_offset", "auto"))
            t = mt5_tick(cfg["data"]["mt5_symbol"])
            return f"last candle {df.index[-1]:%Y-%m-%d %H:%M} Baghdad, spread {t['spread'] if t else '?'}"
        check("MetaTrader 5", mt5c)

    if cfg.get("llm", {}).get("enabled"):
        def cl():
            from core.llm import ask_claude
            r = ask_claude(cfg, "Answer with one word", "Say: works", 20)
            if not r or r.startswith("[خطأ"):
                raise RuntimeError("Claude API key problem")
            return r
        check("Claude API", cl)

    print()
    for icon, name, msg in results:
        print(f"{icon} {name}: {msg}")
    print()
    if any(r[0] == BAD for r in results):
        print("Fix the items marked ❌ then run check_setup.bat again.")
    else:
        print("ALL GOOD — double-click start_agents.bat to start the agents.")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
