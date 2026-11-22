"""
مصادر البيانات (إيجنت البيانات يستخدم هذا الملف).

- twelvedata : مجاني (8 طلبات/دقيقة، 800/يوم) — سهل للبداية.
- mt5        : أسعار وسيطك الفعلية من MetaTrader 5 (ويندوز فقط) — الأفضل لحساب الوقف والدخول.
- csv        : ملفات محفوظة للاختبار والباك تست.

TradingView نفسه لا يوفر API رسمي لسحب الشموع، لذلك الربط معه يكون عبر التنبيهات (Webhook)
انظر webhook_server.py و tradingview/ICT_Liquidity_Gold.pine
"""
from __future__ import annotations

import pandas as pd
import requests

from .sessions import BAGHDAD, is_market_closed

TD_URL = "https://api.twelvedata.com/time_series"

TF_TO_TD = {"M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
            "H1": "1h", "H4": "4h", "D1": "1day"}
TF_TO_PANDAS = {"M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
                "H1": "1h", "H4": "4h", "D1": "1D"}


def _clean(df: pd.DataFrame, intraday: bool = True) -> pd.DataFrame:
    df = df[["open", "high", "low", "close"]].astype(float).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if intraday:
        df = df[[not is_market_closed(ts) for ts in df.index]]
    else:
        df = df[(df.high - df.low) > 0.001 * df.close]  # يحذف أيام العطلة المسطحة
    return df


def fetch_twelvedata(symbol: str, tf: str, bars: int, api_key: str) -> pd.DataFrame:
    params = {"symbol": symbol, "interval": TF_TO_TD[tf], "outputsize": bars,
              "apikey": api_key, "timezone": "Asia/Baghdad", "order": "ASC", "format": "JSON"}
    try:
        r = requests.get(TD_URL, params=params, timeout=30)
    except requests.RequestException as ex:  # لا نطبع الرابط لأنه يحتوي المفتاح
        raise RuntimeError(f"Twelve Data connection failed ({type(ex).__name__})") from None
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code != 200 or j.get("status") == "error":
        code = j.get("code", r.status_code)
        hint = " — check twelvedata_api_key in config.yaml" if code in (401, 403) else ""
        raise RuntimeError(f"Twelve Data error {code}: {j.get('message', r.reason)[:120]}{hint}")
    df = pd.DataFrame(j["values"])
    df.index = pd.to_datetime(df.pop("datetime")).dt.tz_localize(BAGHDAD)
    df = _clean(df, intraday=(tf != "D1"))
    if df.empty:
        raise RuntimeError("no trading candles in this range (weekend?) - request more bars")
    return df


MT5_TF = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15", "M30": "TIMEFRAME_M30",
          "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "D1": "TIMEFRAME_D1"}


def _mt5_offset(mt5, symbol: str, setting) -> float:
    """
    فرق ساعة سيرفر الوسيط عن UTC. "auto" = نحسبه من آخر سعر وصل (يعمل فقط والسوق مفتوح)،
    وإذا السوق مغلق نستخدم آخر قيمة محسوبة أو 2.
    """
    import time as _t
    import json as _j
    from pathlib import Path
    if setting != "auto":
        return float(setting)
    cache = Path(__file__).resolve().parent.parent / "reports" / ".mt5_offset.json"
    now = pd.Timestamp.now(tz="UTC")
    tick = mt5.symbol_info_tick(symbol)
    if tick is not None and getattr(tick, "time", None) and not is_market_closed(now):
        diff = (tick.time - _t.time()) / 3600
        guess = float(round(diff))          # الوسطاء يستعملون ساعات كاملة
        if abs(diff - guess) < 0.25 and -12 <= guess <= 14:
            cache.parent.mkdir(exist_ok=True)
            cache.write_text(_j.dumps({"offset": guess}))
            return guess
    if cache.exists():
        return _j.loads(cache.read_text())["offset"]
    return 2.0


