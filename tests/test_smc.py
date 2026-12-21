import numpy as np
import pandas as pd

from smc_scanner.config import Params
from smc_scanner.data import load_csv, synthetic
from smc_scanner.engine import backtest_symbol, simulate
from smc_scanner.smc import detect_setups, find_swings, market_structure, mirror

P = Params()


def test_swings_basic():
    h = np.array([1, 2, 3, 5, 3, 2, 1, 2, 3, 4], float)
    l = h - 0.5
    sh, sl = find_swings(h, l, 2)
    assert list(np.flatnonzero(sh)) == [3]
    assert list(np.flatnonzero(sl)) == [6]


def test_structure_break_kinds():
    df = synthetic("X", 3000, seed=3)
    st = market_structure(df, 3)
    assert st.events, "expected structure breaks"
    t = 0
    for _, d, kind, _, _ in st.events:
        assert kind == ("BOS" if t == d else "CHoCH")
        t = d


def test_mirror_symmetry():
    df = synthetic("X", 3000, seed=5)
    a = {(s["idx"], s["direction"]) for s in detect_setups(df, P)}
    b = {(s["idx"], "LONG" if s["direction"] == "SHORT" else "SHORT")
         for s in detect_setups(mirror(df), P)}
    assert a == b and a


def test_no_lookahead():
    """Setups found on a truncated history must be identical on the full history."""
    df = synthetic("X", 5000, seed=11)
    full = {(s["idx"], s["direction"]): s for s in detect_setups(df, P)}
    for cut in (2500, 3300, 4100):
        part = detect_setups(df.iloc[:cut], P)
        assert part
        for s in part:
            f = full[(s["idx"], s["direction"])]
            for k in ("entry", "sl", "tp", "score"):
                assert np.isclose(s[k], f[k]), (cut, k, s[k], f[k])


def test_setup_geometry():
    df = synthetic("X", 6000, seed=2)
    for s in detect_setups(df, P):
        if s["direction"] == "LONG":
            assert s["sl"] < s["entry"] < s["tp"]
        else:
            assert s["sl"] > s["entry"] > s["tp"]
        assert s["rr"] >= P.min_rr - 1e-9


