"""
استقبال تنبيهات TradingView.

كيف يعمل الربط:
  مؤشر ICT_Liquidity_Gold على TradingView يكتشف (كسر وهمي / تأكيد) لحظيًا
  → TradingView يرسل رسالة JSON إلى رابط هذا السيرفر
  → المنسّق يشغّل كل الإيجنتز فورًا (بيانات + أخبار + استراتيجية + مخاطرة + محلل)
  → تصلك رسالة تيليجرام فيها التحقق الكامل من الخطوات السبع.

متطلبات TradingView: خطة مدفوعة (Essential أو أعلى) + تفعيل التحقق بخطوتين (2FA).
TradingView لا يرسل إلا لرابط عام على المنفذ 80 أو 443 → استخدم Cloudflare Tunnel أو ngrok أو سيرفر VPS.
"""
from __future__ import annotations

import json
import threading

from flask import Flask, jsonify, request


def create_app(orch, cfg):
    app = Flask(__name__)
    secret = cfg.get("webhook", {}).get("secret")
    lock = threading.Lock()

    @app.get("/health")
    def health():
        return jsonify({"ok": True})

    @app.post("/tradingview")
    def tradingview():
        raw = request.get_data(as_text=True) or ""
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"event": "text", "message": raw[:300]}
        if secret and payload.get("secret") != secret:
            return jsonify({"ok": False, "error": "bad secret"}), 403

        def work():  # نرد على TradingView فورًا (لديه مهلة قصيرة) ونحلل في الخلفية
            with lock:
                try:
                    orch.run_once("tradingview", payload)
                except Exception as ex:
                    print("webhook analysis error:", ex)

        threading.Thread(target=work, daemon=True).start()
        return jsonify({"ok": True})

    return app


if __name__ == "__main__":
    import yaml
    from agents.team import Orchestrator

    cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
    w = cfg.get("webhook", {})
    create_app(Orchestrator(cfg), cfg).run(host=w.get("host", "0.0.0.0"), port=w.get("port", 8000))
