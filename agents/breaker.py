"""
قاعدة البريكر بلوك (Breaker Block):

  1. الأصل: أوردر بلوك عادي (آخر شمعة عكسية قبل حركة عنيفة).
  2. التحول: السعر يكسره بجسم شمعة صريح (إغلاق خلفه) ← يلغي دوره الأول ويصير «بريكر» بالدور المعاكس:
       أوردر بلوك شرائي (دعم) انكسر لتحت  ← بريكر بيعي (مقاومة)
       أوردر بلوك بيعي (مقاومة) انكسر لفوق ← بريكر شرائي (دعم)
  3. التفاعل: لما السعر يرجع يختبر البريكر (أطراف جسمه أو منتصفه) ويرتد منه ← فرصة مع الاتجاه الجديد.

البوت يرسل رسالة وحدة لكل بريكر: لما السعر يرجعله ويرتد منه (لمس الجسم + إغلاق برا بالاتجاه الصح).
حسابات ثابتة على الشموع المغلقة فقط (بدون كلفة ذكاء اصطناعي).
"""
from __future__ import annotations

from core.timefmt import hm as _hm

import json
from pathlib import Path

import pandas as pd

from core import ict
from core.notify import telegram_send
from core.sessions import BAGHDAD

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
STATE = REPORTS / "breakers.json"
DEFAULTS = {
    "enabled": True,
    "alerts": True,
    "lookback": 200,          # ندور على أوردر بلوكات خلال آخر 200 شمعة (يومين تقريبًا على M15)
    "impulse_atr": 1.2,       # الحركة العنيفة اللي تصنع الأوردر بلوك: جسم ≥ 1.2 × ATR
    "break_body_atr": 0.6,    # شمعة الكسر: جسم ≥ 0.6 × ATR وتسكّر خلف الأوردر بلوك
    "min_bars_after_break": 3,  # الاختبار لازم يجي بعد الكسر بـ 3 شموع على الأقل
    "max_dist_atr": 4.0,      # ما نهتم بالبريكرات البعيدة عن السعر
    "max_alerts_per_day": 6,
    "recent_hours": 2,
    "formed_alerts": True,    # رسالة عند تأكد تكوّن بريكر جديد (إغلاق شمعة الكسر)
}


