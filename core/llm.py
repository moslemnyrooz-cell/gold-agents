"""
الاتصال بالذكاء الاصطناعي (Claude API). اختياري: إذا لم تضع مفتاح API يعمل النظام بدونه
ويرسل التقرير الحسابي فقط.

احصل على المفتاح من: https://console.anthropic.com  ← API Keys
"""
from __future__ import annotations

import json
from pathlib import Path

import requests

API_URL = "https://api.anthropic.com/v1/messages"


KEY_FILE = Path(__file__).resolve().parent.parent / "anthropic_key.txt"


def _api_key(llm: dict) -> str | None:
    key = str(llm.get("anthropic_api_key") or "").strip()
    if (not key or key.startswith("PUT_")) and KEY_FILE.exists():  # أو من ملف anthropic_key.txt
        key = KEY_FILE.read_text(encoding="utf-8-sig").strip()
    return key if key and not key.startswith("PUT_") else None


def ask_claude(cfg: dict, system: str, user: str, max_tokens: int = 1500,
               images: list[str] | None = None, history: list[dict] | None = None) -> str | None:
    """images = مسارات صور PNG (مثل الشارت) يشوفها Claude. history = محادثة سابقة [{role, content}]."""
    llm = cfg.get("llm", {})
    key = _api_key(llm)
    if not key:
        return None
    content = user
    if images:
        import base64
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                 "data": base64.b64encode(Path(i).read_bytes()).decode()}}
                   for i in images if i and Path(i).exists()] + [{"type": "text", "text": user}]
    msgs = list(history or []) + [{"role": "user", "content": content}]
    r = requests.post(API_URL, timeout=120, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": llm.get("model", "claude-haiku-5-5"), "max_tokens": max(max_tokens, 4000),
              "system": system, "messages": msgs})
    if r.status_code != 200:
        return f"[خطأ من Claude API {r.status_code}: {r.text[:200]}]"
    data = r.json()
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()


NEWS_SYSTEM = """أنت إيجنت أخبار متخصص بالذهب (XAUUSD). تستلم عناوين أخبار ومواعيد التقويم الاقتصادي.
مهمتك: صنّف الأثر المحتمل على الذهب لكل عنوان مهم فقط (تجاهل غير المهم).
محركات الذهب: العائد الحقيقي للسندات الأمريكية (ارتفاعه سلبي للذهب)، توقعات الفائدة (خفض = إيجابي)،
الدولار DXY (علاقة عكسية غالبًا)، الجيوسياسة (ملاذ آمن، أو نفط→تضخم→فائدة أعلى = ضغط)، بيانات أقوى من المتوقع = سلبية للذهب عادة.
افصل بين الخبر المؤكد وتفسيرك. لا تخترع أخبارًا. أجب JSON فقط بهذا الشكل:
{"bias": "bullish|bearish|mixed|neutral", "confidence": "low|medium|high",
 "summary_ar": "جملة واحدة بالفصحى المبسطة: أثر الأخبار على الذهب وسببه", "key_items": [{"title": "...", "effect": "bullish|bearish|neutral", "why_ar": "..."}]}"""


def news_sentiment(cfg: dict, headlines: list[dict], events: list[dict]) -> dict | None:
    if not headlines and not events:
        return None
    payload = {"headlines": [h["title"] for h in headlines if not h.get("error")][:20],
               "calendar_next_24h": [{"title": e["title"], "time_baghdad": e["time"].strftime("%a %H:%M"),
                                      "impact": e["impact"], "forecast": e.get("forecast"),
                                      "previous": e.get("previous")} for e in events]}
    out = ask_claude(cfg, NEWS_SYSTEM, json.dumps(payload, ensure_ascii=False), 800)
    if not out:
        return None
    try:
        s = out[out.index("{"): out.rindex("}") + 1]
        return json.loads(s)
    except Exception:
        return {"bias": "unknown", "summary_ar": out[:400], "key_items": []}


ANALYST_SYSTEM = """أنت محلل الذهب في فريق التحليل. المستخدم مبتدئ.
تستلم: شرح الاستراتيجية، وتقريرًا حسابيًا دقيقًا (لا تغيّر أي رقم ولا تخترع مستويات)، وملخص الأخبار.
رسالتك تُضاف أسفل رسالة فيها السعر والخلاصة والمستويات، فلا تكررها.
اكتب بالعربية الفصحى المبسطة حصرًا، بجمل قصيرة ومباشرة، بلا حشو ولا مقدمات ولا تكرار ولا إيموجي. اذكر الزبدة فقط.
القارئ مبتدئ لا يعرف مصطلحات التداول: اشرح كل مصطلح فني (مثل سحب سيولة، بريكر بلوك، أوردر بلوك، FVG، MSS، R) بكلمات بسيطة بين قوسين عند أول ذكر، وقل صراحةً ماذا يفعل القارئ (يدخل، ينتظر، أو لا يتداول). اكتب الأوقات بنظام 12 ساعة (مثلاً 5:00 مساءً بدل 17:00).
اكتب سطرين فقط بهذا الشكل بالضبط:
الرأي: (جملة واحدة: ما الذي يحتاجه السوق قبل أي دخول، وأثر الأخبار إن وُجد)
الإلغاء: (جملة واحدة: إغلاق عند أي مستوى يُلغي الفكرة)
لا تذكر نسب نجاح ولا تضمن ربحًا."""


def analyst_summary(cfg: dict, strategy_text: str, report_json: str, news: dict | None,
                    image: str | None = None) -> str | None:
    user = (f"## الاستراتيجية\n{strategy_text}\n\n## تقرير المحرك (JSON)\n{report_json}\n\n"
            f"## الأخبار\n{json.dumps(news, ensure_ascii=False) if news else 'لا يوجد تحليل أخبار'}")
    return ask_claude(cfg, ANALYST_SYSTEM, user, 1200, images=[image] if image else None)
