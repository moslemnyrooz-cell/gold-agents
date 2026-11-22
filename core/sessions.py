"""
الجلسات الزمنية (الخطوة 4 من التشيك ليست) — بأوقات المتداول نفسه، بتوقيت بغداد (ثابت، بغداد ما تغيّر ساعتها).

  CBDR      02:00 - 08:00   (رينج البنوك المركزية — تجميع سيولة)
  آسيا      09:00 - 12:00   (تكوين القاعدة/الرينج)
  لندن      14:00 - 17:00   (Killzone — وقت الكسر الوهمي والدخول)
  نيويورك   17:00 - 19:00   (Killzone)

تنعدّل من config: session_watch.sessions (نفس الأوقات تُستخدم للتنبيهات وللخطوة 4).
"""
from __future__ import annotations

from datetime import time
from zoneinfo import ZoneInfo

import pandas as pd

BAGHDAD = ZoneInfo("Asia/Baghdad")
NEW_YORK = ZoneInfo("America/New_York")

DEFAULT_SESSIONS = {
    # name: (start, end) بتوقيت بغداد
    "cbdr": ("02:00", "08:00"),
    "asia": ("09:00", "12:00"),
    "london_kz": ("14:00", "17:00"),
    "ny_kz": ("17:00", "19:00"),
}

SESSION_AR = {
    "cbdr": "CBDR (تجميع سيولة)",
    "asia": "جلسة آسيا (تكوين القاعدة)",
    "london_kz": "افتتاح لندن (Killzone)",
    "ny_kz": "افتتاح نيويورك (Killzone)",
    "other": "خارج الجلسات الرئيسية",
}


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _in_window(t: time, start: time, end: time) -> bool:
    if start < end:
        return start <= t < end
    # نافذة تعبر منتصف الليل مثل 20:00-00:00
    return t >= start or t < end


def set_sessions(cfg: dict) -> None:
    """ياخذ الأوقات من config (session_watch.sessions) حتى التنبيهات والخطوة 4 يمشون على نفس الوقت."""
    user = ((cfg or {}).get("session_watch") or {}).get("sessions") or {}
    keymap = {"cbdr": "cbdr", "asia": "asia", "london": "london_kz", "ny": "ny_kz"}
    for k, v in user.items():
        if k in keymap and isinstance(v, (list, tuple)) and len(v) == 2:
            DEFAULT_SESSIONS[keymap[k]] = (str(v[0]), str(v[1]))


def session_of(ts: pd.Timestamp, sessions: dict | None = None) -> str:
    sessions = sessions or DEFAULT_SESSIONS
    bg = ts.tz_convert(BAGHDAD).time()
    for name, (a, b) in sessions.items():
        if _in_window(bg, _t(a), _t(b)):
            return name
    return "other"


def label_sessions(df: pd.DataFrame, sessions: dict | None = None) -> pd.Series:
    return pd.Series([session_of(ts, sessions) for ts in df.index], index=df.index)


def is_market_closed(ts: pd.Timestamp) -> bool:
    """الذهب يغلق من الجمعة 17:00 حتى الأحد 18:00 بتوقيت نيويورك."""
    ny = ts.tz_convert(NEW_YORK)
    wd, h = ny.weekday(), ny.hour
    return (wd == 4 and h >= 17) or wd == 5 or (wd == 6 and h < 18)


def session_windows_baghdad(day: pd.Timestamp, sessions: dict | None = None) -> dict:
    """يرجع أوقات الجلسات لليوم المعطى بتوقيت بغداد (للعرض في التقارير)."""
    sessions = sessions or DEFAULT_SESSIONS
    out = {}
    base = day.tz_convert(BAGHDAD).normalize()
    for name, (a, b) in sessions.items():
        s = base + pd.Timedelta(hours=_t(a).hour, minutes=_t(a).minute)
        e = base + pd.Timedelta(hours=_t(b).hour, minutes=_t(b).minute)
        if e <= s:
            e += pd.Timedelta(days=1)
        out[name] = (s.tz_convert(BAGHDAD).strftime("%H:%M"), e.tz_convert(BAGHDAD).strftime("%H:%M"))
    return out


def asia_ranges(df: pd.DataFrame, sessions: dict | None = None, name: str = "asia") -> list[dict]:
    """قمة وقاع كل رينج آسيا (أو CBDR مع name="cbdr") — من أهم مناطق السيولة اليومية."""
    labels = label_sessions(df, sessions)
    out = []
    cur = None
    for ts, lab in labels.items():
        if lab == name:
            if cur is None:
                cur = {"start": ts, "end": ts, "high": float(df.at[ts, "high"]), "low": float(df.at[ts, "low"])}
            else:
                cur["end"] = ts
                cur["high"] = max(cur["high"], float(df.at[ts, "high"]))
                cur["low"] = min(cur["low"], float(df.at[ts, "low"]))
        elif cur is not None:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return out