def _bars(rows):
    idx = pd.date_range("2024-01-01", periods=len(rows), freq="1h", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


def test_simulate_win_loss_and_same_bar_rule():
    s = dict(idx=0, direction="LONG", entry=100.0, sl=99.0, tp=103.0)
    win = _bars([[101, 101, 101, 101], [101, 101, 99.8, 100.5], [100.5, 103.2, 100.4, 103]])
    assert simulate(win, s, P)["status"] == "win"
    assert np.isclose(simulate(win, s, P)["r"], 3.0)
    both = _bars([[101, 101, 101, 101], [101, 101, 99.8, 100.5], [100.5, 103.5, 98.5, 101]])
    assert simulate(both, s, P)["status"] == "loss"      # conservative
    missed = _bars([[101, 101, 101, 101], [101, 103.1, 100.5, 103]])
    assert simulate(missed, s, P)["status"] == "missed"
    short = dict(idx=0, direction="SHORT", entry=100.0, sl=101.0, tp=97.0)
    sw = _bars([[99, 99, 99, 99], [99, 100.2, 99, 99.5], [99.5, 99.6, 96.8, 97]])
    r = simulate(sw, short, P, cost=0.1)
    assert r["status"] == "win" and np.isclose(r["r"], 2.9)


def test_backtest_runs_and_csv_roundtrip(tmp_path):
    df = synthetic("EURUSD", 4000, seed=7)
    t = backtest_symbol("EURUSD", df, P)
    assert set(t.status) <= {"win", "loss", "timeout"}
    assert (t.time.diff().dropna() > pd.Timedelta(0)).all()
    f = tmp_path / "EURUSD.csv"
    df.rename_axis("time").reset_index().to_csv(f, index=False)
    back = load_csv(str(f), "1h")
    assert np.allclose(back.close.values, df.close.values)


def test_mt5_export_with_broker_clock_and_alias(tmp_path):
    from smc_scanner.data import load_dir
    df = synthetic("x", 2000, "15m", seed=4, start_price=20000.0)
    server = (df.index.tz_convert("America/New_York") + pd.Timedelta(hours=7)).tz_localize(None)
    out = pd.DataFrame({"<DATE>": server.strftime("%Y.%m.%d"), "<TIME>": server.strftime("%H:%M:%S"),
                        "<OPEN>": df.open.values, "<HIGH>": df.high.values, "<LOW>": df.low.values,
                        "<CLOSE>": df.close.values, "<TICKVOL>": 1, "<VOL>": 0, "<SPREAD>": 5})
    out.to_csv(tmp_path / "USTEC_M15.csv", sep="\t", index=False)
    got = load_dir(str(tmp_path), ["NAS100"], "15m", "ny-close")["NAS100"]
    assert (got.index == df.index).all()
    assert np.allclose(got.close.values, df.close.values)


def test_alerts_new_then_followups_once():
    from smc_scanner.alerts import check
    df = synthetic("EURUSD", 5000, seed=21)
    setups = [s for s in detect_setups(df, P) if s["grade"] in ("A+", "A", "B")]
    sent_new, sent_upd, state = 0, 0, {}
    start = setups[0]["idx"] + 1
    for end in range(start, start + 1500, 3):     # replay history as if live, one check per 3 bars
        for title, _ in check({"EURUSD": df.iloc[:end]}, P, state, "B", lookback=3,
                              track_bars=10_000):
            if " LIMIT " in title:
                sent_new += 1
            else:
                sent_upd += 1
    assert sent_new > 0 and sent_upd > 0
    # re-checking the same data never repeats an alert
    assert check({"EURUSD": df.iloc[:end]}, P, state, "B", lookback=3, track_bars=10_000) == []


def test_attach_and_slip_page(monkeypatch, tmp_path):
    from smc_scanner.alerts import Telegram, check
    from smc_scanner.snapshot import build_page, slip_text
    df = synthetic("EURUSD", 5000, seed=21)
    data = {"EURUSD": df, "GBPUSD": synthetic("GBPUSD", 5000, seed=4)}
    setups = [s for s in detect_setups(df, P) if s["grade"] in ("A+", "A", "B")]
    s0 = next(s for s in setups if s["idx"] >= 300       # check() skips frames under 300 bars
              and simulate(df.iloc[:s["idx"] + 2], s, P)["status"] == "pending")
    attach, state = [], {}
    msgs = check({"EURUSD": df.iloc[:s0["idx"] + 2]}, P, state, "B", lookback=3,
                 track_bars=10_000, attach=attach)
    assert msgs and attach and attach[0][1] == "EURUSD"
    sub = {k: v.iloc[:s0["idx"] + 2] for k, v in data.items()}
    html, pick = build_page("EURUSD", attach[0][2], sub, P)
    assert pick and "const D=" in html and pick["ticket"]["lots"] > 0
    title, body = slip_text("EURUSD", pick)
    assert title.startswith("[") and " LIMIT " in title and "Lots" in body

    sent = {}

    class R:
        status_code = 200

    def fake_post(url, **kw):
        sent.update(url=url, files=kw["files"], data=kw["data"])
        return R()
    monkeypatch.setattr("smc_scanner.alerts.requests.post", fake_post)
    png = tmp_path / "x.png"
    png.write_bytes(b"png")
    assert Telegram("T", "42").send_photo(png, title, body)
    assert sent["url"].endswith("/botT/sendPhoto") and sent["data"]["chat_id"] == "42"
    assert len(sent["data"]["caption"]) <= 1000


def test_pick_replay_is_pending_at_cut():
    from smc_scanner.alerts import pick_replay
    df = synthetic("EURUSD", 5000, seed=21)
    sym, s, cut = pick_replay({"EURUSD": df}, P)
    assert sym == "EURUSD" and simulate(cut[sym], s, P)["status"] == "pending"
    assert cut[sym].index[-1] <= s["time"] + pd.Timedelta(hours=1)


def test_rejection_reasons_leave_setups_unchanged():
    from smc_scanner.radar import why_not
    from smc_scanner.smc import _long_setups
    df = synthetic("EURUSD", 5000, seed=21)
    rej = []
    a = [(s["idx"], s["entry"]) for s in _long_setups(df, P)]
    b = [(s["idx"], s["entry"]) for s in _long_setups(df, P, rej)]
    assert a == b and rej
    got = why_not(df, P, bars=600)
    assert got and all(r["code"] in {"htf", "leg", "sweep", "fvg", "stale", "risk", "target"} for r in got)
    assert [r["idx"] for r in got] == sorted((r["idx"] for r in got), reverse=True)
    assert {r["dir"] for r in got} <= {"LONG", "SHORT"}


def test_brief_notes_trim_and_held_status():
    from smc_scanner.brief import held_status, parse_notes, trim
    general, per = parse_notes("XAUUSD: gold is stretched || EURUSD: wait\nwatch the NY close")
    assert per == {"XAUUSD": "gold is stretched", "EURUSD": "wait"} and general == ["watch the NY close"]
    lines = [(0, "A" * 400), (2, "C" * 400), (1, "B" * 400), (0, "D" * 100)]
    out = trim(lines, 1000)
    assert len(out) <= 1000 and "A" * 400 in out and "D" * 100 in out and "C" * 400 not in out

    idx = pd.date_range("2026-12-15 10:00", periods=8, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": 3700.0, "high": 3720.0, "low": 3690.0, "close": 3715.0}, index=idx)
    h = dict(dir="SHORT", entry=3711.6, sl=3741.64, tp=3595.77, lots=0.43, fill="2026-12-15 12:00",
             model_invalid=3719.14)
    st = held_status("XAUUSD", h, df, 0.0, 3721.0, {"GBPUSD": 1.25})
    assert st["state"] == "open" and st["invalid_hit"] and np.isclose(st["pts"], -9.4)
    assert np.isclose(st["r"], -9.4 / 30.04) and np.isclose(st["gbp"], -9.4 * 0.43 * 100 / 1.25)
    assert held_status("XAUUSD", h, df, 0.0, 3716.0, {"GBPUSD": 1.25}, (3742.0, 3714.0))["state"] == "stopped"
    # first pool: not hit while the lows stay above it, hit once price (or the forming hour) trades through it
    hp = dict(h, model_pool=3640.77)
    assert held_status("XAUUSD", hp, df, 0.0, 3705.0, {"GBPUSD": 1.25})["pool_hit"] is False
    assert held_status("XAUUSD", hp, df, 0.0, 3705.0, {"GBPUSD": 1.25}, (3706.0, 3633.0))["pool_hit"] is True
    df.loc[idx[-1], "high"] = 3745.0
    assert held_status("XAUUSD", h, df, 0.0, 3721.0, {"GBPUSD": 1.25})["state"] == "stopped"


def test_brief_build_send_and_telegram(monkeypatch, tmp_path):
    from smc_scanner import brief
    from smc_scanner.alerts import Telegram, split_text
    df = synthetic("EURUSD", 5000, seed=21)
    setups = [s for s in detect_setups(df, P) if s["grade"] in ("A+", "A", "B")]
    s0 = next(s for s in setups if s["idx"] >= 300       # check() skips frames under 300 bars
              and simulate(df.iloc[:s["idx"] + 2], s, P)["status"] == "pending")
    cut = df.iloc[:s0["idx"] + 2]
    data = {"EURUSD": cut, "GBPUSD": synthetic("GBPUSD", 5000, seed=4)}
    rates = {k: float(v.close.iloc[-1]) for k, v in data.items()}
    ms = brief.order(brief.build_markets(data, P, {}, rates, {}, {}))
    assert [m["sym"] for m in ms][0] == "EURUSD"          # the market with a setup goes first
    cap = brief.caption(ms[0], "my own note")
    assert len(cap) <= brief.CAPTION and "EURUSD" in cap and "SETUP" in cap and "my own note" in cap
    assert all(len(brief.caption(m)) <= brief.CAPTION for m in ms)
    ov = brief.overview(ms, pd.Timestamp("2026-12-15 18:00", tz="UTC"), ["be careful"])
    assert "EURUSD" in ov and "be careful" in ov and brief.DISCLAIMER in ov
    assert '"live"' not in brief.page(ms, pd.Timestamp.now(tz="UTC")) and "const D=" in brief.page(
        ms, pd.Timestamp.now(tz="UTC"))

    class Rec:
        def __init__(self):
            self.texts, self.images = [], []

        def send_text(self, t):
            self.texts.append(t)
            return True

        def send_image(self, path, c):
            self.images.append((path, c))
            return True
    rec = Rec()
    brief.send([rec], "overview", [(tmp_path / "a.png", "cap one"), (None, "cap two")], pause=0)
    assert rec.texts == ["overview", "cap two"] and rec.images == [(tmp_path / "a.png", "cap one")]

    calls = []

    class R:
        status_code = 200

    monkeypatch.setattr("smc_scanner.alerts.requests.post", lambda url, **kw: calls.append((url, kw)) or R())
    t = Telegram("T", "42")
    assert t.send_text("line\n" * 2500) and len(calls) == 4       # 12,500 characters -> 4 messages
    assert all(len(c[1]["data"]["text"]) <= 4000 and "parse_mode" not in c[1]["data"] for c in calls)
    png = tmp_path / "x.png"
    png.write_bytes(b"png")
    assert t.send_image(png, "c" * 2000) and calls[-1][0].endswith("/botT/sendPhoto")
    assert len(calls[-1][1]["data"]["caption"]) <= 1024 and calls[-1][1]["data"]["chat_id"] == "42"
    assert split_text("short") == ["short"] and split_text("  ") == []


def test_alert_text_uses_broker_prices_when_offset_given():
    from smc_scanner.alerts import check
    df = synthetic("EURUSD", 5000, seed=21)
    setups = [s for s in detect_setups(df, P) if s["grade"] in ("A+", "A", "B")]
    s0 = next(s for s in setups if s["idx"] >= 300       # check() skips frames under 300 bars
              and simulate(df.iloc[:s["idx"] + 2], s, P)["status"] == "pending")
    cut = {"EURUSD": df.iloc[:s0["idx"] + 2]}
    plain = check(cut, P, {}, "B", lookback=3, track_bars=10_000)[0][1]
    shifted = check(cut, P, {}, "B", lookback=3, track_bars=10_000, offs={"EURUSD": -0.05})[0][1]
    assert f"{s0['entry']:.5f}" in plain and "broker terms" not in plain
    assert f"{s0['entry'] - 0.05:.5f}" in shifted and f"{s0['sl'] - 0.05:.5f}" in shifted
    assert "broker terms (Yahoo feed -0.05)" in shifted
    # follow-ups say whose order it is and are shifted the same way
    state = {}
    for end in range(s0["idx"] + 2, s0["idx"] + 400):
        msgs = check({"EURUSD": df.iloc[:end]}, P, state, "B", lookback=3, track_bars=10_000,
                     offs={"EURUSD": -0.05})
        ups = [m for m in msgs if " LIMIT " not in m[0]]
        if ups:
            assert "model's own order, not your demo trade" in ups[0][1] and "broker terms" in ups[0][1]
            break
    else:
        raise AssertionError("no follow-up produced")


def test_live_offsets_compare_cash_and_futures_at_the_same_minutes(monkeypatch):
    """Overnight the cash index is shut: the offset must be the basis at the cash close, not
    cash-close minus the futures price hours later (which folds the overnight move in)."""
    import yfinance
    from smc_scanner import radar

    cash_idx = pd.date_range("2026-12-15 20:00", periods=60, freq="1min", tz="UTC")      # cash stops at 20:59
    fut_idx = pd.date_range("2026-12-15 20:00", periods=9 * 60, freq="1min", tz="UTC")   # futures run on to 05:00
    cash = pd.Series(25000.0, index=cash_idx)
    fut = pd.Series(25300.0, index=fut_idx)              # basis is 300 ...
    fut.iloc[60:] += 250.0                               # ... then futures rally 250 overnight

    class Fake:
        def __init__(self, tk):
            self.tk = tk

        def history(self, period, interval):
            s = cash if self.tk.startswith("^") else fut
            return pd.DataFrame({"Close": s})

    monkeypatch.setattr(yfinance, "Ticker", Fake)
    off = radar.live_offsets()
    assert abs(off["NAS100"] - (-300.0)) < 1e-9 and abs(off["US30"] - (-300.0)) < 1e-9, off
    assert off["XAUUSD"] == radar.GOLD_BASIS


def test_lower_min_rr_only_adds_setups_and_never_moves_a_target_further_away():
    assert Params().min_rr == 1.0
    p3, p1 = Params(min_rr=3.0), Params(min_rr=1.0)
    seen = 0
    for seed in (3, 5, 7):
        df = synthetic("X", 3000, seed=seed)
        a = {(s["idx"], s["direction"]): s for s in detect_setups(df, p3)}
        b = {(s["idx"], s["direction"]): s for s in detect_setups(df, p1)}
        assert set(a) <= set(b), "relaxing the minimum must not remove setups"
        for k, s in a.items():
            t = b[k]
            seen += 1
            assert t["entry"] == s["entry"] and t["sl"] == s["sl"] and t["tp1"] == s["tp1"]
            assert t["rr"] <= s["rr"] + 1e-9 and t["rr"] >= p1.min_rr - 1e-9
            assert (t["tp"] <= s["tp"] + 1e-9) if s["direction"] == "LONG" else (t["tp"] >= s["tp"] - 1e-9)
    assert seen >= 3, "synthetic data should produce some setups"


def test_live_price_uses_futures_while_the_cash_index_is_shut(monkeypatch):
    import yfinance
    from smc_scanner import radar

    now = pd.Timestamp.now(tz="UTC").floor("min")
    futures = pd.Series(26_300.0, index=pd.date_range(now - pd.Timedelta(minutes=120), now - pd.Timedelta(minutes=10), freq="1min"))
    shut = pd.Series(25_728.0, index=pd.date_range(now - pd.Timedelta(hours=17), now - pd.Timedelta(hours=16), freq="1min"))
    open_ = pd.Series(26_010.0, index=pd.date_range(now - pd.Timedelta(minutes=60), now - pd.Timedelta(minutes=2), freq="1min"))
    cash = {"s": shut}

    class Fake:
        def __init__(self, tk):
            self.s = cash["s"] if tk.startswith("^") else futures

        def history(self, period, interval):
            return pd.DataFrame({"Close": self.s, "High": self.s + 1, "Low": self.s - 1})

    monkeypatch.setattr(yfinance, "Ticker", Fake)
    px, t, hi, lo = radar.live_price("NAS100", -283.0)       # cash shut: futures + offset
    assert abs(px - (26_300.0 - 283.0)) < 1e-9 and t == futures.index[-1]
    cash["s"] = open_                                          # cash open: its own price, no offset
    px, t, hi, lo = radar.live_price("NAS100", -283.0)
    assert abs(px - 26_010.0) < 1e-9 and t == open_.index[-1]


def test_every_signal_message_starts_with_its_grade_and_c_grade_exists():
    from smc_scanner.alerts import new_setup_message, update_message
    from smc_scanner.smc import grade
    assert [grade(x) for x in (100, 85, 84, 70, 69, 55, 54, 40)] == ["A+", "A+", "A", "A", "B", "B", "C", "C"]
    seen = set()
    for seed in (3, 5, 7, 11):
        df = synthetic("EURUSD", 4000, seed=seed)
        for s in detect_setups(df, P):
            seen.add(s["grade"])
            tag = f"[{s['grade']} {s['score']}] "
            assert new_setup_message("EURUSD", s, float(df.close.iloc[-1]), P)[0].startswith(tag)
            assert update_message("EURUSD", s, "win", 2.0)[0].startswith(tag)
    assert "C" in seen and not P.require_sweep and P.min_score == 40


# ---------------------------------------------------------------- EXECUTE NOW (market-order view)
def test_market_view_geometry_and_skip_price():
    from smc_scanner.execnow import market_view
    # long: stop 1.0990, target 1.1040; reward:risk from the price now must be at least 1
    ok = market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1010, 0.0010)
    assert ok["ok"] and abs(ok["rr"] - 1.5) < 1e-9 and abs(ok["skip_price"] - 1.1015) < 1e-9
    edge = market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1015, 0.0010)
    assert abs(edge["rr"] - 1.0) < 1e-9 and edge["ok"]
    assert not market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1020, 0.0010)["ok"]          # only 1:0.8 left
    assert "keep the limit" in market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1020, 0.0010)["reason"]
    assert "past the stop" in market_view("LONG", 1.1000, 1.0990, 1.1040, 1.0985, 0.0010)["reason"]
    assert "past the target" in market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1045, 0.0010)["reason"]
    assert "ATR away" in market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1010, 0.0003)["reason"]
    # a quote more than 3 minutes old (gold / index futures run ~10 min late) is not "now"
    old = market_view("LONG", 1.1000, 1.0990, 1.1040, 1.1010, 0.0010, age_min=10.0)
    assert not old["ok"] and "10 min old" in old["reason"]
    assert "no live quote" in market_view("LONG", 1.1, 1.099, 1.104, 1.101, 0.001, age_min=None)["reason"]
    # short mirrors it
    sh = market_view("SHORT", 1.1000, 1.1010, 1.0960, 1.0990, 0.0010)
    assert sh["ok"] and abs(sh["rr"] - 1.5) < 1e-9 and abs(sh["skip_price"] - 1.0985) < 1e-9
    assert not market_view("SHORT", 1.1000, 1.1010, 1.0960, 1.0984, 0.0010)["ok"]
    # a stricter min_rr moves the skip price toward the stop
    assert abs(market_view("LONG", 1.1, 1.099, 1.104, 1.101, 0.001, min_rr=2.0)["skip_price"] - 1.1006666) < 1e-6


