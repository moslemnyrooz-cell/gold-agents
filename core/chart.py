"""رسم الشارت مع المناطق (يُرسل كصورة مع التقرير)."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
import functools  # noqa: E402
import threading  # noqa: E402

_PLT_LOCK = threading.RLock()     # pyplot مو آمن بين الخيوط (التنبيه اللحظي + التحليل)


def _locked(fn):
    @functools.wraps(fn)
    def wrap(*a, **k):
        with _PLT_LOCK:
            return fn(*a, **k)
    return wrap

BG, FG, GRID = "#0f1116", "#d6d9e0", "#232733"
UP, DN = "#26a69a", "#ef5350"


@_locked
def draw(entry, result: dict, path: str, bars: int = 120, title: str = "XAUUSD"):
    df = entry.iloc[-bars:]
    x0 = len(entry) - len(df)
    fig, ax = plt.subplots(figsize=(13, 6.5), dpi=110)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    w = 0.6
    for k, (ts, r) in enumerate(df.iterrows()):
        col = UP if r.close >= r.open else DN
        ax.vlines(k, r.low, r.high, color=col, lw=0.8)
        ax.add_patch(Rectangle((k - w / 2, min(r.open, r.close)), w, max(abs(r.close - r.open), 0.05), color=col))
    n = len(df)
    ctx = result["context"]
    # منتصف النطاق (Premium / Discount)
    pdz = ctx["pd"]
    ax.axhline(pdz["eq"], color="#9e9e9e", ls=":", lw=1)
    ax.text(n + 0.5, pdz["eq"], f" EQ 50% {pdz['eq']}", color="#9e9e9e", va="top", fontsize=8)
    # مناطق المراقبة
    for z in result["watch_zones"][:5]:
        col = DN if z["trade_if_swept"] == "sell" else UP
        ax.axhline(z["level"], color=col, ls="--", lw=1, alpha=0.9)
        ax.text(n + 0.5, z["level"], f" {z['sources']} {z['level']} -> {z['trade_if_swept'].upper()} if swept "
                                     f"(score {z['score']})", color=col, va="bottom", fontsize=8)
    # الفرص الحية
    for s in result.get("live_setups", []):
        k = s["sweep"]["i"] - x0
        if k < 0:
            continue
        col = DN if s["side"] == "sell" else UP
        ax.scatter([k], [s["sweep"]["extreme"]], marker="v" if s["side"] == "sell" else "^", color="yellow", s=60, zorder=5)
        ax.text(k, s["sweep"]["extreme"], f"  sweep {s['sweep']['level']}", color="yellow", fontsize=8)
        for key, c in (("fvg", "#7e57c2"), ("ob", "#ffa726")):
            if s.get(key):
                ax.add_patch(Rectangle((k, s[key]["bottom"]), n - k, s[key]["top"] - s[key]["bottom"],
                                       color=c, alpha=0.25))
        if s.get("plan"):
            p = s["plan"]
            for lvl, lab, c in ((p["entry"], "ENTRY", "white"), (p["sl"], "SL", DN), (p["targets"][0]["price"], "TP1", UP)):
                ax.hlines(lvl, k, n, color=c, lw=1.2)
                ax.text(k, lvl, f"{lab} {lvl}", color=c, fontsize=8, va="bottom")
    step = max(1, n // 10)
    ax.set_xticks(range(0, n, step))
    ax.set_xticklabels([df.index[i].strftime("%m-%d %H:%M") for i in range(0, n, step)], rotation=30, fontsize=8, color=FG)
    ax.tick_params(colors=FG, labelsize=8)
    ax.grid(color=GRID, lw=0.5)
    ax.set_xlim(-1, n + 28)
    for sp in ax.spines.values():
        sp.set_color(GRID)
    ax.set_title(f"{title} | price {ctx['price']} | trend {ctx['trend']} | {ctx['pd']['zone']} "
                 f"({ctx['pd']['pct']}%) | Baghdad time", color=FG, fontsize=10)
    fig.tight_layout()
    fig.savefig(path, facecolor=BG)
    plt.close(fig)
    return path


@_locked
def alert_chart(df, path: str, price: float, levels=(), highlight=None, bars: int = 80,
                title: str = "XAUUSD M15", note: str = ""):
    """شارت مختصر للتنبيهات: الشموع + المستويات + المستوى المعني مظلل بالأصفر.
    levels: [(price, label, 'up'|'down')]  ·  highlight: (low, high, label)"""
    d = df.iloc[-bars:]
    fig, ax = plt.subplots(figsize=(11, 5.5), dpi=100)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    w = 0.6
    for k, (ts, r) in enumerate(d.iterrows()):
        col = UP if r.close >= r.open else DN
        ax.vlines(k, r.low, r.high, color=col, lw=0.8)
        ax.add_patch(Rectangle((k - w / 2, min(r.open, r.close)), w, max(abs(r.close - r.open), 0.05), color=col))
    n = len(d)
    lo, hi = float(d.low.min()), float(d.high.max())
    span = max(hi - lo, 1.0)
    import re
    pick = sorted([x for x in levels if lo - 0.4 * span <= x[0] <= hi + 0.4 * span],
                  key=lambda x: abs(x[0] - price))[:8]
    gap, last_y = 0.035 * span, [price] + ([highlight[0]] if highlight else [])
    for lv, lab, side in sorted(pick, key=lambda x: x[0]):
        col = DN if side == "up" else UP
        ax.axhline(lv, color=col, ls="--", lw=0.9, alpha=0.8)
        if any(abs(lv - y) < gap for y in last_y):
            continue            # مستوى ملاصق: نرسم الخط بدون كتابة حتى ما تتداخل الكتابة
        last_y.append(lv)
        short = re.sub(r"\s*\(.*?\)", "", lab)
        ax.text(n + 0.5, lv, f" {short} {lv:.2f}", color=col, va="center", fontsize=8)
    if highlight:
        a, b, lab = highlight
        a, b = min(a, b), max(a, b)
        if b - a < 0.3:
            ax.axhline(a, color="yellow", lw=2)
        else:
            ax.add_patch(Rectangle((-1, a), n + 30, b - a, color="yellow", alpha=0.22))
        ax.text(1, b, f" {re.sub(chr(92) + 's*' + chr(92) + '(.*?' + chr(92) + ')', '', lab)} "
                      f"{a:.2f}" + (f"-{b:.2f}" if b - a >= 0.3 else ""), color="yellow",
                va="bottom", fontsize=9, fontweight="bold")
    ax.axhline(price, color="white", lw=0.8, ls=":")
    ax.text(n + 0.5, price, f" now {price:.2f}", color="white", va="top", fontsize=8)
    step = max(1, n // 8)
    ax.set_xticks(range(0, n, step))
    ax.set_xticklabels([d.index[i].strftime("%H:%M") for i in range(0, n, step)], fontsize=8, color=FG)
    ax.tick_params(colors=FG, labelsize=8)
    ax.grid(color=GRID, lw=0.5)
    ax.set_xlim(-1, n + 26)
    ax.set_ylim(min(lo, min([p[0] for p in pick] + [lo])) - 0.05 * span,
                max(hi, max([p[0] for p in pick] + [hi])) + 0.05 * span)
    for sp in ax.spines.values():
        sp.set_color(GRID)
    ax.set_title(f"{title} | {price:.2f} | Baghdad time {note}", color=FG, fontsize=10)
    fig.tight_layout()
    fig.savefig(path, facecolor=BG)
    plt.close(fig)
    return path
