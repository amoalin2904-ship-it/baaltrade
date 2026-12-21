# SMC Scanner — Forex majors, Gold, NASDAQ, Dow Jones

Scans **EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD, USDCAD, NZDUSD, XAUUSD (Gold), NAS100, US30**
(optional crosses: EURJPY, GBPJPY, EURGBP, AUDJPY, EURAUD, GBPAUD) for Smart Money Concept
setups with at least 1:3 reward:risk, and backtests the same rules on history.

## Install & run
```bash
pip install -r requirements.txt
python -m smc_scanner scan                 # live setups now (Yahoo Finance data)
python -m smc_scanner backtest             # ~2 years of 1H history, costs included
python -m smc_scanner demo                 # offline smoke test on synthetic data
```
Useful options:
```
--ltf 15m --htf 1h        intraday mode (Yahoo gives only ~60 days of 15m)
--min-rr 4                demand bigger winners (fewer trades)
--min-score 70            only A / A+ setups
--entry ob_mid|fvg        entry at OB 50% (mean threshold) or the FVG instead of OB body
--crosses                 add the major crosses
--symbols XAUUSD,NAS100   only these
--data-dir ./csv          use your broker's data: files named EURUSD.csv, XAUUSD.csv ...
                          columns time,open,high,low,close (UTC)
--csv out.csv             save setups / trade list
```

## The model (long; shorts are the exact mirror)
| Step | SMC concept | Rule |
|---|---|---|
| 1 | HTF bias | 4H structure is bullish (last break of structure was up) |
| 2 | Liquidity sweep | pullback leg trades below a prior swing low (sell-side liquidity taken); scored, not required, since 16 Dec 2026 |
| 3 | CHoCH / BOS | 1H closes above the last swing high |
| 4 | Displacement | the impulse leaves a bullish Fair Value Gap |
| 5 | Order block | last down-close candle before the impulse; **limit buy at its body top** |
| 6 | Stop | below the swept low / OB low + 0.1 ATR |
| 7 | Target | nearest **unswept buy-side liquidity** (LTF or HTF swing high) at least `min_rr` away (1R by default since 16 Dec 2026; it was 3R) |

Score (0–100): HTF aligned 40, sweep 20, CHoCH 5, strong displacement 10, entry in HTF
discount 10, formed in London (07–10 UTC) / NY (12–15 UTC) kill zone 10, RR ≥ 4 5.
Grades: A+ ≥ 85, A ≥ 70, B ≥ 55, C ≥ 40. Every alert, follow-up and brief line carries its grade, e.g.
`[A 78] SELL LIMIT EURUSD  1:3.2`. A setup still needs the 4H trend (40 points), so the lowest possible
score is 40; without a sweep a setup tops out at 80 and most land in B or C.

Orders stay live for 24 bars, are cancelled if price reaches the target first, and filled
trades are closed after 150 bars if neither stop nor target is hit.

## Backtest honesty
* No look-ahead: swings count only once confirmed, HTF data only once the HTF bar has
  closed; a test checks that setups don't change when future bars are added.
* Conservative fills: a bar that touches stop and target counts as a loss; no profit on the
  fill bar; spread/commission (`config.py: COSTS`) is charged on every trade.
* Gold and indices use futures (GC=F, NQ=F, YM=F) as a proxy for XAUUSD/NAS100/US30 CFDs.
  Kill zones are fixed UTC hours (they drift an hour with daylight saving).

Run `backtest` on real data before trading anything and judge it by expectancy (R per trade)
and drawdown over a decent number of trades. Past results don't guarantee future ones.

## Tests
```bash
pip install pytest && python -m pytest -q tests
```

## Results on real data (Yahoo 1H, Mar 2024 – Dec 2026, costs included)
* **Every grade (the defaults since 16 Dec 2026: sweep optional, score 40 and up, 1R minimum; 10 markets,
  144 weeks).** About 10 new setups a week across all markets, 498 trades, 21% win rate, **−0.20R per trade**:

  | grade | trades | new setups / week | win rate | expectancy |
  |------:|-------:|------------------:|---------:|-----------:|
  | A+    | 66     | 1.8               | 29%      | +0.17R     |
  | A     | 85     | 1.9               | 21%      | −0.29R     |
  | B     | 154    | 2.8               | 19%      | −0.16R     |
  | C     | 193    | 3.3               | 19%      | −0.33R     |

  Only A+ finished positive, and 66 trades is too few to call it an edge. The lower grades are there so
  you can see every setup, not because they tested better.
