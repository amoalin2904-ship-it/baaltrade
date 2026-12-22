"""Market data: Yahoo Finance download, CSV import, resampling, synthetic demo data."""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

_TF = {"1m": "1min", "3m": "3min", "5m": "5min", "10m": "10min", "15m": "15min", "30m": "30min",
       "1h": "1h", "2h": "2h", "4h": "4h", "1d": "1D"}
# Longest history Yahoo serves per interval (and the interval we download)
_YF = {"1m": ("1m", "7d"), "3m": ("1m", "7d"), "10m": ("1m", "7d"),          # 3m and 10m are built from the 1m bars
       "5m": ("5m", "59d"), "15m": ("15m", "59d"), "30m": ("30m", "59d"),
       "1h": ("1h", "720d"), "2h": ("1h", "720d"), "4h": ("1h", "720d"),
       "1d": ("1d", "10y")}


def tf_offset(tf: str) -> pd.Timedelta:
    if tf not in _TF:
        raise ValueError(f"unsupported timeframe {tf!r}; use one of {list(_TF)}")
    return pd.Timedelta(_TF[tf])


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df[["open", "high", "low", "close"]].astype(float).dropna()
    df = df[(df.high >= df.low) & (df.high > 0)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def resample(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    out = df.resample(_TF[tf], label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"})
    return out.dropna()


def fetch_yahoo(ticker: str, ltf: str) -> pd.DataFrame:
    import yfinance as yf  # imported lazily so CSV/demo modes work without it

    interval, period = _YF[ltf]
    raw = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=False)
    if raw is None or raw.empty:
        raise RuntimeError(f"no data returned for {ticker}")
    raw.columns = [c.lower() for c in raw.columns]
    raw.index = pd.to_datetime(raw.index, utc=True)
    df = _clean(raw)
    if interval != ltf:
        df = resample(df, ltf)
    # drop the still-forming bar so nothing repaints
    if len(df) and df.index[-1] + tf_offset(ltf) > pd.Timestamp.now(tz="UTC"):
        df = df.iloc[:-1]
    return df


def fetch_m1(ticker: str, period: str = "5d") -> pd.DataFrame:
    """1-minute bars from Yahoo, newest included. The last row can be the minute still forming: callers
    that need finished bars drop it themselves (see ltf.closed_m1)."""
    import yfinance as yf

    raw = yf.Ticker(ticker).history(period=period, interval="1m", auto_adjust=False)
    if raw is None or raw.empty:
        raise RuntimeError(f"no 1-minute data returned for {ticker}")
    raw.columns = [c.lower() for c in raw.columns]
    raw.index = pd.to_datetime(raw.index, utc=True)
    return _clean(raw)


# Broker names for the same market (file names are matched case-insensitively by prefix,
# so suffixes like EURUSD.m, EURUSDm, EURUSD_M15 are fine).
ALIASES = {
    "XAUUSD": ["XAUUSD", "GOLD"],
    "NAS100": ["NAS100", "USTEC", "US100", "NDX100", "NQ100", "USTECH"],
    "US30": ["US30", "DJ30", "DJI30", "WS30", "DOW30", "USA30"],
}


def to_utc(ts: pd.Series, server_time: str = "utc") -> pd.DatetimeIndex:
    """server_time: 'utc', a fixed offset like '+2', or 'ny-close' (the common MT4/MT5
    broker clock: GMT+2 in winter, GMT+3 in summer, following US daylight saving)."""
    ts = pd.to_datetime(ts, format="mixed")
    if server_time == "utc":
        return pd.DatetimeIndex(ts).tz_localize("UTC")
    if server_time == "ny-close":
        local = pd.DatetimeIndex(ts - pd.Timedelta(hours=7)).tz_localize(
            "America/New_York", ambiguous="NaT", nonexistent="shift_forward")
        return local.tz_convert("UTC")
    off = float(server_time)
    return pd.DatetimeIndex(ts - pd.Timedelta(hours=off)).tz_localize("UTC")


def load_csv(path: str, ltf: str | None = None, server_time: str = "utc") -> pd.DataFrame:
    """Load OHLC from CSV: MT4/MT5 exports (tab-separated, <DATE> <TIME>) or plain
    time,open,high,low,close files."""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        head = f.readline()
    sep = "\t" if "\t" in head else ";" if head.count(";") > head.count(",") else ","
    raw = pd.read_csv(path, sep=sep, encoding="utf-8-sig")
    raw.columns = [str(c).strip().lower().lstrip("<").rstrip(">") for c in raw.columns]
    if "date" in raw.columns and "time" in raw.columns:
        tcol = "date"
    else:
        tcol = next((c for c in ("time", "datetime", "date", "timestamp") if c in raw.columns), None)
    if tcol is None:
        raise ValueError(f"{path}: need a time/datetime/date column")
    if pd.api.types.is_numeric_dtype(raw[tcol]):
        idx = pd.DatetimeIndex(pd.to_datetime(raw[tcol], unit="s", utc=True))
    else:
        ts = raw[tcol].astype(str)
        if tcol == "date" and "time" in raw.columns:
            ts = ts + " " + raw["time"].astype(str)
        ts = ts.str.replace(".", "-", n=2, regex=False)  # 2024.01.02 -> 2024-01-02
        if ts.str.contains(r"[+-]\d\d:\d\d$|Z$", regex=True).any():
            idx = pd.DatetimeIndex(pd.to_datetime(ts, utc=True))
        else:
            idx = to_utc(ts, server_time)
    raw.index = idx
    raw = raw[raw.index.notna()]
    df = _clean(raw)
    if ltf:
        df = resample(df, ltf)
    return df


def load_dir(directory: str, symbols, ltf: str, server_time: str = "utc") -> dict:
    files = [f for f in os.listdir(directory) if f.lower().endswith((".csv", ".txt"))]
    out = {}
    for sym in symbols:
        names = [a.lower() for a in ALIASES.get(sym, [sym])]
        hits = sorted(f for f in files if any(f.lower().startswith(n) for n in names))
        if not hits:
            continue
        # several files for one market (e.g. M15 and H1): use the finest timeframe
        frames = [load_csv(os.path.join(directory, f), None, server_time) for f in hits]
        best = min(frames, key=lambda d: (d.index.to_series().diff().median(), -len(d)))
        out[sym] = resample(best, ltf)
    return out


def synthetic(symbol: str, bars: int = 6000, ltf: str = "1h", seed: int | None = None,
              start_price: float = 1.10) -> pd.DataFrame:
    """Regime-switching random walk with session volatility. For demos and tests only."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", periods=bars, freq=_TF[ltf], tz="UTC")
    hours = idx.hour.values
    sess = np.where((hours >= 7) & (hours < 16), 1.6, 0.7)
    vol = 0.0012 * sess
    drift = np.zeros(bars)
    d, i = 0.0, 0
    while i < bars:
        length = rng.integers(80, 400)
        d = rng.choice([-1, 1]) * rng.uniform(0.00005, 0.00025)
        drift[i:i + length] = d
        i += length
    ret = drift + vol * rng.standard_t(4, bars) / 1.4
    close = start_price * np.exp(np.cumsum(ret))
    open_ = np.r_[start_price, close[:-1]]
    wick = np.abs(rng.normal(0, 0.6, (2, bars))) * vol * close
    high = np.maximum(open_, close) + wick[0]
    low = np.minimum(open_, close) - wick[1]
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}, index=idx)