def _cfg(cfg: dict) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("breaker") or {})}


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _closed(df: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    if len(df) < 2:
        return df
    delta = pd.Series(df.index[-20:]).diff().dropna().median()   # طول الشمعة (فجوة الويكند ما تأثر)
    return df[df.index + delta <= now]


def find_breakers(df: pd.DataFrame, c: dict, candidates: list | None = None) -> list[dict]:
    """كل البريكرات بآخر lookback شمعة، مع حالتها: نشط / انختبر وارتد / انلغى.
    candidates (اختياري): تُملأ بالأوردر بلوكات اللي ما انكسرت بعد (للمراقبة اللحظية)."""
    o, h, l, cl = df.open.values, df.high.values, df.low.values, df.close.values
    A = ict.atr(df).values
    n = len(df)
    start = max(2, n - c["lookback"])
    seen, out = set(), []
    for k in range(start, n - 1):
        body = cl[k] - o[k]
        rng = max(h[k] - l[k], 1e-9)
        if abs(body) < c["impulse_atr"] * A[k] or abs(body) / rng < 0.55:
            continue
        d = "bull" if body > 0 else "bear"
        ob = ict.find_order_block(df, k, d)
        if not ob or ob["i"] in seen:
            continue
        seen.add(ob["i"])
        i = ob["i"]
        b_top, b_bot = max(o[i], cl[i]), min(o[i], cl[i])      # جسم شمعة الأوردر بلوك
        top, bot = ob["top"], ob["bottom"]                       # كامل الشمعة بالفتايل
        # الكسر: شمعة بجسم صريح تسكّر خلف الأوردر بلوك (عكس دوره)
        brk = None
        for j in range(k + 1, n):
            bj = cl[j] - o[j]
            if d == "bull" and cl[j] < bot and bj < 0 and abs(bj) >= c["break_body_atr"] * A[j]:
                brk = j
                break
            if d == "bear" and cl[j] > top and bj > 0 and abs(bj) >= c["break_body_atr"] * A[j]:
                brk = j
                break
        if brk is None:
            if candidates is not None:
                candidates.append({"id": f"{df.index[i]:%Y%m%d%H%M}_{d}", "dir": d, "top": round(float(top), 2),
                                   "bot": round(float(bot), 2), "body_top": round(float(b_top), 2),
                                   "body_bot": round(float(b_bot), 2), "time": f"{df.index[i]:%m-%d %H:%M}"})
            continue
        role = "sell" if d == "bull" else "buy"   # بريكر بيعي (مقاومة) أو شرائي (دعم)
        bb = {"id": f"{df.index[brk]:%Y%m%d%H%M}_{role}", "role": role, "ob_time": df.index[i],
              "break_time": df.index[brk], "body_top": round(float(b_top), 2), "body_bot": round(float(b_bot), 2),
              "mid": round(float((b_top + b_bot) / 2), 2), "top": round(float(top), 2), "bot": round(float(bot), 2),
              "status": "active", "event_i": None}
        # بعد الكسر: هل رجع السعر واختبره؟ هل ارتد؟ هل انلغى (سكّر خلفه من الجهة الثانية)؟
        for j in range(brk + c["min_bars_after_break"], n):
            if role == "sell":
                if cl[j] > top:
                    bb.update(status="invalid", event_i=j)
                    break
                if h[j] >= b_bot and cl[j] < b_bot:      # لمس الجسم وسكّر تحته = رفض
                    bb.update(status="reacted", event_i=j, touch=float(h[j]))
                    break
            else:
                if cl[j] < bot:
                    bb.update(status="invalid", event_i=j)
                    break
                if l[j] <= b_top and cl[j] > b_top:
                    bb.update(status="reacted", event_i=j, touch=float(l[j]))
                    break
        out.append(bb)
    return out


def message(bb: dict, df: pd.DataFrame, cfg: dict, levels: list) -> str:
    from agents.bias import alignment, load as load_bias
    j = bb["event_i"]
    sell = bb["role"] == "sell"
    trade_ar = "بيع" if sell else "شراء"
    lines = [f"🧱 بريكر بلوك — {trade_ar} محتمل",
             "(بريكر بلوك = منطقة كانت دعماً ثم كُسرت فصارت مقاومة، أو العكس)",
             f"ماذا حدث؟ المنطقة {bb['body_bot']:.2f}-{bb['body_top']:.2f} كانت "
             f"{'دعماً' if sell else 'مقاومة'} وكُسرت الساعة {_hm(pd.Timestamp(bb['break_time']))}، "
             f"فصارت {'مقاومة' if sell else 'دعماً'}. ثم عاد السعر إليها الساعة {_hm(df.index[j])} "
             f"وارتد منها {'نزولاً' if sell else 'صعوداً'}."]
    tside = "low" if sell else "high"
    price = float(df.close.iloc[-1])
    tg = [(x["label"], x["price"]) for x in levels if x.get("side") == tside and x.get("status") == "intact"
          and ((x["price"] < price) if sell else (x["price"] > price))]
    # قواعدك الإلزامية: OTE على موجة الكسر (0.705 لازم يقع على جسم البريكر) + دقائق الماكرو عند الرجوع
    from core.ote import in_macro, ote_check
    bt = pd.Timestamp(bb["break_time"])
    bi = int(df.index.searchsorted(bt))
    a0 = max(0, bi - 8)
    if sell:
        leg_hi, leg_lo = float(df.high.values[a0:j].max()), float(df.low.values[bi:j].min() if j > bi else df.low.values[bi])
    else:
        leg_lo, leg_hi = float(df.low.values[a0:j].min()), float(df.high.values[bi:j].max() if j > bi else df.high.values[bi])
    ote = ote_check(bb["role"], leg_hi, leg_lo, [(bb["body_bot"], bb["body_top"], "جسم البريكر")], tol=0.3)
    macro = in_macro(df.index[j], df.index[j] + pd.Timedelta(minutes=15))
    block = (f"شرط OTE غير متحقق: {ote['why']}" if not ote["ok"] else
             "الرجوع للبريكر صار خارج دقائق الماكرو" if macro is None else None)
    if ote.get("zone"):
        lines.append(f"فيبوناتشي OTE: {ote['zone'][0]}-{ote['zone'][1]}"
                     + (f" · ماكرو {_hm(macro[0])}-{_hm(macro[1])}" if macro else ""))
    if block:
        lines += ["", f"⛔ لا دخول: {block}.", "هذا تنبيه للمتابعة والتعلم فقط، وليس توصية."]
    try:
        if block:
            raise ValueError("blocked")
        from core.risk import build_trade_plan
        plan = build_trade_plan(bb["role"], ote["entry"], bb["top"] if sell else bb["bot"],
                                1.0 + (cfg.get("risk") or {}).get("assumed_spread", 0.3), tg, cfg["risk"])
        tp = plan["targets"][0]
        from agents import outcomes
        outcomes.add("breaker", bb["role"], plan["entry"], plan["sl"], tp["price"], df.index[-1],
                     f"{bb['body_bot']:.2f}-{bb['body_top']:.2f}")
        from core.glossary import trade_lines
        lines += [""] + trade_lines(bb["role"], plan["entry"], plan["sl"], tp["price"], tp["rr"],
                                    plan["size"]["lot"] if plan["size"]["lot"] > 0 else None, near=True)
    except Exception:
        pass
    al = alignment(bb["role"], load_bias())
    if al:
        lines.append(al)
    lines += ["", "مهم: ضع وقف الخسارة دائماً. الأفضل أن تكون الصفقة مع اتجاه اليوم وفي جلسة لندن أو نيويورك."]
    return "\n".join(lines)


def run(cfg: dict, df: pd.DataFrame | None, now: pd.Timestamp | None = None, send: bool = True) -> str:
    c = _cfg(cfg)
    if not c["enabled"] or df is None or len(df) < 60:
        return "off"
    now = (now or pd.Timestamp.now(tz=BAGHDAD)).tz_convert(BAGHDAD)
    df = _closed(df, now)
    cands: list = []
    bbs = find_breakers(df, c, cands)
    st = _load()
    first = "alerted" not in st
    alerted = set(st.get("alerted", []))
    today = f"{now:%Y-%m-%d}"
    count = st.get("count", {}) if st.get("count", {}).get("date") == today else {"date": today, "n": 0}
    price = float(df.close.iloc[-1])
    a = float(ict.atr(df).iloc[-1])
    try:
        from agents.session_watch import LEVELS_JSON
        lv = json.loads(LEVELS_JSON.read_text(encoding="utf-8")).get("raw", [])
    except Exception:
        lv = []
    msgs, used, hls = [], set(), []
    for bb in bbs:
        if bb["status"] != "reacted" or bb["id"] in alerted:
            continue
        alerted.add(bb["id"])
        t = df.index[bb["event_i"]]
        if first or now - t > pd.Timedelta(hours=c["recent_hours"]) or abs(bb["mid"] - price) > c["max_dist_atr"] * a:
            continue
        if (bb["role"], bb["event_i"]) in used:
            continue  # نفس شمعة الارتداد على بريكرين متداخلين → رسالة وحدة
        used.add((bb["role"], bb["event_i"]))
        msgs.append(message(bb, df, cfg, lv))
        hls.append((bb["body_bot"], bb["body_top"], "بريكر بلوك"))
    active = [b for b in bbs if b["status"] == "active" and abs(b["mid"] - price) <= c["max_dist_atr"] * a]
    # بعد التحقق: تأكد تكوّن بريكر جديد (شمعة الكسر سكّرت)
    first_formed = "formed" not in st
    formed = set(st.get("formed", []))
    if c["formed_alerts"]:
        for b in bbs:
            if b["status"] != "active" or b["id"] in formed:
                continue
            formed.add(b["id"])
            if first or first_formed or now - pd.Timestamp(b["break_time"]) > pd.Timedelta(minutes=45):
                continue
            if abs(b["mid"] - price) > c["max_dist_atr"] * a:
                continue
            sell = b["role"] == "sell"
            hls.insert(0, (b["body_bot"], b["body_top"], "بريكر جديد"))
            msgs.insert(0, "\n".join([
                f"🧱 تكوّن بريكر بلوك {'بيعي' if sell else 'شرائي'} جديد",
                "(بريكر بلوك = منطقة كانت دعماً ثم كُسرت فصارت مقاومة، أو العكس)",
                f"ماذا حدث؟ شمعة الساعة {_hm(pd.Timestamp(b['break_time']))} أُغلقت بقوة "
                f"{'تحت' if sell else 'فوق'} المنطقة {b['body_bot']:.2f}-{b['body_top']:.2f}، "
                f"فصارت هذه المنطقة {'مقاومة' if sell else 'دعماً'}.",
                f"ماذا يعني؟ إذا عاد السعر إليها فقد {'يرتد نزولاً (فرصة بيع)' if sell else 'يرتد صعوداً (فرصة شراء)'}.",
                "ماذا أفعل الآن؟ لا شيء. سيصلك تنبيه عند الاقتراب منها وعند ملامستها."]))
    sent = 0
    if send and c["alerts"]:
        from agents.snap import snap
        for i, m in enumerate(msgs):
            if count["n"] >= c["max_alerts_per_day"]:
                break
            if telegram_send(cfg, m, snap(df, price, hls[i] if i < len(hls) else None)):
                count["n"] += 1
                sent += 1
    REPORTS.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({
        "alerted": sorted(alerted)[-200:], "count": count, "formed": sorted(formed)[-200:],
        "atr": round(a, 2), "price": round(price, 2), "updated": f"{now:%Y-%m-%d %H:%M}",
        "active": [{"id": b["id"], "role": b["role"], "zone": f"{b['body_bot']}-{b['body_top']}", "mid": b["mid"],
                    "body_bot": b["body_bot"], "body_top": b["body_top"], "top": b["top"], "bot": b["bot"],
                    "broken_at": f"{pd.Timestamp(b['break_time']):%m-%d %H:%M}"} for b in active[-6:]],
        "candidates": [x for x in cands if min(abs(x["top"] - price), abs(x["bot"] - price)) <= c["max_dist_atr"] * a][-8:],
    }, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if not send:
        return "\n\n".join(msgs) if msgs else f"{len(bbs)} breakers ({len(active)} active), no new reaction"
    return f"{len(active)} active breakers, {sent} alerts sent" if sent else f"{len(active)} active breakers, no new reaction"


def active_text() -> str:
    try:
        j = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return ""
    return "\n".join(f"- بريكر {'بيعي (مقاومة)' if b['role'] == 'sell' else 'شرائي (دعم)'} {b['zone']} "
                     f"(منتصفه {b['mid']}) — كُسر {b['broken_at']}" for b in j.get("active", []))
