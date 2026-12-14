"""Download free 1-minute history from HistData.com and save 15-minute UTC bars.

python -m smc_scanner.histdata --start 2020 --out data15
HistData has FX pairs, gold (XAUUSD) and NASDAQ 100 (NSXUSD); it has no Dow Jones.
Its timestamps are New York local time (they follow US daylight saving, whatever the
site says: the market opens at 17:00 every Sunday in both seasons); converted to UTC here.
"""
from __future__ import annotations

import argparse
import io
import os
import re
import time
import zipfile

import pandas as pd
import requests

from .data import resample

SYMBOLS = {"EURUSD": "eurusd", "GBPUSD": "gbpusd", "USDJPY": "usdjpy", "USDCHF": "usdchf",
           "AUDUSD": "audusd", "USDCAD": "usdcad", "NZDUSD": "nzdusd", "XAUUSD": "xauusd",
           "NAS100": "nsxusd"}
BASE = "https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes"


def _download(sess: requests.Session, pair: str, year: int, month: int | None):
    url = f"{BASE}/{pair}/{year}" + (f"/{month}" if month else "")
    page = sess.get(url, timeout=60).text
    form = re.search(r'<form[^>]*id="file_down".*?</form>', page, re.S)
    if not form:
        return None
    fields = dict(re.findall(r'name="([^"]+)"[^>]*value="([^"]*)"', form.group(0)))
    if not fields.get("tk"):
        return None
    z = sess.post("https://www.histdata.com/get.php", data=fields,
                  headers={"Referer": url}, timeout=180)
    if z.status_code != 200 or not z.content.startswith(b"PK"):
        return None
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
    df = pd.read_csv(io.BytesIO(zf.read(name)), sep=";", header=None,
                     names=["t", "open", "high", "low", "close", "v"])
    local = pd.DatetimeIndex(pd.to_datetime(df.t, format="%Y%m%d %H%M%S"))
    df.index = local.tz_localize("America/New_York", ambiguous="NaT",
                                 nonexistent="shift_forward").tz_convert("UTC")
    df = df[df.index.notna()]
    return df[["open", "high", "low", "close"]]


def fetch(symbol: str, start: int, end: int, tf: str = "15m", pause: float = 1.0) -> pd.DataFrame:
    sess = requests.Session()
    sess.headers["User-Agent"] = "Mozilla/5.0 (historical-data-downloader)"
    pair, parts = SYMBOLS[symbol], []
    for y in range(start, end + 1):
        d = _download(sess, pair, y, None)
        time.sleep(pause)
        if d is None:  # current year: only monthly files exist
            for m in range(1, 13):
                dm = _download(sess, pair, y, m)
                time.sleep(pause)
                if dm is not None:
                    parts.append(resample(dm, tf))
        else:
            parts.append(resample(d, tf))
    if not parts:
        raise RuntimeError(f"no HistData files for {symbol}")
    df = pd.concat(parts).sort_index()
    return df[~df.index.duplicated(keep="last")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=2020)
    ap.add_argument("--end", type=int, default=pd.Timestamp.now().year)
    ap.add_argument("--tf", default="15m")
    ap.add_argument("--out", default="data15")
    ap.add_argument("--symbols", default=",".join(SYMBOLS))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for s in a.symbols.split(","):
        try:
            df = fetch(s, a.start, a.end, a.tf)
            df.rename_axis("time").reset_index().to_csv(os.path.join(a.out, f"{s}.csv"), index=False)
            print(f"{s:7s} {len(df):7d} bars  {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"{s:7s} FAILED {e}", flush=True)


if __name__ == "__main__":
    main()