def _moderate_pending(df):
    """A pending setup right after it formed whose stop-to-target span is small enough to be tradable at market."""
    for s in detect_setups(df, P):
        if (s["grade"] in ("A+", "A", "B") and s["idx"] >= 300 and abs(s["tp"] - s["sl"]) <= 9 * s["atr"]
                and simulate(df.iloc[:s["idx"] + 2], s, P)["status"] == "pending"):
            return s
    raise AssertionError("no suitable setup in the synthetic data")


def test_new_setup_message_says_execute_now_only_when_the_market_still_pays():
    from smc_scanner.execnow import market_view
    from smc_scanner.alerts import new_setup_message
    df = synthetic("EURUSD", 5000, seed=21)
    s = _moderate_pending(df)
    px = float(df.close.iloc[s["idx"] + 1])
    S, T = s["sl"], s["tp"]
    now = S + (T - S) / 3.0                                   # one third of the way to the target: 1:2 left
    m = market_view(s["direction"], s["entry"], S, T, now, s["atr"], P.min_rr, P.max_risk_atr, 0.5)
    m.update(lots=0.37, risk_gbp=1000.0)
    tag = f"[{s['grade']} {s['score']}] "
    title, body = new_setup_message("EURUSD", s, px, P, 0.0, m)
    assert title.startswith(tag) and "EXECUTE NOW" in title and " LIMIT " not in title
    assert "EXECUTE NOW - " in body and f"{now:.5f}" in body and "Lots    0.37" in body
    assert "Skip it if price is already" in body and "Or wait:" in body and "LIMIT" in body
    assert not any(ch in title + body for ch in "<>&")        # Telegram parses these messages as HTML
    # not worth it now: the plain limit alert plus one line saying why
    late = market_view(s["direction"], s["entry"], S, T, now, s["atr"], P.min_rr, P.max_risk_atr, 10.0)
    title2, body2 = new_setup_message("EURUSD", s, px, P, 0.0, late)
    assert title2.startswith(tag) and " LIMIT " in title2 and "EXECUTE" not in title2 + body2
    assert "Market  not now: price feed is 10 min old" in body2 and "Entry   " in body2
    # no market view at all: exactly the old message
    title3, body3 = new_setup_message("EURUSD", s, px, P)
    assert title3 == title2 and "Market" not in body3 and "Entry   " in body3
    # broker offset: prices in the market view are already broker terms and are not shifted twice
    m2 = market_view(s["direction"], s["entry"] - 0.05, S - 0.05, T - 0.05, now - 0.05, s["atr"], P.min_rr, P.max_risk_atr, 0.5)
    t4, b4 = new_setup_message("EURUSD", s, px, P, -0.05, m2)
    assert f"{now - 0.05:.5f}" in b4 and f"{now - 0.10:.5f}" not in b4


