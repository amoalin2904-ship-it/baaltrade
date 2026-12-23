"""Setup alerts: new SMC setups and their follow-up (filled, target, stop, expired).

Notifiers are picked from environment variables:
  Telegram : TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  Groups   : TELEGRAM_GROUP_CHAT_ID (optional, comma-separated) gets the same messages as TELEGRAM_CHAT_ID
  Email    : SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASS, ALERT_EMAIL_TO
  Always   : printed to the console
"""
from __future__ import annotations

import json
import os
import smtplib
import time
from email.message import EmailMessage

import pandas as pd
import requests

from .config import Params, price_decimals
from .engine import simulate
from .execnow import age_limit, execute_lines, market_view, not_now_line
from .smc import detect_setups

GRADES = {"A+": 3, "A": 2, "B": 1, "C": 0}
STATUS_TEXT = {
    "open": "FILLED - trade is live",
    "win": "TARGET HIT",
    "loss": "STOPPED OUT",
    "timeout": "CLOSED (time limit)",
    "missed": "CANCELLED - price reached target without filling",
    "expired": "CANCELLED - order not filled in time",
}


# ---------------------------------------------------------------- notifiers
def split_text(text: str, n: int = 4000) -> list[str]:
    """Cut at line breaks so every piece fits in one Telegram message (limit 4096)."""
    out = []
    while len(text) > n:
        cut = text.rfind("\n", 0, n)
        out.append(text[:cut if cut > n // 2 else n].rstrip())
        text = text[len(out[-1]):].lstrip("\n")
    return out + [text] if text.strip() else out


class Console:
    def send(self, title: str, body: str):
        print(f"\n{title}\n{body}", flush=True)

    def send_text(self, text: str) -> bool:
        print(f"\n{text}", flush=True)
        return True

    def send_image(self, path, caption: str) -> bool:
        print(f"\n[chart {path}]\n{caption}", flush=True)
        return True


class Telegram:
    def __init__(self, token: str, chat_id: str):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.photo_url = f"https://api.telegram.org/bot{token}/sendPhoto"
        self.chat_id = chat_id

    def send(self, title: str, body: str):
        r = requests.post(self.url, timeout=20, data={
            "chat_id": self.chat_id, "text": f"<b>{title}</b>\n<pre>{body}</pre>",
            "parse_mode": "HTML", "disable_web_page_preview": "true"})
        if r.status_code != 200:
            print(f"[telegram] {r.status_code}: {r.text[:200]}", flush=True)


    def _retry(self, call) -> bool:
        """Run one request; if Telegram says slow down (429), wait as told and try again."""
        for attempt in range(3):
            r = call()
            if r.status_code == 429 and attempt < 2:
                try:
                    wait = int(r.json()["parameters"]["retry_after"])
                except Exception:  # noqa: BLE001
                    wait = 3
                time.sleep(min(wait + 1, 30))
                continue
            if r.status_code != 200:
                print(f"[telegram] {r.status_code}: {r.text[:200]}", flush=True)
            return r.status_code == 200
        return False

    def send_text(self, text: str) -> bool:
        """Plain text (no markup), split into as many messages as needed."""
        ok = True
        for chunk in split_text(text):
            ok &= self._retry(lambda c=chunk: requests.post(self.url, timeout=30, data={
                "chat_id": self.chat_id, "text": c, "disable_web_page_preview": "true"}))
        return ok

    def send_image(self, path, caption: str) -> bool:
        """A chart with a plain-text caption (Telegram allows 1024 characters)."""
        def call():
            with open(path, "rb") as f:
                return requests.post(self.photo_url, timeout=60, files={"photo": f}, data={
                    "chat_id": self.chat_id, "caption": caption[:1024]})
        return self._retry(call)

    def send_photo(self, path, title: str, body: str) -> bool:
        caption = f"<b>{title}</b>\n<pre>{body}</pre>"[:1000]
        with open(path, "rb") as f:
            r = requests.post(self.photo_url, timeout=60, files={"photo": f}, data={
                "chat_id": self.chat_id, "caption": caption, "parse_mode": "HTML"})
        if r.status_code != 200:
            print(f"[telegram photo] {r.status_code}: {r.text[:200]}", flush=True)
        return r.status_code == 200


class Email:
    def __init__(self, host, port, user, password, to):
        self.host, self.port, self.user, self.password, self.to = host, int(port), user, password, to

    def send(self, title: str, body: str):
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = title, self.user, self.to
        msg.set_content(body)
        with smtplib.SMTP(self.host, self.port, timeout=30) as s:
            s.starttls()
            s.login(self.user, self.password)
            s.send_message(msg)


def announce(text: str, notifiers: list) -> bool:
    """Send a plain message to every chat (a line holding only --- starts a new message).
    False if any chat did not get one."""
    ok = True
    for part in text.replace("\r", "").split("\n---\n"):
        for n in notifiers:
            if part.strip() and hasattr(n, "send_text"):
                ok &= bool(n.send_text(part.strip()))
    return ok


def notifiers_from_env() -> list:
    out = [Console()]
    e = os.environ
    if e.get("TELEGRAM_BOT_TOKEN"):
        ids = [e.get("TELEGRAM_CHAT_ID", "")] + e.get("TELEGRAM_GROUP_CHAT_ID", "").split(",")
        out += [Telegram(e["TELEGRAM_BOT_TOKEN"], c) for c in dict.fromkeys(x.strip() for x in ids) if c]
    if all(e.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "ALERT_EMAIL_TO")):
        out.append(Email(e["SMTP_HOST"], e.get("SMTP_PORT", "587"), e["SMTP_USER"],
                         e["SMTP_PASS"], e["ALERT_EMAIL_TO"]))
    return out


# ---------------------------------------------------------------- messages
def _f(sym, x, off: float = 0.0):
    return f"{x + off:.{price_decimals(sym)}f}"


def _terms(off: float) -> str:
    """Tell the reader which price terms the numbers are in (gold and the indices differ from the feed)."""
    return f"\nPrices are in broker terms (Yahoo feed {off:+.2f}); check your platform." if off else ""


def new_setup_message(sym: str, s: dict, price: float, p: Params, off: float = 0.0, mkt: dict | None = None):
    """`mkt` (from market_view, broker terms) adds the market-order view: ENTER NOW when the trade still
    pays at least min_rr from the price right now, otherwise a one-line 'not now' with the reason."""
    arrow = "BUY" if s["direction"] == "LONG" else "SELL"
    go = bool(mkt and mkt.get("ok"))
    title = (f"[{s['grade']} {s['score']}] {arrow} {sym} - ENTER NOW at market  1:{mkt['rr']:.1f}" if go
             else f"[{s['grade']} {s['score']}] {arrow} LIMIT {sym}  1:{s['rr']:.1f}")
    why = [s["kind"]]
    if s["swept"]:
        why.append("liquidity sweep")
    if s["displaced"]:
        why.append("displacement")
    if s["discount"]:
        why.append("discount" if s["direction"] == "LONG" else "premium")
    if s["killzone"]:
        why.append("kill zone")
    dec = price_decimals(sym)
    lines = []
    if go:      # the market order comes first; the limit order is the fallback it points to
        lines += execute_lines(lambda x: f"{x:.{dec}f}", mkt, mkt.get("lots"), mkt.get("risk_gbp"), s["rr"])
    else:
        lines += [f"Entry   {_f(sym, s['entry'], off)}  (limit at order block)",
                  f"Stop    {_f(sym, s['sl'], off)}",
                  f"Target  {_f(sym, s['tp'], off)}   (1:{s['rr']:.1f})"]
    lines += [f"1st liq {_f(sym, s['tp1'], off)}",
              f"Price   {_f(sym, price, off)}  ({abs(price - s['entry']) / s['atr']:.1f} ATR from entry)"]
    if mkt and not go:
        lines.append(not_now_line(mkt))
    lines += [f"Setup   {', '.join(why)}",
              f"TF      {p.ltf} entry / {p.htf} bias, formed {s['time']:%a %d %b %H:%M} UTC",
              f"Valid   {p.fill_window} bars"]
    return title, "\n".join(lines) + _terms(off)


def update_message(sym: str, s: dict, status: str, r: float | None, off: float = 0.0):
    arrow = "BUY" if s["direction"] == "LONG" else "SELL"
    res = f"  ({r:+.1f}R)" if r is not None and r == r else ""
    title = f"[{s['grade']} {s['score']}] {sym} {arrow}: {STATUS_TEXT[status]}{res}"
    body = (f"This is the model's own order, not your demo trade.\n"
            f"Entry {_f(sym, s['entry'], off)}  Stop {_f(sym, s['sl'], off)}  Target {_f(sym, s['tp'], off)}\n"
            f"Setup formed {s['time']:%a %d %b %H:%M} UTC") + _terms(off)
    return title, body


# ---------------------------------------------------------------- engine
def key(sym: str, s: dict) -> str:
    return f"{sym}|{s['direction']}|{s['time']:%Y-%m-%dT%H:%M}"


def _rates(data: dict) -> dict:
    """Latest close of every market, for converting a stop distance into lots (GBPUSD defaulted)."""
    r = {k: float(d.close.iloc[-1]) for k, d in data.items() if len(d)}
    r.setdefault("GBPUSD", 1.27)
    return r


def market_now(sym: str, s: dict, p: Params, off: float, live, rates: dict) -> dict:
    """Would a market order at the price right now still be a valid trade? `live(sym)` returns
    (price in broker terms, age of that quote in minutes) or None. Prices in the result are broker terms."""
    from .config import GOLD, INDICES
    from .radar import ticket_dist
    q = live(sym)
    if sym in GOLD or sym in INDICES:
        if off == 0.0:          # no futures-to-broker offset: the levels are in futures terms, so no market view
            q = None
    price, age = q if q else (s["entry"] + off, None)
    m = market_view(s["direction"], s["entry"] + off, s["sl"] + off, s["tp"] + off, price, s["atr"],
                    p.min_rr, p.max_risk_atr, age, max_age_min=age_limit(sym))
    if m["ok"]:
        m.update(ticket_dist(sym, m["risk"], m["reward"], rates))
    return m


def check(data: dict, p: Params, state: dict, min_grade: str = "B",
          lookback: int = 6, track_bars: int = 400, attach: list | None = None,
          offs: dict | None = None, live=None) -> list[tuple[str, str]]:
    """Compare current setups with `state` (mutated) and return messages to send.
    New setups are reported only if formed in the last `lookback` bars and still waiting.
    `offs` shifts prices into broker terms (gold, NAS100, US30), as the chart images already are.
    `live` (optional) is a function sym -> (live price in broker terms, quote age in minutes) or None; with
    it, a new setup whose market order is still worth at least min_rr gets the ENTER NOW text."""
    msgs = []
    rates = _rates(data)
    first_run = not state
    for sym, df in data.items():
        if len(df) < 300:
            continue
        off = (offs or {}).get(sym, 0.0)
        last, price = len(df) - 1, df.close.iloc[-1]
        for s in detect_setups(df, p):
            if s["idx"] < last - track_bars or GRADES[s["grade"]] < GRADES[min_grade]:
                continue
            k = key(sym, s)
            r = simulate(df, s, p)
            status = r["status"]
            if k not in state:
                if status == "pending" and s["idx"] >= last - lookback:
                    mkt = None
                    if live is not None:
                        try:
                            mkt = market_now(sym, s, p, off, live, rates)
                        except Exception as e:  # noqa: BLE001  (the plain alert must still go out)
                            print(f"[execnow] {sym}: {e}", flush=True)
                    msgs.append(new_setup_message(sym, s, price, p, off, mkt))
                    if attach is not None:
                        attach.append((len(msgs) - 1, sym, dict(s, mkt=mkt)))
                    state[k] = "pending"
                elif first_run and status == "open":
                    state[k] = "open"  # already running when alerts started: track silently
                continue
            prev = state[k]
            if prev != "stood_down" and status != prev and status in STATUS_TEXT:
                msgs.append(update_message(sym, s, status, r.get("r"), off))
                state[k] = status
    # forget old, finished entries
    latest = max((df.index[-1] for df in data.values() if len(df)), default=pd.Timestamp.now(tz="UTC"))
    cutoff = (latest - pd.Timedelta(days=30)).strftime("%Y-%m-%dT%H:%M")
    for k in [k for k in state if k.split("|")[2] < cutoff]:
        del state[k]
    return msgs


def paused_until() -> pd.Timestamp | None:
    """SMC_PAUSED_UNTIL (a UTC time) while it is still in the future: no scanning and no signals until then."""
    v = os.environ.get("SMC_PAUSED_UNTIL", "").strip()
    if not v:
        return None
    t = pd.Timestamp(v)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t if pd.Timestamp.now(tz="UTC") < t else None


def stand_down(state: dict) -> list[str]:
    """Drop every signal still waiting or running, so nothing more is sent about it. Returns what was dropped."""
    dropped = []
    for k, v in state.items():
        if isinstance(v, dict):
            if v.get("status") == "open":
                v["status"] = "stood_down"
                dropped.append(f"{k} (lower chart, open)")
        elif v in ("pending", "open"):
            state[k] = "stood_down"
            dropped.append(f"{k} ({v})")
    return dropped


def load_state(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(path: str, state: dict):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _offsets() -> dict:
    from .radar import live_offsets
    try:
        return live_offsets()
    except Exception:  # noqa: BLE001
        return {}


def live_quotes(offs: dict):
    """A function sym -> (price in broker terms, age in minutes) | None, fetching each market once."""
    from .radar import live_price
    cache = {}

    def get(sym):
        if sym not in cache:
            lp = live_price(sym, offs.get(sym, 0.0))
            cache[sym] = None if not lp else (
                lp[0], (pd.Timestamp.now(tz="UTC") - lp[1]).total_seconds() / 60)
        return cache[sym]
    return get


def _images(attach: list, data: dict, p: Params, offs: dict | None = None) -> dict:
    """index -> (png, title, caption) for new-setup messages; failures fall back to plain text."""
    from pathlib import Path

    from .snapshot import render_setup, slip_text
    offs = _offsets() if offs is None else offs
    out = {}
    for i, sym, s in attach:
        try:
            png, pick = render_setup(sym, s, data, p, Path("alert_images"), offs.get(sym, 0.0))
            if png:
                out[i] = (png, *slip_text(sym, pick, offs.get(sym, 0.0), s.get("mkt")))
        except Exception as e:  # noqa: BLE001
            print(f"[image] {sym}: {e}", flush=True)
    return out


def pick_replay(data: dict, p: Params):
    """Most recent past setup, with every market cut to the moment just after it formed."""
    cands = sorted(((s["time"], sym, s) for sym, df in data.items() if len(df) >= 300
                    for s in detect_setups(df, p)), key=lambda x: x[0], reverse=True)
    for t, sym, s in cands[:50]:
        cut = {k: v[v.index <= t + pd.Timedelta(hours=1)] for k, v in data.items()}
        if simulate(cut[sym], s, p)["status"] == "pending":
            return sym, s, cut
    return None


def send_test(data: dict, p: Params, notifiers: list):
    """Send one sample image alert (a replay of a past setup) so the pipeline can be verified."""
    pick = pick_replay(data, p)
    if not pick:
        print("test: no replayable setup found", flush=True)
        return
    sym, s, cut = pick
    last = float(cut[sym].close.iloc[-1])
    # show the market-order view too (as if the replay's last close were live), so both formats get tested
    from .radar import ticket_dist
    mkt = market_view(s["direction"], s["entry"], s["sl"], s["tp"], last, s["atr"], p.min_rr, p.max_risk_atr, 0.0)
    if mkt["ok"]:
        mkt.update(ticket_dist(sym, mkt["risk"], mkt["reward"], _rates(cut)))
    imgs = _images([(0, sym, dict(s, mkt=mkt))], cut, p)
    title, body = new_setup_message(sym, s, last, p, 0.0, mkt)
    mark = "TEST - NOT A SIGNAL, DO NOT TRADE (replay of a past setup): "
    title = mark + title
    for n in notifiers:
        if 0 in imgs and hasattr(n, "send_photo"):
            png, t2, b2 = imgs[0]
            if n.send_photo(png, mark + t2, b2):
                continue
        n.send(title, body)
    if 0 not in imgs:
        raise RuntimeError("chart image could not be rendered (text alert sent instead)")


def yahoo_m1(sym: str):
    """1-minute bars of a market from Yahoo (futures for gold and the indices, as the 1H candles are)."""
    from .config import universe
    from .data import fetch_m1
    return fetch_m1(universe(True)[sym], "5d")


def run(load, p: Params, state_path: str, min_grade: str, loop: bool, every_min: int, test: bool = False,
        ltf: bool = True, get_m1=None):
    """One alert run (or a loop of them). `ltf` adds the lower-chart ENTER NOW step (ltf_entry.py);
    `get_m1(sym)` supplies the 1-minute bars for it (default: Yahoo)."""
    notifiers = notifiers_from_env()
    names = [type(n).__name__ for n in notifiers]
    print(f"alerts -> {', '.join(names)} | {p.ltf}/{p.htf} | min grade {min_grade} | "
          f"min RR {p.min_rr}", flush=True)
    if test:
        send_test(load(), p, notifiers)
        return
    until = paused_until()
    if until is not None:
        state = load_state(state_path)
        dropped = stand_down(state)
        save_state(state_path, state)
        print(f"paused until {until:%a %d %b %H:%M} UTC, no signals. Dropped: {', '.join(dropped) or 'nothing'}",
              flush=True)
        return
    while True:
        started = time.time()
        try:
            data = load()
            state = load_state(state_path)
            attach, offs = [], _offsets()
            live = live_quotes(offs)
            msgs = check(data, p, state, min_grade, attach=attach, offs=offs, live=live)
            imgs = (_images(attach, data, p, offs) if any(hasattr(n, "send_photo") for n in notifiers)
                    else {})
            if ltf:                       # attached images are indexed by position, so these go after them
                try:
                    from .ltf_entry import check_ltf
                    msgs += check_ltf(data, p, state, min_grade, offs, get_m1 or yahoo_m1, live)
                except Exception as e:  # noqa: BLE001  (the 1H alerts above must still be sent)
                    print(f"[ltf] failed: {e}", flush=True)
            for i, (title, body) in enumerate(msgs):
                for n in notifiers:
                    try:
                        if i in imgs and hasattr(n, "send_photo"):
                            png, title2, body2 = imgs[i]
                            if n.send_photo(png, title2, body2):
                                continue
                        n.send(title, body)
                    except Exception as e:  # noqa: BLE001
                        print(f"[{type(n).__name__}] failed: {e}", flush=True)
            save_state(state_path, state)
            print(f"{pd.Timestamp.now(tz='UTC'):%Y-%m-%d %H:%M} UTC checked {len(data)} markets, "
                  f"{len(msgs)} alert(s)", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"check failed: {e}", flush=True)
        if not loop:
            return
        # wake shortly after the next bar close on an `every_min` grid
        now = pd.Timestamp.now(tz="UTC")
        nxt = now.floor(f"{every_min}min") + pd.Timedelta(minutes=every_min, seconds=60)
        time.sleep(max(30.0, (nxt - now).total_seconds()))
