# رفع النظام على سيرفر (يعمل 24 ساعة)

أي سيرفر Linux صغير يكفي (مثل Ubuntu 22.04/24.04، 1GB رام، حوالي 5$ شهريًا: Hetzner أو DigitalOcean أو Contabo).
على السيرفر استخدم `source: twelvedata` (مكتبة MT5 تعمل على ويندوز فقط).

## 1) انسخ المشروع للسيرفر
من جهازك (بعد ضبط config.yaml وتجربته):
```
scp -r gold-agents root@IP_السيرفر:/opt/
```

## 2) ثبّت المتطلبات
```
ssh root@IP_السيرفر
apt update && apt install -y python3 python3-venv
cd /opt/gold-agents
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python check_setup.py
```

## 3) شغّله كخدمة تعمل دائمًا وتعود تلقائيًا بعد أي إعادة تشغيل
```
cp deploy/gold-agents.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now gold-agents
systemctl status gold-agents          # الحالة
journalctl -u gold-agents -f          # السجل المباشر
```

## 4) (اختياري) تنبيهات TradingView على السيرفر
السيرفر له IP عام، لذلك لا تحتاج Cloudflare Tunnel. لكن TradingView يقبل المنفذ 80 أو 443 فقط:
أسهل طريقة: `apt install -y caddy` ثم في `/etc/caddy/Caddyfile`:
```
your-domain.com {
    reverse_proxy localhost:8000
}
```
وغيّر سطر ExecStart في الخدمة إلى `run.py --loop --serve`.
رابط التنبيه في TradingView يصبح: `https://your-domain.com/tradingview`
