"""
📊 لوحة النتائج: صفحة ويب خاصة (رابط سري) تتحدث تلقائيًا من السيرفر.

- build(cfg): يبني reports/dashboard/index.html من السجل والخطط والتقارير ونتائج الباحث.
- start_server(cfg): يشغّل خادم صغير على المنفذ dashboard.port ويعرض الصفحة فقط على المسار /<token>/
  (أي مسار ثاني = 404). الصفحة ما بيها مفاتيح ولا معلومات حساب.

تجربة:  python -m agents.dashboard        (يبني الصفحة ويطبع مكانها)
"""
from __future__ import annotations

import html
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pandas as pd

from core.sessions import BAGHDAD, session_of

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
OUT = REPORTS / "dashboard"

STATUS = {  # (نص، أيقونة، نوع)
    "win_tp1": ("ربحت", "✅", "win"), "loss": ("خسرت", "❌", "loss"),
    "missed": ("فاتت", "💨", "other"), "invalidated": ("انلغت", "🚫", "other"),
    "expired": ("خلصت بدون دخول", "⌛", "other"), "no_confirmation": ("ما تأكدت", "➖", "other"),
    "waiting_confirmation": ("تنتظر تأكيد", "⏳", "live"), "waiting_entry": ("تنتظر الدخول", "⏳", "live"),
    "in_trade": ("داخل الصفقة", "🔵", "live"),
}
SESS = {"cbdr": "CBDR", "asia": "آسيا", "london_kz": "لندن", "ny_kz": "نيويورك", "other": "خارج الجلسات"}
DAYS = {"Mon": "الاثنين", "Tue": "الثلاثاء", "Wed": "الأربعاء", "Thu": "الخميس", "Fri": "الجمعة",
        "Sat": "السبت", "Sun": "الأحد"}


def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def load_trades() -> pd.DataFrame:
    j = _read(REPORTS / "journal_setups.json", {})
    if not j:
        return pd.DataFrame()
    df = pd.DataFrame(list(j.values()))
    df["t"] = pd.to_datetime(df["sweep_time"]).dt.tz_localize(BAGHDAD)
    df["session"] = [SESS.get(session_of(t), "؟") for t in df["t"]]
    df["kind"] = [STATUS.get(s, ("", "", "other"))[2] for s in df["status"]]
    df["R"] = [(float(r) if r else None) if s == "win_tp1" else (-1.0 if s == "loss" else None)
               for s, r in zip(df["status"], df.get("rr", [None] * len(df)))]
    return df.sort_values("t")


# ------------------------------------------------------------------ أجزاء الصفحة
def _cards(df: pd.DataFrame, now: pd.Timestamp) -> str:
    def block(title, d):
        done = d[d["R"].notna()] if len(d) else d
        wins = int((done["R"] > 0).sum()) if len(done) else 0
        losses = int((done["R"] < 0).sum()) if len(done) else 0
        rate = f"{wins / (wins + losses) * 100:.0f}%" if wins + losses else "—"
        totr = f"{done['R'].sum():+.1f}R" if len(done) else "0R"
        return (f'<div class="card"><h3>{title}</h3><div class="grid4">'
                f'<div><b>{len(d)}</b><span>إشارة</span></div>'
                f'<div class="g"><b>{wins}</b><span>ربح</span></div>'
                f'<div class="r"><b>{losses}</b><span>خسارة</span></div>'
                f'<div><b>{rate}</b><span>نسبة الربح</span></div></div>'
                f'<div class="big {"g" if totr.startswith("+") else "r" if totr.startswith("-") else ""}">{totr}'
                f'<small> مجموع النتيجة</small></div></div>')
    if df.empty:
        return block("هذا الأسبوع", df) + block("هذا الشهر", df) + block("الكل", df)
    week = df[df["t"] >= now - pd.Timedelta(days=7)]
    month = df[df["t"] >= now - pd.Timedelta(days=30)]
    return block("آخر 7 أيام", week) + block("آخر 30 يوم", month) + block("الكل", df)