* **Minimum reward:risk (checked 16 Dec 2026, 10 markets, 144 weeks):** at a 1R minimum, 55% of trades get
  a target closer than 3R. Those win more often (about 37%) but pay less, and the trades that still have a
  far target win only about 11%. So the overall win rate moves just 22% to 25% and expectancy does not improve.

  | min R | trades | win rate | avg win | expectancy | profit factor | max drawdown |
  |------:|-------:|---------:|--------:|-----------:|--------------:|-------------:|
  | 3.0   | 159    | 22%      | +3.96R  | +0.03R     | 1.04          | 22.6R        |
  | 2.0   | 168    | 24%      | +3.09R  | −0.05R     | 0.94          | 18.1R        |
  | 1.5   | 165    | 24%      | +2.76R  | −0.14R     | 0.83          | 23.8R        |
  | 1.0   | 162    | 25%      | +2.56R  | −0.15R     | 0.81          | 26.0R        |

  All of these are within noise of zero (about ±0.15R at this trade count). The default is 1R
  because that is the trade-off the user chose; it is not an improvement in the backtest.
* Default settings: 159 trades, 22% win rate, average winner +4.0R, **expectancy +0.03R/trade**
  (profit factor 1.04, max drawdown 22.6R). That's breakeven.
* 256 setting combinations tuned on data up to Jun 2026, then checked on Jun–Dec 2026:
  median −0.11R/trade; the best tuned settings (+0.21R before Jun 2026, not statistically
  significant) turned negative (−0.19R) after Jun 2026.
* With all filters off (963 trades): +0.08R before costs, −0.015R after. No single factor
  (sweep, kill zone, discount, displacement, CHoCH vs BOS) was significant on its own.

Conclusion: as coded, this 1H/4H model has **no proven edge**. Use it as a screener that
finds setups for you to judge, not as an automatic trading system.

## Results: 15-minute entries (HistData 1-min data, Jan 2020 – Nov 2026, 9 markets, no Dow)
`python -m smc_scanner.histdata --start 2020 --out data15` then
`python scripts/walkforward.py --data-dir data15 --server-time utc --ltf 15m --split 2025-01-01`
* 96 setting combinations (1H/4H bias, min RR 2/3/4, OB body/mid entry, sweep on/off, 4 score
  thresholds): **every one lost money** both in 2020–2024 and in 2025–2026.
  Median −0.25R/trade; the best 2020–2024 settings lost −0.45R/trade in 2025–2026.
* Default settings (15m / 1H): 2,211 trades, 18.9% win rate, **+0.02R/trade before costs,
  −0.17R after**. Spread costs ~0.06–0.28R per trade on 15m because stops are tight.
* Higher scores did not help (A+ setups were the worst group).

Conclusion: across 1H and 15m, ~7 years and 9–10 markets, this mechanical SMC model shows no
edge, and on 15m costs make it a clear loser.

### Stricter 15m variants (17 Dec 2026)
`python scripts/ltf_study.py --data-dir data15`. Same data, costs included, today's defaults
(min 1R, score 40 and up). New optional rules, all off by default: a bias stack
(4H and 1H must agree), `fvg_stop` (stop just beyond the far edge of the entry gap, so a fill through it
means the gap was not respected), kill-zone only, and a cost cap (skip setups whose spread is more than
15% of the stop).

| variant | setups / week (9 markets) | trades | win rate | before costs | after costs |
|---|---:|---:|---:|---:|---:|
| today's rules, 15m entry, 1H bias | 41 | 5,327 | 24% | +0.02R | −0.19R |
| + 4H and 1H bias stack | 24 | 3,198 | 24% | +0.02R | −0.20R |
| gap respected (16 variants) | 0.3 to 9 | 36 to 1,632 | 11 to 24% | −0.08 to +0.19R | −0.06 to −0.50R |

Spread cost averaged 0.21R per trade on the loose version and 0.27R on the gap-stop version, which is
larger than any before-cost result. No variant was positive after costs in both 2020–2024 and
2025–2026; the few positive pieces were 30 to 140 trades, too few to trust. The news filter cannot be
backtested here (no historical calendar), so it is not in these numbers.

### 1-minute execution with 15m confluence (21 Dec 2026)
Question: do market entries on the 1-minute chart, with 15-minute break of structure and fair value gap as confluence, beat
the resting limit order? `python scripts/dl1m.py data1m EURUSD,...` then `python scripts/topdown_1m.py EURUSD,... 1 out.csv`.
HistData 1-minute bars, Jan 2020 to Nov 2026, 9 markets (no Dow), 3,393 setups of the 1H model (every grade), costs included.
Entries use one pre-set rule each (nothing tuned): "tight stop" = beyond the last 2 hours' low or high, never wider than the
setup's stop; "15m confluence" = a 15m close beyond the previous 8 bars' range plus an unfilled 15m gap of 0.1 ATR or more,
both in the last 2 hours; "1m trigger" = a 1m close beyond the last 10 bars within 60 minutes of the signal; all need 1R or
more to the target at the entry price.

