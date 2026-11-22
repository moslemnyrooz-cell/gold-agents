"""رسالة تيليجرام المبسطة: قصيرة وبكلمات سهلة. (التفاصيل الكاملة تبقى في reports/latest_full.txt)"""
from __future__ import annotations

from core.timefmt import hm as _hm

NEWS_AR = [("Non-Farm", "الوظائف الأمريكية (NFP)"), ("CPI", "التضخم الأمريكي (CPI)"),
           ("Federal Funds", "قرار الفائدة الأمريكية"), ("FOMC", "اجتماع الفيدرالي"),
           ("Powell", "خطاب رئيس الفيدرالي"), ("Fed Chair", "خطاب رئيس الفيدرالي"),
           ("Unemployment", "نسبة البطالة"), ("Average Hourly", "الأجور الأمريكية"),
           ("PCE", "تضخم PCE"), ("GDP", "النمو الاقتصادي (GDP)"), ("PPI", "أسعار المنتجين"),
           ("Retail Sales", "مبيعات التجزئة"), ("ISM", "مؤشر ISM"), ("Jobless", "طلبات إعانة البطالة"),
           ("JOLTS", "الوظائف الشاغرة")]
DAYS_AR = {"Mon": "الاثنين", "Tue": "الثلاثاء", "Wed": "الأربعاء", "Thu": "الخميس",
           "Fri": "الجمعة", "Sat": "السبت", "Sun": "الأحد"}


def _bar_delta(cfg):
    import pandas as pd
    tf = (cfg.get("timeframes") or {}).get("entry", "M15")
    return pd.Timedelta(minutes={"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60}.get(tf, 15))


def mt5_time(cfg, t) -> str:
    """وقت منصة MT5 (توقيت السيرفر): MetaQuotes-Demo = بغداد ناقص ساعة بالشتاء. يتعدل من config."""
    import pandas as pd
    d = cfg.get("data") or {}
    if "mt5_display_offset_hours" in d:                       # إذا محدد يدوياً
        return f"{_hm(t + pd.Timedelta(hours=float(d['mt5_display_offset_hours'])))}"
    # MetaQuotes = توقيت أوروبا الشرقية: بغداد −1 بالشتاء، ونفس بغداد بالصيف
    return f"{_hm(pd.Timestamp(t).tz_convert(d.get('mt5_display_tz', 'Europe/Athens')))}"


def _news_ar(title: str) -> str:
    return next((ar for k, ar in NEWS_AR if k.lower() in title.lower()), title)


def _best(zones, side):
    z = [x for x in zones if x["side"] == side]
    return max(z, key=lambda x: (x["score"], -x["distance"])) if z else None


def format_simple(cfg, now, results, news_out, gates, analyst_text=None, data=None) -> str:
    """رسالة مختصرة بالفصحى: الخلاصة أولًا، ثم الاتجاه، ثم أهم مستويين، ثم الخبر المهم."""
    r = results[0]
    c = r["context"]
    t = c["last_candle"] + _bar_delta(cfg)       # وقت إغلاق الشمعة = وقت التحليل الفعلي
    L = [f"الذهب {c['price']} — {DAYS_AR.get(t.strftime('%a'), '')} {_hm(t)} بغداد ({mt5_time(cfg, t)} على MT5)"]

    live = r["live_setups"]
    ms = int((cfg.get("signals") or {}).get("min_score", 5))   # توصية دخول من 5/7 فما فوق (الخطوة 7 إلزامية)
    ready = sorted([s for s in live if s["status"] == "waiting_entry" and s["score"] >= ms
                    and __import__("core.risk", fromlist=["entry_ok"]).entry_ok(s, float((cfg.get("signals") or {}).get("max_sl", 15)))], key=lambda s: -s["score"])
    waiting = [s for s in live if s["status"] == "waiting_confirmation" and s["score"] >= 4]
    if not (cfg.get("strategy") or {}).get("legacy_7step", False):
        ready, waiting = [], []   # نموذج الـ 7 خطوات مؤرشف — التوصيات الآن من نموذج CISD فقط
    blocks = [g for g in gates if g.get("block")]
    up, down = _best(r["watch_zones"], "high"), _best(r["watch_zones"], "low")

    # الخلاصة: جملة واحدة تقول ماذا نفعل الآن
    if blocks:
        summary = f"لا تداول الآن: {blocks[0]['why']}"
    elif ready:
        s = ready[0]
        p = s["plan"]
        summary = (f"توجد فرصة {s['side_ar']} (تحققت {s['score']} من 7 شروط). "
                   f"الدخول {p['entry']}، وقف الخسارة {p['sl']}، الهدف {p['targets'][0]['price']}، "
                   f"الحجم {p['size']['lot']} لوت.")
    elif waiting:
        s = waiting[0]
        d = "هابطة" if s["side"] == "sell" else "صاعدة"
        summary = (f"السعر ضرب أوامر الوقف عند {s['sweep']['level']} (سحب سيولة). ننتظر شمعة {d} قوية "
                   f"تؤكد الحركة، ولا دخول قبلها.")
    else:
        near = min([z for z in (up, down) if z], key=lambda z: z["distance"], default=None)
        if near:
            act = "بيع" if near["side"] == "high" else "شراء"
            summary = (f"لا توجد فرصة الآن. نراقب {near['level']}: إذا تجاوزه السعر ثم عاد بقوة "
                       f"فقد تظهر فرصة {act}.")
        else:
            summary = "لا توجد فرصة الآن. انتظر."
    L.append(f"الخلاصة: {summary}")

    b = c.get("bias")
    if b:
        ar = {"bull": "صاعد مؤكد", "bear": "هابط مؤكد", "range": "غير محسوم"}
        note = {"قوي": "متوافق", "ضعيف": "متعارض", "متوسط": "غير محسوم"}.get(b.get("strength"), "")
        L.append(f"الاتجاه حسب قواعدك: الأسبوع {ar[b['week']['bias']]}، اليوم {ar[b['day']['bias']]}"
                 + ".")

    lv = []
    if up:
        lv.append(f"- فوق السعر: {up['level']} ← قد يرتد منه نزولاً (بيع)" + ("" if up["trend_aligned"] else "، لكنه عكس الاتجاه"))
    if down:
        lv.append(f"- تحت السعر: {down['level']} ← قد يرتد منه صعوداً (شراء)" + ("" if down["trend_aligned"] else "، لكنه عكس الاتجاه"))
    if lv:
        L.append("أهم المستويات:")
        L += lv

    high = [e for e in news_out.get("upcoming", []) if e["impact"] == "High"]
    if high:
        e = high[0]
        L.append(f"خبر مهم: {DAYS_AR.get(e['time'].strftime('%a'), '')} {_hm(e['time'])} — {_news_ar(e['title'])} (الأخبار تحرك السعر بعنف، فلا تتداول قبله وبعده بنصف ساعة)")
    if data:
        try:
            from core.rules_report import section
            sec = section(data, now)
            if sec:
                L.append(sec)
        except Exception:
            pass
    if analyst_text:
        L.append(analyst_text.strip())
    return "\n".join(L)
