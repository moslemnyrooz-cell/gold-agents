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


DISCORD_HOSTS = ("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")


def _discord_url(cfg: dict) -> str:
    """Webhook from config (discord.webhook_url) or from discord_webhook.txt beside config.yaml."""
    import os
    url = str(((cfg or {}).get("discord") or {}).get("webhook_url") or "").strip()
    if not url:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            with open(os.path.join(root, "discord_webhook.txt"), encoding="utf-8") as f:
                url = f.read().strip()
        except OSError:
            url = ""
    return url if url.startswith(DISCORD_HOSTS) else ""


def _pieces(text: str, size: int = 1900) -> list:
    """Split on line breaks so no piece passes Discord's 2000-character limit."""
    out, cur = [], ""
    for line in str(text).split("\n"):
        while len(line) > size:
            out, cur, line = out + ([cur] if cur else []) + [line[:size]], "", line[size:]
        if cur and len(cur) + 1 + len(line) > size:
            out, cur = out + [cur], line
        else:
            cur = (cur + "\n" + line) if cur else line
    return [p for p in out + [cur] if p.strip()]


def discord_send(cfg: dict, text: str, image_path: str | None = None) -> bool:
    """Post the message to the Discord channel. Returns False when no webhook is set. Never raises."""
    try:
        url = _discord_url(cfg)
        if not url:
            return False
        good = True
        for n, piece in enumerate(_pieces(text)):
            body = {"content": piece, "allowed_mentions": {"parse": []}}
            for _ in range(3):
                if image_path and n == 0:
                    with open(image_path, "rb") as f:
                        r = requests.post(url, data={"content": piece}, files={"file": f}, timeout=15)
                else:
                    r = requests.post(url, json=body, timeout=15)
                if r.status_code != 429:
                    break
                time.sleep(min(5.0, float(r.json().get("retry_after", 1))) + 0.2)
            good &= r.status_code in (200, 204)
        return good
    except Exception:
        return False


def telegram_send(cfg: dict, text: str, image_path: str | None = None) -> bool:
    tg = cfg.get("telegram", {})
    token, chat = tg.get("bot_token"), tg.get("chat_id")
    if tg.get("auto_send") is False and not tg.get("force"):
        return False
    dc = discord_send(cfg, text, image_path)             # the Discord copy goes out first
    if not token or not chat or str(token).startswith("PUT_"):
        return dc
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
