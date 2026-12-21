"""Download HistData 1-minute bars (UTC) per symbol into pickles (about 100 MB each, ~40 s each).

    python scripts/dl1m.py data1m EURUSD,GBPUSD,...
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pandas as pd, requests
from smc_scanner.histdata import _download, SYMBOLS
out, syms = sys.argv[1], sys.argv[2].split(",")
for s in syms:
    sess = requests.Session(); sess.headers["User-Agent"] = "Mozilla/5.0 (historical-data-downloader)"
    pair, parts = SYMBOLS[s], []
    t0 = time.time()
    for y in range(2020, pd.Timestamp.now().year + 1):
        d = None
        for attempt in range(3):
            try:
                d = _download(sess, pair, y, None); break
            except Exception as e:
                time.sleep(3)
        time.sleep(1.0)
        if d is None:
            for m in range(1, 13):
                dm = None
                for attempt in range(3):
                    try:
                        dm = _download(sess, pair, y, m); break
                    except Exception:
                        time.sleep(3)
                time.sleep(1.0)
                if dm is not None: parts.append(dm)
        else:
            parts.append(d)
    df = pd.concat(parts).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df.to_pickle(f"{out}/{s}.pkl")
    print(f"{s} {len(df)} 1m bars {df.index[0]:%Y-%m-%d}..{df.index[-1]:%Y-%m-%d} in {time.time()-t0:.0f}s", flush=True)