def test_check_attaches_the_market_view_and_never_loses_the_alert(monkeypatch, capsys):
    from smc_scanner.alerts import check
    from smc_scanner.snapshot import build_page, slip_text
    df = synthetic("EURUSD", 5000, seed=21)
    data = {"EURUSD": df, "GBPUSD": synthetic("GBPUSD", 5000, seed=4)}
    s0 = _moderate_pending(df)
    cut = {k: v.iloc[:s0["idx"] + 2] for k, v in data.items()}
    now = s0["sl"] + (s0["tp"] - s0["sl"]) / 3.0
    kw = dict(lookback=3, track_bars=10_000)
    attach = []
    msgs = check(cut, P, {}, "B", attach=attach, live=lambda sym: (now, 0.5), **kw)
    title, body = msgs[0]
    assert "EXECUTE NOW" in title and attach[0][2]["mkt"]["ok"] and attach[0][2]["mkt"]["lots"] > 0
    # the same market view feeds the photo caption, which must stay inside Telegram's 1000 characters
    html, pick = build_page("EURUSD", attach[0][2], cut, P)
    t2, b2 = slip_text("EURUSD", pick, 0.0, attach[0][2]["mkt"])
    assert t2.startswith(f"[{s0['grade']} {s0['score']}] ") and "EXECUTE NOW" in t2 and "Lots" in b2
    assert len(f"<b>{t2}</b>\n<pre>{b2}</pre>") <= 1000 and not any(ch in t2 + b2 for ch in "<>&")
    t3, b3 = slip_text("EURUSD", pick, 0.0, dict(attach[0][2]["mkt"], ok=False, reason="only 1:0.4 left"))
    assert " LIMIT " in t3 and "Market  not now: only 1:0.4 left" in b3 and "Lots" in b3
    assert slip_text("EURUSD", pick) == slip_text("EURUSD", pick, 0.0, None) and " LIMIT " in slip_text("EURUSD", pick)[0]
    # no quote -> a 'not now' line; a quote function that blows up -> the plain alert still goes out
    msgs = check(cut, P, {}, "B", live=lambda sym: None, **kw)
    assert " LIMIT " in msgs[0][0] and "no live quote" in msgs[0][1]

    def boom(sym):
        raise RuntimeError("feed down")
    msgs = check(cut, P, {}, "B", live=boom, **kw)
    assert len(msgs) == 1 and " LIMIT " in msgs[0][0] and "Market" not in msgs[0][1]
    assert "[execnow] EURUSD: feed down" in capsys.readouterr().out
    assert " LIMIT " in check(cut, P, {}, "B", **kw)[0][0]


