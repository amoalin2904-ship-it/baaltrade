"""Setup alerts: new SMC setups and their follow-up (filled, target, stop, expired).

Notifiers are picked from environment variables:
  Telegram : TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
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


def notifiers_from_env() -> list:
    out = [Console()]
    e = os.environ
    if e.get("TELEGRAM_BOT_TOKEN") and e.get("TELEGRAM_CHAT_ID"):
        out.append(Telegram(e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_CHAT_ID"]))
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


def new_setup_message(sym: str, s: dict, price: float, p: Params, off: float = 0.0):
    arrow = "BUY" if s["direction"] == "LONG" else "SELL"
    title = f"[{s['grade']} {s['score']}] {arrow} LIMIT {sym}  1:{s['rr']:.1f}"
    why = [s["kind"]]
    if s["swept"]:
        why.append("liquidity sweep")
    if s["displaced"]:
        why.append("displacement")
    if s["discount"]:
        why.append("discount" if s["direction"] == "LONG" else "premium")
    if s["killzone"]:
        why.append("kill zone")
    body = "\n".join([
        f"Entry   {_f(sym, s['entry'], off)}  (limit at order block)",
        f"Stop    {_f(sym, s['sl'], off)}",
        f"Target  {_f(sym, s['tp'], off)}   (1:{s['rr']:.1f})",
        f"1st liq {_f(sym, s['tp1'], off)}",
        f"Price   {_f(sym, price, off)}  ({abs(price - s['entry']) / s['atr']:.1f} ATR from entry)",
        f"Setup   {', '.join(why)}",
        f"TF      {p.ltf} entry / {p.htf} bias, formed {s['time']:%a %d %b %H:%M} UTC",
        f"Valid   {p.fill_window} bars",
    ]) + _terms(off)
    return title, body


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


def check(data: dict, p: Params, state: dict, min_grade: str = "B",
          lookback: int = 6, track_bars: int = 400, attach: list | None = None,
          offs: dict | None = None) -> list[tuple[str, str]]:
    """Compare current setups with `state` (mutated) and return messages to send.
    New setups are reported only if formed in the last `lookback` bars and still waiting.
    `offs` shifts prices into broker terms (gold, NAS100, US30), as the chart images already are."""
    msgs = []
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
                    msgs.append(new_setup_message(sym, s, price, p, off))
                    if attach is not None:
                        attach.append((len(msgs) - 1, sym, s))
                    state[k] = "pending"
                elif first_run and status == "open":
                    state[k] = "open"  # already running when alerts started: track silently
                continue
            prev = state[k]
            if status != prev and status in STATUS_TEXT:
                msgs.append(update_message(sym, s, status, r.get("r"), off))
                state[k] = status
    # forget old, finished entries
    latest = max((df.index[-1] for df in data.values() if len(df)), default=pd.Timestamp.now(tz="UTC"))
    cutoff = (latest - pd.Timedelta(days=30)).strftime("%Y-%m-%dT%H:%M")
    for k in [k for k in state if k.split("|")[2] < cutoff]:
        del state[k]
    return msgs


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
                out[i] = (png, *slip_text(sym, pick, offs.get(sym, 0.0)))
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
    imgs = _images([(0, sym, s)], cut, p)
    title, body = new_setup_message(sym, s, cut[sym].close.iloc[-1], p)
    title = "TEST (replay of a past setup): " + title
    for n in notifiers:
        if 0 in imgs and hasattr(n, "send_photo"):
            png, t2, b2 = imgs[0]
            if n.send_photo(png, "TEST (replay of a past setup): " + t2, b2):
                continue
        n.send(title, body)
    if 0 not in imgs:
        raise RuntimeError("chart image could not be rendered (text alert sent instead)")


def run(load, p: Params, state_path: str, min_grade: str, loop: bool, every_min: int, test: bool = False):
    notifiers = notifiers_from_env()
    names = [type(n).__name__ for n in notifiers]
    print(f"alerts -> {', '.join(names)} | {p.ltf}/{p.htf} | min grade {min_grade} | "
          f"min RR {p.min_rr}", flush=True)
    if test:
        send_test(load(), p, notifiers)
        return
    while True:
        started = time.time()
        try:
            data = load()
            state = load_state(state_path)
            attach, offs = [], _offsets()
            msgs = check(data, p, state, min_grade, attach=attach, offs=offs)
            imgs = (_images(attach, data, p, offs) if any(hasattr(n, "send_photo") for n in notifiers)
                    else {})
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