def _equity_svg(df: pd.DataFrame) -> str:
    done = df[df["R"].notna()] if not df.empty else df
    if len(done) < 2:
        return '<p class="muted">المنحنى يظهر بعد ما تخلص صفقتين على الأقل (ربح أو خسارة).</p>'
    eq = done["R"].cumsum().tolist()
    eq = [0.0] + eq
    W, H, P = 700, 220, 24
    lo, hi = min(eq + [0]), max(eq + [0])
    span = (hi - lo) or 1
    xs = [P + i * (W - 2 * P) / (len(eq) - 1) for i in range(len(eq))]
    ys = [H - P - (v - lo) / span * (H - 2 * P) for v in eq]
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    y0 = H - P - (0 - lo) / span * (H - 2 * P)
    color = "#26a69a" if eq[-1] >= 0 else "#ef5350"
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{color}"/>' for x, y in zip(xs[1:], ys[1:]))
    return (f'<svg viewBox="0 0 {W} {H}" class="eq"><line x1="{P}" x2="{W - P}" y1="{y0:.1f}" y2="{y0:.1f}" '
            f'stroke="#444" stroke-dasharray="4 4"/><polyline points="{pts}" fill="none" stroke="{color}" '
            f'stroke-width="2.5"/>{dots}<text x="{W - P}" y="{ys[-1] - 8:.1f}" fill="{color}" font-size="14" '
            f'text-anchor="end">{eq[-1]:+.1f}R</text></svg>'
            '<p class="muted">R = قد المبلغ اللي خاطرت بيه. مثلاً +2R يعني ربحت ضعف المخاطرة.</p>')


def _breakdown(df: pd.DataFrame) -> str:
    if df.empty:
        return '<p class="muted">ماكو بيانات بعد.</p>'

    def table(col, title):
        rows = []
        for k, g in df.groupby(col):
            d = g[g["R"].notna()]
            w, l_ = int((d["R"] > 0).sum()), int((d["R"] < 0).sum())
            rows.append(f"<tr><td>{_e(k)}</td><td>{len(g)}</td><td class='g'>{w}</td><td class='r'>{l_}</td>"
                        f"<td>{d['R'].sum():+.1f}R</td></tr>")
        return (f"<div class='card'><h3>{title}</h3><table><tr><th></th><th>إشارات</th><th>ربح</th>"
                f"<th>خسارة</th><th>المجموع</th></tr>{''.join(rows)}</table></div>")

    miss = pd.Series([m for ms in df["missing"] for m in (ms or [])]).value_counts().head(5)
    miss_html = ("".join(f"<tr><td>{_e(k)}</td><td>{v}</td></tr>" for k, v in miss.items())
                 or "<tr><td colspan=2>—</td></tr>")
    return (table("session", "حسب الجلسة") + table("grade", "حسب التقييم (A أحسن)")
            + f"<div class='card'><h3>أكثر خطوة ناقصة</h3><table><tr><th>الخطوة</th><th>كم مرة</th></tr>"
              f"{miss_html}</table></div>")


def _table(df: pd.DataFrame) -> str:
    if df.empty:
        return '<p class="muted">ماكو إشارات مسجلة بعد — تبدي تتجمع أول ما يفتح السوق.</p>'
    rows = []
    for _, v in df.sort_values("t", ascending=False).head(60).iterrows():
        txt, icon, kind = STATUS.get(v["status"], (v["status"], "", "other"))
        side = "🟢 شراء" if v["side"] == "buy" else "🔴 بيع"
        r = f"{v['R']:+.1f}R" if pd.notna(v["R"]) else ""
        rows.append(f"<tr class='{kind}'><td>{DAYS.get(v['t'].strftime('%a'), '')} {v['t']:%m-%d %H:%M}</td>"
                    f"<td>{side}</td><td>{_e(v['level'])}</td><td>{_e(v['score'])}/7 · {_e(v['grade'])}</td>"
                    f"<td>{_e(v['session'])}</td><td>{icon} {txt} {r}</td></tr>")
    return ("<div class='scroll'><table class='list'><tr><th>الوقت (بغداد)</th><th>الاتجاه</th><th>المستوى</th>"
            "<th>الخطوات</th><th>الجلسة</th><th>النتيجة</th></tr>" + "".join(rows) + "</table></div>")