| variant (order sent 1 minute after the signal) | trades | win rate | before costs | after costs | 2020-24 | 2025-26 |
|---|---:|---:|---:|---:|---:|---:|
| limit at the order block (today) | 1,331 | 22% | -0.09R | -0.18R | -0.14R | -0.29R |
| market at signal, setup's own stop | 599 | 45% | +0.09R | +0.05R | +0.06R | +0.02R |
| market, tight 2h stop | 1,331 | 34% | -0.04R | -0.13R | -0.13R | -0.13R |
| + 15m BoS and FVG confluence | 1,014 | 35% | -0.03R | -0.12R | -0.11R | -0.15R |
| + 1m break trigger | 1,085 | 32% | -0.04R | -0.13R | -0.10R | -0.20R |
| 1m trigger, 1m-swing stop | 2,459 | 24% | -0.04R | -0.25R | -0.25R | -0.25R |

* Only 22% of setups still offer 1R or more at the market price right after the signal; the rest (the usual "it left without us"
  cases) have most of the move already behind them.
* Market at signal with the setup's stop: +0.05R a trade, 95% interval -0.05R to +0.15R (5-minute delay), sign flips between
  years and markets. Not distinguishable from zero. The tighter 15m/1m versions lose in both halves; spread is 0.09R a
  trade on a 2h stop and 0.20R on a 1m-swing stop.
* This tests mechanical rules only. Discretionary reading of the 15m and 1m charts is not covered.

## Alerts
Sends a message when a new setup forms (entry, stop, target, RR, why), then follow-ups when it
fills, hits target, gets stopped, or is cancelled. Nothing is sent twice (`alerts_state.json`).
```bash
python -m smc_scanner alert                    # check once
python -m smc_scanner alert --loop             # keep running, check after every 1H bar
python -m smc_scanner alert --loop --min-grade B --ltf 15m --htf 1h --every 15
```
Channels (set as environment variables, or as GitHub secrets for the workflow):
* Telegram: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (create a bot with @BotFather, message it once,
  then read your chat id from `https://api.telegram.org/bot<TOKEN>/getUpdates`).
* Email: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `ALERT_EMAIL_TO`
  (Gmail: smtp.gmail.com, 587, and an App Password).

24/7 without your computer: push this folder to a GitHub repository, add the secrets under
Settings → Secrets and variables → Actions; `.github/workflows/alerts.yml` runs every hour.

Reminder: the backtests above found no edge in taking every signal. Treat alerts as a
shortlist to judge yourself.

### Chart images in Telegram

When Telegram is configured, each new-setup alert is sent as a **photo**: the 1-hour chart with the sweep,
break, fair value gaps, order block, entry/stop/target drawn on it, the working out and the entry slip
(lots for 1% risk of a GBP 100,000 account; change with `SMC_ACCOUNT_GBP` / `SMC_RISK_PCT`). The caption
is the slip as text. If rendering fails the plain-text alert is sent instead.

* Rendering uses Playwright; the first image on a fresh runner installs Chromium (about a minute).
* Prices are shifted to broker terms: gold by `SMC_GOLD_BASIS` (default -22.5, spot minus GC=F, measure it on
  your own platform and set it as a repository variable if it drifts), NAS100/US30 by the cash index basis.
* Locally: `python scripts/markup.py` (map of all markets + alert levels), `python scripts/slip.py XAUUSD`
  (full rescan + slip), `python scripts/watch.py` (price-level watcher).

### Market brief: everything the model is thinking, on Telegram

`python -m smc_scanner brief` sends one overview message, then a **chart photo for every market** with a caption
that says what the model sees: 4H/1H bias and range position, live price and day move, any setup with its slip,
your own open trade from `held.json` (floating R and £, and whether the model's idea is still valid), the liquidity
it is watching and whether that has already traded, what has to happen next, and which rule stopped each recent
structure break from becoming a trade (`why_not`). Nothing is invented: when no setup passes, the brief says so.

On GitHub: **Actions → SMC alerts → Run workflow → tick `brief`**. The optional `notes` box adds your own read:
a line `XAUUSD: text` goes under that market's chart, anything else goes in the overview (separate lines with `||`).
Notes are passed to the job as data, never spliced into a command.

`held.json` (repo root) describes trades you hold, in broker prices, e.g. `{"XAUUSD": {"dir": "SHORT", "entry": 3711.6,
"sl": 3741.64, "tp": 3595.77, "lots": 0.43, "fill": "2026-12-15 13:16", "model_invalid": 3719.14}}`. Delete the entry when
the trade is closed. Keep the repository private if you do not want those levels public.
