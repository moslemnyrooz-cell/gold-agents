"""
إيجنت الأخبار — مصدران:
1) التقويم الاقتصادي (ForexFactory feed المجاني): مواعيد الأخبار القوية (NFP, CPI, FOMC...)
   → يمنع الدخول قبل/بعد الخبر بـ 30 دقيقة (قاعدة ثابتة).
2) عناوين الأخبار (RSS من مواقع أخبار الذهب): تُرسل للذكاء الاصطناعي ليحدد هل تدعم الذهب أم تضغط عليه.

ملاحظة: روابط RSS تتغير أحيانًا من المواقع نفسها — عدّلها من config.yaml إذا توقف أحدها.
"""
from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import requests

from .sessions import BAGHDAD

FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE = Path(__file__).resolve().parent.parent / "reports" / ".cache"
UA = {"User-Agent": "gold-agents/1.0 (personal trading assistant)"}

# الكلمات التي تجعل الحدث مهمًا للذهب حتى لو كان تأثيره "Medium"
GOLD_KEYWORDS = ["Non-Farm", "NFP", "CPI", "PCE", "FOMC", "Federal Funds", "Fed Chair", "Powell",
                 "Unemployment", "Average Hourly", "GDP", "ISM", "Retail Sales", "PPI", "JOLTS",
                 "Jobless Claims", "Core"]


def _cached_get(url: str, ttl_sec: int, name: str) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / name
    if f.exists() and time.time() - f.stat().st_mtime < ttl_sec:
        return f.read_text(encoding="utf-8")
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
    except Exception:
        if f.exists() and time.time() - f.stat().st_mtime < 7 * 86400:   # نستعمل آخر نسخة محفوظة
            return f.read_text(encoding="utf-8")
        raise
    f.write_text(r.text, encoding="utf-8")
    return r.text


def economic_calendar(currencies=("USD",), min_impact=("High", "Medium"), ttl_sec=3600) -> list[dict]:
    """يرجع أحداث هذا الأسبوع بتوقيت بغداد. (الـ feed يُحدَّث كل ساعة تقريبًا — لا تطلبه أكثر من ذلك)"""
    raw = json.loads(_cached_get(FF_URL, ttl_sec, "ff_week.json"))
    out = []
    for e in raw:
        if e.get("country") not in currencies:
            continue
        imp = e.get("impact", "")
        important = imp == "High" or (imp in min_impact and any(k.lower() in e.get("title", "").lower() for k in GOLD_KEYWORDS))
        if not important:
            continue
        try:
            t = pd.Timestamp(e["date"]).tz_convert(BAGHDAD)
        except Exception:
            continue
        out.append({"title": e.get("title"), "country": e.get("country"), "impact": imp,
                    "time": t, "forecast": e.get("forecast"), "previous": e.get("previous")})
    return sorted(out, key=lambda x: x["time"])


def news_blackout(events: list[dict], now: pd.Timestamp, minutes: int = 30) -> dict | None:
    """إذا يوجد خبر قوي خلال ±minutes دقيقة → ممنوع الدخول."""
    for e in events:
        if e["impact"] != "High":
            continue
        dt = (e["time"] - now).total_seconds() / 60
        if -minutes <= dt <= minutes:
            return {**e, "minutes_from_now": round(dt)}
    return None


def upcoming(events: list[dict], now: pd.Timestamp, hours: int = 24) -> list[dict]:
    return [e for e in events if now - pd.Timedelta(minutes=30) <= e["time"] <= now + pd.Timedelta(hours=hours)]


def headlines(feeds: list[str], keywords: list[str], max_items: int = 15, ttl_sec: int = 900) -> list[dict]:
    items = []
    for n, url in enumerate(feeds):
        try:
            xml = _cached_get(url, ttl_sec, f"rss_{n}.xml")
            root = ET.fromstring(xml.encode("utf-8"))
        except Exception as ex:  # موقع واحد معطل لا يوقف الباقي
            items.append({"title": f"[تعذر قراءة {url}: {type(ex).__name__}]", "source": url, "error": True})
            continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            if keywords and not any(k.lower() in title.lower() for k in keywords):
                continue
            items.append({"title": title, "link": it.findtext("link"), "published": it.findtext("pubDate"),
                          "source": url.split("/")[2]})
    good = [i for i in items if not i.get("error")]
    return good[:max_items] + [i for i in items if i.get("error")]
