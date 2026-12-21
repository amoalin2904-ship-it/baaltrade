"""Render a setup as a chart image (working out + entry slip) for chat alerts."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd

from .config import Params, price_decimals
from .execnow import execute_lines, not_now_line
from .radar import scan_symbol, symbol_payload
from .render import build_html

VENDOR = Path(__file__).resolve().parents[1] / ".vendor" / "lwc.js"
SRC = {"XAUUSD": "GC=F futures", "NAS100": "NQ=F futures", "US30": "YM=F futures"}


def build_page(sym: str, s: dict, data: dict, p: Params, off: float = 0.0,
               why: str = "new setup alert"):
    """Return (html, setup payload) for raw setup `s` of `sym`, or (None, None) if it is gone."""
    df = data[sym]
    rates = {k: float(d.close.iloc[-1]) for k, d in data.items()}
    rates.setdefault("GBPUSD", 1.27)
    res = scan_symbol(sym, df, p, off, lookback=60, min_score=0)
    sp = symbol_payload(sym, df, res, p, rates)
    pick = next((u for u, raw in zip(sp["setups"], res["setups"])
                 if raw["direction"] == s["direction"] and raw["time"] == s["time"]), None)
    if pick is None:
        return None, None
    now = pd.Timestamp.now(tz="UTC")
    payload = dict(
        sub=f"Triggered by: {why}. Full scan {now:%a %d %b %H:%M} UTC on completed 1-hour candles "
            f"(last candle {sp['last']} UTC).",
        foot="Backtests of this strategy showed no proven edge. Demo-account experiment, not advice. "
             "Prices are Yahoo data shifted to broker terms" + (f" (feed {off:+.2f})" if off else "")
             + "; confirm on your platform.",
        syms=[sp], alerts=[], src={sym: SRC.get(sym, "Yahoo spot FX")}, start=sym, sel=pick["id"])
    return build_html(payload, f"Entry slip: {sym}",
                      f"Entry slip and working out for {sym}."), pick


def _launch(pw):
    exe = os.environ.get("SMC_CHROMIUM")          # optional: use an already installed browser
    if exe:
        return pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
    try:
        return pw.chromium.launch()
    except Exception:  # noqa: BLE001  (browser not installed yet, e.g. on a fresh CI runner)
        subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=True)
        return pw.chromium.launch()


def screenshot(html_path: Path, png_path: Path, width: int = 1100):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = _launch(pw)
        page = b.new_context(viewport={"width": width, "height": 900}, device_scale_factor=2).new_page()
        page.route(re.compile(r"fonts\.(googleapis|gstatic)\.com"), lambda r: r.abort())
        if VENDOR.exists():
            page.route("**/lightweight-charts.standalone.production.js",
                       lambda r: r.fulfill(path=str(VENDOR), content_type="application/javascript"))
        page.goto(Path(html_path).resolve().as_uri())
        page.wait_for_function("document.getElementById('ov').children.length > 3", timeout=30000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(png_path), full_page=True)
        b.close()


def screenshot_charts(html_path: Path, syms: list[str], out_dir: Path, width: int = 1100) -> dict:
    """Screenshot just the chart of each symbol from one multi-market page: {sym: png path}."""
    from playwright.sync_api import sync_playwright
    out_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    with sync_playwright() as pw:
        b = _launch(pw)
        ctx = b.new_context(viewport={"width": width, "height": 1000}, device_scale_factor=2)
        for sym in syms:
            try:
                page = ctx.new_page()
                page.route(re.compile(r"fonts\.(googleapis|gstatic)\.com"), lambda r: r.abort())
                if VENDOR.exists():
                    page.route("**/lightweight-charts.standalone.production.js",
                               lambda r: r.fulfill(path=str(VENDOR), content_type="application/javascript"))
                page.goto(Path(html_path).resolve().as_uri() + "#" + sym)
                try:
                    page.wait_for_function("document.getElementById('ov').children.length > 3", timeout=15000)
                except Exception:  # noqa: BLE001  (nothing to draw on top of the candles)
                    page.wait_for_selector("#chart canvas", timeout=15000)
                page.wait_for_timeout(500)
                png = out_dir / f"brief_{sym}.png"
                page.locator("#wrap").screenshot(path=str(png))
                out[sym] = png
                page.close()
            except Exception as e:  # noqa: BLE001
                print(f"[chart] {sym}: {e}", flush=True)
        b.close()
    return out


def render_setup(sym: str, s: dict, data: dict, p: Params, out_dir: Path, off: float = 0.0,
                 why: str = "new setup alert"):
    """Write <sym>_<time>.png; return (png path, setup payload) or (None, None)."""
    html, pick = build_page(sym, s, data, p, off, why)
    if html is None:
        return None, None
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{sym}_{s['time']:%Y%m%d_%H%M}_{s['direction']}"
    page = out_dir / f"{stem}.html"
    page.write_text(html)
    png = out_dir / f"{stem}.png"
    screenshot(page, png)
    return png, pick


def slip_text(sym: str, u: dict, off: float = 0.0, mkt: dict | None = None) -> tuple[str, str]:
    """Photo caption. `mkt` (market_view, broker terms) turns it into an EXECUTE NOW slip when a market
    order at the price right now still pays at least min_rr; otherwise a 'not now' line is added."""
    t, sh = u["ticket"], u["dir"] == "SHORT"
    side = "SELL" if sh else "BUY"
    go = bool(mkt and mkt.get("ok"))
    why = ", ".join(c["label"] for c in u["checks"] if c["pts"])
    if go:
        dec = price_decimals(sym)
        title = f"[{u['grade']} {u['score']}] {side} {sym} - EXECUTE NOW at market  1:{mkt['rr']:.1f}"
        lines = execute_lines(lambda x: f"{x:.{dec}f}", mkt, mkt.get("lots"), mkt.get("risk_gbp"), u["rr"])
        if u.get("tp1") is not None:
            lines.append(f"1st pool {u['tp1']}")
        lines += [f"Valid   until {u['expiresTxt']}", f"Why     {why}"]
    else:
        title = f"[{u['grade']} {u['score']}] {side} LIMIT {sym}  1:{u['rr']}"
        lines = [f"Entry   {u['entry']}", f"Stop    {u['sl']}", f"Target  {u['tp']}"]
        if u.get("tp1") is not None:
            lines.append(f"1st pool {u['tp1']}")
        lines += [f"Lots    {t['lots']:.2f}  (risk GBP {t['risk_gbp']:,.0f}, {t['risk_pct']}% of {t['account']:,.0f})",
                  f"Reward  GBP {t['reward_gbp']:,.0f}"]
        if mkt:
            lines.append(not_now_line(mkt))
        lines += [f"Valid   until {u['expiresTxt']}", f"Why     {why}"]
    if off:
        lines.append(f"Prices are broker-adjusted (feed {off:+.2f}); check your platform.")
    return title, "\n".join(lines)
