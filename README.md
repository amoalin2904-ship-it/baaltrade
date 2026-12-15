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
| 2 | Liquidity sweep | pullback leg trades below a prior swing low (sell-side liquidity taken) |
| 3 | CHoCH / BOS | 1H closes above the last swing high |
| 4 | Displacement | the impulse leaves a bullish Fair Value Gap |
| 5 | Order block | last down-close candle before the impulse; **limit buy at its body top** |
| 6 | Stop | below the swept low / OB low + 0.1 ATR |
| 7 | Target | nearest **unswept buy-side liquidity** (LTF or HTF swing high) ≥ 3R away |

Score (0–100): HTF aligned 40, sweep 20, CHoCH 5, strong displacement 10, entry in HTF
discount 10, formed in London (07–10 UTC) / NY (12–15 UTC) kill zone 10, RR ≥ 4 5.
Grades: A+ ≥ 85, A ≥ 70, B ≥ 55.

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