def _research() -> str:
    files = sorted(REPORTS.glob("research_*.json"))
    if not files:
        return '<p class="muted">أول نتيجة توصل يوم السبت.</p>'
    d = _read(files[-1], {})
    info = d.get("info", {})
    rows = "".join(
        f"<tr><td>{_e(x['name'])}</td><td>{x.get('trades', '—')}</td><td class='g'>{x.get('wins', '—')}</td>"
        f"<td class='r'>{x.get('losses', '—')}</td><td>{x.get('total_R', 0):+.1f}R</td></tr>"
        if "error" not in x else f"<tr><td>{_e(x['name'])}</td><td colspan=4>خطأ</td></tr>"
        for x in d.get("results", []))
    return (f"<p class='muted'>البيانات: {_e(info.get('from'))} → {_e(info.get('to'))} ({_e(info.get('bars'))} شمعة "
            f"{_e(info.get('timeframe'))}) — باك تست، مو صفقات حقيقية.</p><table><tr><th>الإعداد</th><th>صفقات</th>"
            f"<th>ربح</th><th>خسارة</th><th>المجموع</th></tr>{rows}</table>")


def _archive() -> str:
    items = []
    for folder, label in ((REPORTS / "plans", "📋 خطة الصبح"), (REPORTS / "reviews", "🌙 / 👨‍🏫 تقرير")):
        for f in folder.glob("*.txt") if folder.exists() else []:
            items.append((f.stat().st_mtime, label, f.stem, f.read_text(encoding="utf-8")))
    items.sort(reverse=True)
    if not items:
        return '<p class="muted">الأرشيف فارغ بعد.</p>'
    return "".join(f"<details><summary>{label} — {_e(stem)}</summary><pre>{_e(txt)}</pre></details>"
                   for _, label, stem, txt in items[:30])


CSS = """
*{box-sizing:border-box}body{margin:0;background:#0f1116;color:#e6e8ee;font:15px/1.6 system-ui,'Segoe UI',Tahoma,sans-serif}
header{padding:18px 16px;background:#161a22;border-bottom:1px solid #262b36}h1{margin:0;font-size:20px}
.muted{color:#8b93a7;font-size:13px}main{max-width:1000px;margin:auto;padding:12px}
section{margin:18px 0}h2{font-size:17px;margin:0 0 10px;border-right:3px solid #f5c542;padding-right:8px}
.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
.card{background:#161a22;border:1px solid #262b36;border-radius:12px;padding:12px}.card h3{margin:0 0 8px;font-size:14px;color:#aab2c5}
.grid4{display:grid;grid-template-columns:repeat(4,1fr);text-align:center}.grid4 b{display:block;font-size:20px}
.grid4 span{font-size:11px;color:#8b93a7}.big{font-size:24px;font-weight:700;text-align:center;margin-top:8px}
.big small{font-size:12px;color:#8b93a7;font-weight:400}.g{color:#26a69a}.r{color:#ef5350}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:6px;border-bottom:1px solid #262b36;text-align:right}
th{color:#8b93a7;font-weight:500}.scroll{overflow-x:auto}tr.win td:last-child{color:#26a69a}tr.loss td:last-child{color:#ef5350}
tr.live td:last-child{color:#f5c542}.eq{width:100%;height:auto;background:#161a22;border-radius:12px}
img.chart{width:100%;border-radius:12px;border:1px solid #262b36}details{background:#161a22;border:1px solid #262b36;
border-radius:10px;margin:6px 0;padding:8px 12px}summary{cursor:pointer}pre{white-space:pre-wrap;font-family:inherit;margin:8px 0 0}
footer{text-align:center;padding:20px;color:#8b93a7;font-size:12px}
"""


def build(cfg: dict | None = None) -> Path:
    now = pd.Timestamp.now(tz=BAGHDAD)
    df = load_trades()
    has_chart = (REPORTS / "latest.png").exists()
    page = f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="300">