def server_dt(mt5, symbol: str, ts: pd.Timestamp, setting="auto"):
    """تحويل وقت (بغداد/UTC) إلى ساعة سيرفر MT5 — أوقات الصفقات بالتاريخ تنحفظ بساعة السيرفر."""
    off = _mt5_offset(mt5, symbol, setting)
    return (ts.tz_convert("UTC") + pd.Timedelta(hours=off)).to_pydatetime()   # ساعة السيرفر معلّمة كـ UTC (نفس طريقة MT5)


def fetch_mt5(symbol: str, tf: str, bars: int, server_utc_offset_hours="auto") -> pd.DataFrame:
    """يحتاج: pip install MetaTrader5 + منصة MT5 مفتوحة ومسجل دخول (ويندوز)."""
    import MetaTrader5 as mt5  # noqa: import داخل الدالة لأن المكتبة ويندوز فقط

    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    server_utc_offset_hours = _mt5_offset(mt5, symbol, server_utc_offset_hours)
    rates = mt5.copy_rates_from_pos(symbol, getattr(mt5, MT5_TF[tf]), 0, bars)
    if rates is None:
        raise RuntimeError(f"MT5 no data for {symbol}: {mt5.last_error()}")
    df = pd.DataFrame(rates)
    # وقت MT5 = ساعة السيرفر وليست بغداد → نحوله لـ UTC ثم بغداد
    utc = pd.to_datetime(df["time"] - int(server_utc_offset_hours * 3600), unit="s", utc=True)
    df.index = utc.dt.tz_convert(BAGHDAD)
    return _clean(df, intraday=(tf != "D1"))


def mt5_tick(symbol: str) -> dict | None:
    try:
        import MetaTrader5 as mt5
        t = mt5.symbol_info_tick(symbol)
        info = mt5.symbol_info(symbol)
        return {"bid": t.bid, "ask": t.ask, "spread": round(t.ask - t.bid, 2),
                "contract_size": info.trade_contract_size}
    except Exception:
        return None


def load_csv(path: str, tz: str = "Asia/Baghdad", intraday: bool = True) -> pd.DataFrame:
    df = pd.read_csv(path)
    col = "datetime" if "datetime" in df.columns else df.columns[0]
    idx = pd.to_datetime(df.pop(col))
    df.index = idx.dt.tz_localize(tz) if idx.dt.tz is None else idx.dt.tz_convert(BAGHDAD)
    df.index = df.index.tz_convert(BAGHDAD)
    return _clean(df, intraday=intraday)


def resample(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """تحويل فريم صغير إلى أكبر (مثلاً M15 → H1/H4). الشموع الأربع ساعات تبدأ بتوقيت نيويورك 18:00 مثل TradingView تقريبًا."""
    rule = TF_TO_PANDAS[tf]
    ny = df.tz_convert("America/New_York")
    offset = "18h" if tf == "H4" else None
    out = ny.resample(rule, offset=offset, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return out.tz_convert(BAGHDAD)


def get_candles(cfg: dict, tf: str, bars: int) -> pd.DataFrame:
    src = cfg["data"]["source"]
    sym = cfg["data"]["symbol"]
    if src == "twelvedata":
        return fetch_twelvedata(sym, tf, bars, str(cfg["data"]["twelvedata_api_key"]).strip())
    if src == "mt5":
        return fetch_mt5(cfg["data"].get("mt5_symbol", "XAUUSD"), tf, bars,
                         cfg["data"].get("mt5_server_utc_offset", "auto"))
    if src == "csv":
        files = cfg["data"]["csv"]
        if tf in files:
            return load_csv(files[tf], intraday=(tf != "D1"))
        base = cfg["timeframes"]["entry"]  # فريم غير موجود كملف → نبنيه من فريم الدخول
        return resample(load_csv(files[base]), tf)
    raise ValueError(f"unknown data source {src}")
