"""
إيجنت الإشعارات: يرسل التقرير والصورة إلى تيليجرام.

إعداد بوت تيليجرام (5 دقائق):
1) افتح @BotFather في تيليجرام → /newbot → اختر اسمًا → سيعطيك TOKEN.
2) افتح البوت الجديد واضغط Start وأرسل له أي رسالة.
3) افتح بالمتصفح: https://api.telegram.org/bot<TOKEN>/getUpdates  وانسخ رقم "chat":{"id": ...}
4) ضع TOKEN و chat_id في config.yaml
"""
from __future__ import annotations

import time

import requests


def telegram_send(cfg: dict, text: str, image_path: str | None = None) -> bool:
    tg = cfg.get("telegram", {})
    token, chat = tg.get("bot_token"), tg.get("chat_id")
    if tg.get("auto_send") is False and not tg.get("force"):
        return False
    if not token or not chat or str(token).startswith("PUT_"):
        return False
    base = f"https://api.telegram.org/bot{str(token).strip()}"
    # أكثر من شخص: chat_id: "111, 222" أو قائمة [111, 222]
    chats = [str(c).strip() for c in (chat if isinstance(chat, list) else str(chat).split(",")) if str(c).strip()]
    ok, sent_any, last_err = True, False, None

    def _post(url, **kw):
        nonlocal last_err
        for attempt in range(3):          # انقطاع مؤقت: نعيد المحاولة مرتين
            try:
                if "files" in kw:
                    with open(image_path, "rb") as f:
                        return requests.post(url, files={"photo": f}, timeout=30, data=kw["data"])
                return requests.post(url, timeout=30, **kw)
            except requests.RequestException as ex:   # لا نطبع الرابط لأنه يحتوي التوكن
                last_err = type(ex).__name__
                time.sleep(2 * (attempt + 1))
        return None

    if image_path and "قواعدك الآن" not in text and tg.get("rules_with_chart", True):
        try:   # قواعدك (اتجاه اليوم / OTE / الماكرو) مع كل رسالة معها شارت
            from core.rules_report import footer
            text = text.rstrip() + "\n" + footer()
        except Exception:
            pass
    for cid in chats:                      # فشل شخص واحد ما يمنع الإرسال للباقين
        if image_path:
            r = _post(f"{base}/sendPhoto", data={"chat_id": cid}, files=True)
            ok &= bool(r is not None and r.ok)
        for chunk in [text[i:i + 3900] for i in range(0, len(text), 3900)]:  # حد تيليجرام 4096 حرف
            r = _post(f"{base}/sendMessage", data={"chat_id": cid, "text": chunk, "disable_web_page_preview": True})
            good = bool(r is not None and r.ok)
            ok &= good
            sent_any |= good
    if not sent_any and last_err:
        raise RuntimeError(f"Telegram connection failed ({last_err})")
    return ok