<meta name="robots" content="noindex"><title>لوحة نتائج الذهب</title><style>{CSS}</style></head><body>
<header><h1>🟡 لوحة نتائج بوت الذهب</h1><div class="muted">آخر تحديث: {DAYS.get(now.strftime('%a'), '')}
{now:%Y-%m-%d %H:%M} بتوقيت بغداد · تتحدث تلقائيًا</div></header><main>
<section><h2>الأرقام المهمة</h2><div class="row">{_cards(df, now)}</div>
<p class="muted">«ربح» = وصل الهدف الأول، «خسارة» = ضرب الوقف. الإشارات اللي فاتت أو انلغت ما تنحسب بالنسبة.</p></section>
<section><h2>منحنى النتائج</h2>{_equity_svg(df)}</section>
<section><h2>تحليل النتائج</h2><div class="row">{_breakdown(df)}</div></section>
<section><h2>آخر الإشارات</h2>{_table(df)}</section>
{'<section><h2>آخر شارت</h2><img class="chart" src="chart.png?v=' + str(int(now.timestamp())) + '" alt="chart"></section>' if has_chart else ''}
<section><h2>🔬 آخر نتائج باحث الاستراتيجية</h2>{_research()}</section>
<section><h2>🗂️ الأرشيف</h2>{_archive()}</section></main>
<footer>تحليل آلي للتعلم — مو نصيحة مالية. القرار إلكم.</footer></body></html>"""
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(page, encoding="utf-8")
    return OUT / "index.html"


# ------------------------------------------------------------------ الخادم
def start_server(cfg: dict) -> threading.Thread | None:
    d = cfg.get("dashboard", {})
    token = str(d.get("token") or "").strip()
    if not d.get("enabled") or len(token) < 12:
        return None

    import time as _time
    bad: dict = {}          # محاولات فاشلة لكل IP: [العدد, وقت أول محاولة]

    class H(BaseHTTPRequestHandler):
        timeout = 10        # اتصال معلّق أكثر من 10 ثواني ينقطع

        def _blocked(self) -> bool:
            b = bad.get(self.client_address[0])
            return bool(b and b[0] >= 20 and _time.time() - b[1] < 3600)

        def _miss(self) -> None:
            ip, now_t = self.client_address[0], _time.time()
            b = bad.get(ip)
            if not b or now_t - b[1] > 3600:
                b = [0, now_t]
            b[0] += 1
            bad[ip] = b
            if len(bad) > 5000:
                bad.clear()

        def do_GET(self):
            if self._blocked():          # 20 رابط غلط خلال ساعة → حظر ساعة (ضد تخمين الرابط السري)
                self.send_response(429)
                self.end_headers()
                return
            path = self.path.split("?")[0]
            files = {f"/{token}/": (OUT / "index.html", "text/html; charset=utf-8"),
                     f"/{token}": (OUT / "index.html", "text/html; charset=utf-8"),
                     f"/{token}/chart.png": (REPORTS / "latest.png", "image/png")}
            f = files.get(path)
            if not f or not f[0].exists():
                # طلبات المتصفح التلقائية (أيقونة الصفحة...) ما تنحسب محاولة تخمين
                if not f and not path.rsplit("/", 1)[-1].startswith(("favicon", "apple-touch", "robots")):
                    self._miss()
                self.send_response(404)
                self.end_headers()
                return
            body = f[0].read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", f[1])
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # بدون سجلات مزعجة
            pass

    try:
        build(cfg)
    except Exception as ex:
        print(f"dashboard build error: {type(ex).__name__}: {ex}", flush=True)
    class S(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):   # روبوتات الفحص تقطع الاتصال: بدون أخطاء بالسجل
            pass

    srv = S(("0.0.0.0", int(d.get("port", 8080))), H)
    if d.get("ssl_cert") and d.get("ssl_key"):  # HTTPS (شهادة Let's Encrypt)
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(d["ssl_cert"], d["ssl_key"])
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="dashboard")
    t.start()
    print(f"Dashboard: serving on port {d.get('port', 8080)}", flush=True)
    return t


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from run import load_cfg
    print(build(load_cfg("config.yaml")))