def test_live_quotes_reports_age_and_asks_each_market_once(monkeypatch):
    from smc_scanner import radar
    from smc_scanner.alerts import live_quotes
    calls = []

    def fake(sym, off=0.0):
        calls.append(sym)
        if sym == "EURUSD":
            return 1.1, pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=2), 1.11, 1.09
        return None
    monkeypatch.setattr(radar, "live_price", fake)
    get = live_quotes({})
    px, age = get("EURUSD")
    assert px == 1.1 and 1.9 < age < 2.2 and get("EURUSD")[0] == 1.1 and get("GBPUSD") is None and get("GBPUSD") is None
    assert calls == ["EURUSD", "GBPUSD"]


def test_ticket_from_distances_matches_ticket_and_sizes_a_market_order():
    from smc_scanner.radar import ticket, ticket_dist
    rates = {"GBPUSD": 1.27, "USDJPY": 160.0}
    a = ticket("USDJPY", dict(entry=161.816, sl=161.951, tp=160.783), rates, 0.0)
    b = ticket_dist("USDJPY", 161.951 - 161.816, 161.816 - 160.783, rates)
    assert a == b
    c = ticket_dist("USDJPY", 161.951 - 161.55, 161.55 - 160.783, rates)       # a market order has a wider stop
    assert c["lots"] < a["lots"] and abs(c["risk_gbp"] - 1000) < 5


