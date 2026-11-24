"""
نظام أوس — كسر قوي لمستوى ثم إعادة اختبار.

المستويات (كلها من شموع مغلقة فقط):
  دعم/مقاومة   : قمم وقيعان سوينغ على شموع الساعة (3 شموع من كل جهة) في آخر 100 ساعة؛
                  اثنان أو أكثر ضمن 0.10% من السعر = مستوى.
  قمم/قيعان متساوية : قمتان (أو قاعان) ضمن 0.05% = منطقة سيولة.
  قمم وقيعان الجلسات : آخر جلسة مكتملة لآسيا (7م-3ص نيويورك)، لندن (3ص-8ص)، نيويورك (8ص-5م).
  المستوى يبقى فعّالاً ما دام السعر ما أغلق عبره منذ آخر لمسة؛ أول كسر فقط هو المحسوب.

الكسر القوي : شمعة ساعة تغلق عبر المستوى، جسمها 0.6 من ATR الساعة على الأقل ونصف مداها على الأقل.
              (الذهب بلا حجم تداول حقيقي في بياناتنا، فالقوة تُقاس بالجسم فقط.)
الدخول     : خلال 12 ساعة بعد الكسر، شمعة 15 دقيقة تلمس المستوى (ضمن 0.15 ATR) وتغلق راجعة
              باتجاه الكسر = دخول على إغلاقها. إغلاق 0.25 ATR خلف المستوى يلغي الفرصة.
الوقف      : خلف المستوى بنصف ATR. الخروج مرحلي مثل باقي الأنظمة (core/stages.py).
صفقة واحدة بنفس الوقت، ومهلة 48 ساعة تداول.

scan() بلا حالة محفوظة: تعيد الحساب من نافذة الشموع كل مرة، فنتيجة البوت الحي تطابق الفحص التاريخي.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from agents.score_log import FMT, LATE_MIN, _hm, _track, _ts
from core.sessions import BAGHDAD, NEW_YORK

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "aws_log.json"
K, LOOK = 3, 100
TOL_SR, TOL_EQ = 0.0010, 0.0005
BODY_ATR, BODY_RANGE = 0.6, 0.5
WAIT = 48
TOUCH, FAIL, BUF, FAR = 0.15, 0.25, 0.5, 1.0
MIN_BARS = 600
NEAR_MAX, NEAR_MIN = 6, 20
KIND_AR = {"sr": "دعم/مقاومة", "eqh": "قمم متساوية", "eql": "قيعان متساوية",
           "asia_h": "قمة جلسة آسيا", "asia_l": "قاع جلسة آسيا", "lon_h": "قمة جلسة لندن",
           "lon_l": "قاع جلسة لندن", "ny_h": "قمة جلسة نيويورك", "ny_l": "قاع جلسة نيويورك"}
TAG = "🔍 قيد المراجعة — اختباره على 22 شهراً سلبي (527 صفقة، -0.09R للصفقة)."


def _load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(st: dict) -> None:
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def _h1(m15: pd.DataFrame) -> pd.DataFrame:
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    r = m15[["open", "high", "low", "close"]].resample("1h").agg(agg).dropna()
    end = m15.index[-1] + pd.Timedelta(minutes=15)
    return r[r.index + pd.Timedelta(hours=1) <= end].iloc[1:]      # أول ساعة قد تكون ناقصة


def _ns(index) -> np.ndarray:
    """وقت الفهرس بالنانوثانية UTC مهما كانت دقة pandas."""
    return index.tz_convert("UTC").tz_localize(None).values.astype("datetime64[ns]").astype("int64")


def _session(hour: int) -> str:
    if hour >= 19 or hour < 3:
        return "asia"
    if hour < 8:
        return "lon"
    return "ny" if hour < 17 else ""


def _clusters(sw: list, price: float) -> list:
    """sw = [(السعر، نوع h/l، رقم الشمعة)] -> [(المستوى، النوع، آخر لمسة)]."""
    out, grp = [], []
    for s in sorted(sw) + [None]:
        if s is not None and (not grp or s[0] - grp[0][0] <= TOL_SR * price):
            grp.append(s)
            continue
        if len(grp) >= 2:
            last = max(g[2] for g in grp)
            hs = [g[0] for g in grp if g[1] == "h"]
            ls = [g[0] for g in grp if g[1] == "l"]
            if len(hs) >= 2 and max(hs) - min(hs) <= TOL_EQ * price:
                out.append((max(hs), "eqh", last))
            elif len(ls) >= 2 and max(ls) - min(ls) <= TOL_EQ * price:
                out.append((min(ls), "eql", last))
            else:
                out.append((sum(g[0] for g in grp) / len(grp), "sr", last))
        grp = [s] if s is not None else []
    return out


def scan(m15: pd.DataFrame, weak: bool = False) -> tuple:
    """يرجّع (الإشارات، الفرص المنتظرة لإعادة الاختبار، المستويات الفعّالة الآن). سببي بالكامل."""
    h1 = _h1(m15)
    n = len(h1)
    if n < LOOK + 20:
        return [], [], []
    ho, hh, hl, hc = (h1[c].values.astype(float) for c in ("open", "high", "low", "close"))
    pc = np.roll(hc, 1)
    tr = np.maximum(hh - hl, np.maximum(np.abs(hh - pc), np.abs(hl - pc)))
    tr[0] = hh[0] - hl[0]
    atr = pd.Series(tr).rolling(14).mean().values
    h_close = _ns(h1.index + pd.Timedelta(hours=1))                # وقت إغلاق كل شمعة ساعة
    swings = []                                                       # (رقم التأكيد، السعر، النوع، رقم الشمعة)
    for i in range(K, n - K):
        if hh[i] > hh[i - K:i].max() and hh[i] >= hh[i + 1:i + K + 1].max():
            swings.append((i + K, float(hh[i]), "h", i))
        if hl[i] < hl[i - K:i].min() and hl[i] <= hl[i + 1:i + K + 1].min():
            swings.append((i + K, float(hl[i]), "l", i))

    mo, mh, ml, mc = (m15[c].values.astype(float) for c in ("open", "high", "low", "close"))
    m_open = _ns(m15.index)
    m_close = _ns(m15.index + pd.Timedelta(minutes=15))
    hours = m15.index.tz_convert(NEW_YORK).hour
    gap = pd.Timedelta(hours=4).value

    sess, cur, first = {}, None, True      # sess[name] = (أعلى، أدنى، وقت النهاية)
    sp, win = 0, []                        # نافذة السوينغات المؤكدة داخل آخر LOOK شمعة
    levels, pend, sigs = [], [], []
    j = -1                                 # آخر شمعة ساعة مغلقة
    for i in range(len(mc)):
        lab = _session(int(hours[i]))
        if cur is not None and (lab != cur[0] or m_open[i] - cur[3] > gap):
            if cur[0] and not first:
                sess[cur[0]] = (cur[1], cur[2], cur[3])
            first, cur = False, None
        if cur is None:
            cur = [lab, mh[i], ml[i], m_close[i]]
        else:
            cur[1], cur[2], cur[3] = max(cur[1], mh[i]), min(cur[2], ml[i]), m_close[i]

        keep = []                                                     # إعادة الاختبار للفرص المولودة قبل هذه الشمعة
        for p in pend:
            s, L, a = p["side"], p["level"], p["atr"]
            if m_open[i] < p["born"]:
                keep.append(p)
            elif (mc[i] < L - FAIL * a) if s > 0 else (mc[i] > L + FAIL * a):
                pass
            elif ((ml[i] <= L + TOUCH * a and mc[i] > L and mc[i] > mo[i]) if s > 0 else
                  (mh[i] >= L - TOUCH * a and mc[i] < L and mc[i] < mo[i])):
                if abs(mc[i] - L) <= FAR * a:
                    sigs.append({"t": pd.Timestamp(m_close[i], tz="UTC").tz_convert(BAGHDAD), "side": s,
                                 "entry": float(mc[i]), "sl": float(L - s * BUF * a), "atr": float(a),
                                 "level": float(L), "kind": p["kind"], "strong": p["strong"],
                                 "break_t": pd.Timestamp(p["born"], tz="UTC").tz_convert(BAGHDAD)})
            elif i - p["i"] < WAIT:
                keep.append(p)
        pend = keep

        while j + 1 < n and h_close[j + 1] <= m_close[i]:             # شمعة ساعة أغلقت الآن
            j += 1
            a = atr[j]
            if j >= LOOK and a == a and a > 0:
                body, rng = abs(hc[j] - ho[j]), hh[j] - hl[j]
                strong = body >= BODY_ATR * a and body >= BODY_RANGE * rng
                for L, kind in levels:                                # مستويات معروفة قبل شمعة الكسر
                    s = 1 if hc[j - 1] < L < hc[j] else (-1 if hc[j - 1] > L > hc[j] else 0)
                    if s and (strong or weak) and (hc[j] - ho[j]) * s > 0:
                        pend.append({"side": s, "level": L, "kind": kind, "atr": float(a), "strong": bool(strong),
                                     "born": int(h_close[j]), "i": i})
            if j >= LOOK:
                px, cand = hc[j], []
                for name in [x for x in ("asia", "lon", "ny") if x in sess]:   # ترتيب ثابت
                    shi, slo, send = sess[name]
                    k0 = int(np.searchsorted(h_close, send, side="right"))    # أول شمعة ساعة أغلقت بعد الجلسة
                    cand += [(shi, name + "_h", k0 - 1), (slo, name + "_l", k0 - 1)]
                while sp < len(swings) and swings[sp][0] <= j:
                    win.append(swings[sp])
                    sp += 1
                win = [w for w in win if w[3] >= j - LOOK]
                cand += _clusters([(w[1], w[2], w[3]) for w in win], px)
                levels = []
                for L, kind, last in cand:
                    seg = hc[last + 1:j + 1]
                    if len(seg) and not (seg.min() > L or seg.max() < L):
                        continue                                      # السعر أغلق عبره منذ آخر لمسة
                    if all(abs(L - x) > TOL_EQ * px for x, _ in levels):
                        levels.append((float(L), kind))
    out_p = [{"side": p["side"], "level": round(p["level"], 2), "kind": p["kind"], "strong": p["strong"],
              "break_t": pd.Timestamp(p["born"], tz="UTC").tz_convert(BAGHDAD).strftime(FMT)} for p in pend]
    return sigs, out_p, [(round(L, 2), k) for L, k in sorted(levels)]


def update(data: dict, now: pd.Timestamp | None = None) -> str:
    """تُستدعى بعد كل تحليل (كل 15 دقيقة). لا ترسل أي شيء."""
    m15 = (data or {}).get("entry")
    if m15 is None or len(m15) < MIN_BARS:
        return "no data"
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    st = _load()
    st.setdefault("since", now.strftime("%Y-%m-%d"))
    st.setdefault("trades", [])
    st.setdefault("skipped", {"busy": 0, "late": 0})
    was = st.get("open")
    note = _track(st, m15)
    if was and not st.get("open") and st["trades"]:
        st["trades"][-1].update({k: was.get(k) for k in ("level", "kind")})
    bar = m15.index[-1].strftime(FMT)
    if bar != st.get("bar"):
        first_run = st.get("bar") is None
        sigs, pend, levels = scan(m15)
        end = m15.index[-1] + pd.Timedelta(minutes=15)
        st.update({"bar": bar, "price": round(float(m15.close.iloc[-1]), 2), "levels": levels,
                   "pending": [p for p in pend if p["strong"]]})
        for sg in [s for s in sigs if s["t"] == end and s["strong"]]:
            if first_run:
                break
            side = "buy" if sg["side"] > 0 else "sell"
            if (now - sg["t"]) > pd.Timedelta(minutes=LATE_MIN):
                st["skipped"]["late"] += 1
                note += ", signal skipped (late)"
            elif st.get("open"):
                st["skipped"]["busy"] += 1
                note += ", signal skipped (busy)"
            else:
                e, sl = round(sg["entry"], 2), round(sg["sl"], 2)
                d = abs(e - sl)
                st["open"] = {"t": sg["t"].strftime(FMT), "side": side, "entry": e, "sl": sl,
                              "tp": round(e + sg["side"] * 2 * d, 2), "atr": round(sg["atr"], 2), "score": 0,
                              "bars": 0, "checked": sg["t"].strftime(FMT), "level": round(sg["level"], 2),
                              "kind": sg["kind"],
                              "why": f"كسر {KIND_AR.get(sg['kind'], sg['kind'])} {round(sg['level'], 2)} ثم إعادة اختبار"}
                note += f", paper {side} opened"
    _save(st)
    return f"aws levels {len(st.get('levels', []))} pending {len(st.get('pending', []))}" + note


def break_msgs(seen, now: pd.Timestamp | None = None) -> tuple:
    """تنبيه «كسر مؤكد — ننتظر إعادة الاختبار» للفرص الطازجة فقط."""
    now = now or pd.Timestamp.now(tz=BAGHDAD)
    day = now.strftime("%Y-%m-%d")
    used = sum(1 for k in seen if str(k).startswith("near|aws|" + day))
    msgs, keys = [], []
    for p in _load().get("pending") or []:
        k = "near|aws|%s|%s" % (p.get("break_t"), p.get("level"))
        if k in seen or used + len(keys) >= NEAR_MAX:
            continue
        if (now - _ts(p["break_t"])) > pd.Timedelta(minutes=NEAR_MIN):
            continue
        up = p.get("side", 0) > 0
        keys.append(k)
        msgs.append("\n".join([
            "⏳ كسر مؤكد — نظام أوس",
            "انكسر مستوى %s %s %s بشمعة ساعة قوية." % (KIND_AR.get(p.get("kind"), ""), p.get("level"),
                                                       "صعوداً" if up else "نزولاً"),
            "ننتظر رجوع السعر للمستوى وارتداده، وبعدها يجي إشعار دخول %s." % ("شراء" if up else "بيع"),
            "راقب فقط — لا تدخل قبل إشعار الدخول."]))
    return msgs, keys


def _when(s: str) -> str:
    t = _ts(s)
    return f"{t:%m-%d} {_hm(t)}"


def summary_text() -> str:
    st = _load()
    if not st.get("bar"):
        return "🧭 نظام أوس: لم يبدأ التسجيل بعد (يبدأ مع أول شمعة والسوق مفتوح)."
    px = st.get("price") or 0
    L = ["🧭 نظام أوس — كسر قوي لمستوى ثم إعادة اختبار", TAG, "",
         f"السعر {px} · آخر تحديث {_when(st['bar'])} بغداد · بدأ التسجيل {st.get('since', '')}"]
    lv = sorted(st.get("levels") or [], key=lambda x: abs(x[0] - px))[:8]
    if lv:
        L += ["", "أقرب المستويات الفعّالة:"]
        L += [f"- {v}  {KIND_AR.get(k, k)}  ({'فوق' if v > px else 'تحت'} السعر بـ {abs(v - px):.1f}$)" for v, k in sorted(lv)]
    pd_ = st.get("pending") or []
    if pd_:
        L += ["", "كسر مؤكد بانتظار إعادة الاختبار:"]
        L += [f"- {KIND_AR.get(p['kind'], p['kind'])} {p['level']} ← ننتظر دخول {'شراء' if p['side'] > 0 else 'بيع'} "
              f"(انكسر {_when(p['break_t'])})" for p in pd_]
    op = st.get("open")
    if op:
        L += ["", f"صفقة افتراضية مفتوحة: {'شراء' if op['side'] == 'buy' else 'بيع'} من {op['entry']} "
                  f"(فُتحت {_when(op['t'])}) · الوقف الآن {op['sl']} · {op.get('why', '')}"]
    tr = st.get("trades", [])
    w = sum(t["result"] == "win" for t in tr)
    lo = sum(t["result"] == "loss" for t in tr)
    tot = sum(t["R"] for t in tr)
    L += ["", f"الصفقات المنتهية: {len(tr)} · ربح {w} · خسارة {lo} · انتهت مهلتها {len(tr) - w - lo}"]
    if tr:
        L.append(f"المجموع {tot:+.1f}R · المعدل {tot / len(tr):+.2f}R للصفقة")
        ar = {"win": "ربح ✅", "loss": "خسارة 🛑", "timeout": "انتهت المهلة ⏱"}
        L.append("آخر الصفقات:")
        for t in tr[-5:]:
            L.append(f"- {_when(t['t'])}: {'شراء' if t['side'] == 'buy' else 'بيع'} من {t['entry']} ← {ar[t['result']]} ({t['R']:+.2f}R)")
    sk = st.get("skipped", {})
    if sum(sk.values()):
        L.append(f"إشارات لم تُفتح لها صفقة: {sum(sk.values())} (صفقة أخرى مفتوحة {sk.get('busy', 0)}، البوت كان متوقفاً {sk.get('late', 0)})")
    L += ["", "• تجربة فقط وليست توصية — ديمو."]
    return "\n".join(L)