def test_no_execute_now_for_gold_or_indices_without_a_broker_offset():
    from smc_scanner.alerts import market_now, _rates
    df = synthetic("EURUSD", 5000, seed=21)
    s = _moderate_pending(df)
    now = s["sl"] + (s["tp"] - s["sl"]) / 3.0
    rates = _rates({"EURUSD": df})
    assert market_now("EURUSD", s, P, 0.0, lambda sym: (now, 0.5), rates)["ok"]
    for sym in ("NAS100", "US30", "XAUUSD"):
        m = market_now(sym, s, P, 0.0, lambda sym: (now, 0.5), rates)
        assert not m["ok"] and "no live quote" in m["reason"]


def test_run_wires_live_quotes_into_the_alert(monkeypatch, capsys, tmp_path):
    from smc_scanner import alerts, radar
    df = synthetic("EURUSD", 5000, seed=21)
    s0 = _moderate_pending(df)
    cut = {"EURUSD": df.iloc[:s0["idx"] + 2]}
    now = s0["sl"] + (s0["tp"] - s0["sl"]) / 3.0
    monkeypatch.setattr(alerts, "_offsets", lambda: {})
    monkeypatch.setattr(radar, "live_price", lambda sym, off=0.0: (
        now, pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=1), now, now))
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST"):
        monkeypatch.delenv(k, raising=False)
    alerts.run(lambda: cut, P, str(tmp_path / "state.json"), "C", loop=False, every_min=60)
    out = capsys.readouterr().out
    assert "EXECUTE NOW at market" in out and "checked 1 markets, 1 alert(s)" in out
