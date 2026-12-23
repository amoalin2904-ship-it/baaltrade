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

### Market entries on 1, 3, 5, 10 and 15 minute charts (21 Dec 2026)
Question: can the model be executed on the lower charts with market orders, and does that beat the 1H limit order we alert on?
`python scripts/dl1m.py data1m EURUSD,...`, then `python scripts/ltf_market_study.py all rows.csv` and
`python scripts/ltf_market_summary.py rows.csv --delay 3 --compact` (also `--cap`, `--paired`, `--by sym|grade|year MODEL TF`).
Same data as above (HistData 1-minute bars, Jan 2020 to Nov 2026, 9 markets, no Dow), costs included, every stop and target walked
on the 1-minute bars (stop first when one bar touches both), one position per market at a time, market order 3 minutes after the
signal candle closes (1 and 5 minutes tell the same story). Nothing was tuned: the trigger lengths and windows were fixed before the first run.

* **V0** today's alerts: 1H setup, limit order at the order block. **B0** the same setups, market order right after the signal, the setup's
  own stop and target, only when 1R or more is still left from the market price.
* **A** the whole model run on the 1, 3, 5, 10 or 15 minute chart itself (4H and 1H bias), market order at the next bar's open, RR 1 or
  better from there. **A-lim** the same signals as limit orders.
* **B** 1H setup, then the first break of structure on the lower chart (close beyond the previous 10, 8, 12, 6, 8 bars for 1, 3, 5, 10,
  15m) within 60 minutes (120 for 10 and 15m), market order, the 1H stop and target.
* **C1** 1H setup, wait for price to pull back into the order block, then the first lower-chart break of structure, market order, the 1H
  stop. **C2** the same with a tight stop under the pullback low.

| Variant | Chart | Trades | /week | Win | Gross R | Net R | 95% range | Net R, spread <= 15% of stop (trades) |
|---|---|--:|--:|--:|--:|--:|---|--:|
| V0  1H limit (today's alerts) | 1H | 1,278 | 3.6 | 22% | -0.09 | **-0.18** | -0.29 to -0.08 | -0.12 (1,061) |
| B0  1H signal, market at once | 1H | 561 | 1.6 | 43% | +0.08 | **+0.04** | -0.07 to +0.14 | +0.04 (559) |
| A-lim  model on the LTF chart, limit | 1m | 68,516 | 191.4 | 22% | -0.01 | **-0.98** | -1.00 to -0.97 | -0.14 (2,957) |
| A-lim  model on the LTF chart, limit | 3m | 19,275 | 53.8 | 23% | -0.02 | **-0.55** | -0.57 to -0.52 | -0.08 (2,333) |
| A-lim  model on the LTF chart, limit | 5m | 10,637 | 29.7 | 22% | -0.07 | **-0.48** | -0.52 to -0.44 | -0.11 (1,874) |
| A-lim  model on the LTF chart, limit | 10m | 4,996 | 14.0 | 22% | -0.04 | **-0.31** | -0.37 to -0.26 | -0.16 (1,552) |
| A-lim  model on the LTF chart, limit | 15m | 3,379 | 9.4 | 24% | +0.02 | **-0.20** | -0.27 to -0.13 | -0.05 (1,477) |
| A  model on the LTF chart, market | 1m | 50,447 | 140.9 | 32% | +0.10 | **-1.25** | -1.63 to -0.99 | -0.12 (5,864) |
| A  model on the LTF chart, market | 3m | 11,567 | 32.3 | 36% | +0.01 | **-0.33** | -0.36 to -0.30 | -0.10 (3,605) |
| A  model on the LTF chart, market | 5m | 5,865 | 16.4 | 36% | -0.03 | **-0.26** | -0.29 to -0.22 | -0.11 (2,652) |
| A  model on the LTF chart, market | 10m | 2,519 | 7.0 | 37% | -0.05 | **-0.18** | -0.23 to -0.13 | -0.12 (1,779) |
| A  model on the LTF chart, market | 15m | 1,605 | 4.5 | 36% | -0.08 | **-0.18** | -0.24 to -0.12 | -0.19 (1,314) |
| B  1H setup + LTF break, market | 1m | 558 | 1.6 | 42% | +0.05 | **+0.01** | -0.09 to +0.12 | +0.02 (553) |
| B  1H setup + LTF break, market | 3m | 318 | 0.9 | 43% | +0.04 | **+0.01** | -0.13 to +0.14 | +0.01 (317) |
| B  1H setup + LTF break, market | 5m | 172 | 0.5 | 42% | +0.01 | **-0.03** | -0.21 to +0.15 | -0.02 (171) |
| B  1H setup + LTF break, market | 10m | 235 | 0.7 | 39% | -0.06 | **-0.10** | -0.26 to +0.05 | -0.10 (232) |
| B  1H setup + LTF break, market | 15m | 161 | 0.4 | 42% | -0.00 | **-0.04** | -0.22 to +0.15 | -0.03 (160) |
| C1  1H setup, pullback + LTF break | 1m | 940 | 2.6 | 25% | -0.07 | **-0.14** | -0.26 to -0.03 | -0.11 (834) |
| C1  1H setup, pullback + LTF break | 3m | 559 | 1.6 | 29% | -0.04 | **-0.10** | -0.24 to +0.03 | -0.08 (523) |
| C1  1H setup, pullback + LTF break | 5m | 148 | 0.4 | 32% | -0.04 | **-0.09** | -0.33 to +0.17 | -0.10 (146) |
| C1  1H setup, pullback + LTF break | 10m | 308 | 0.9 | 34% | +0.12 | **+0.06** | -0.13 to +0.27 | +0.00 (296) |
| C1  1H setup, pullback + LTF break | 15m | 93 | 0.3 | 41% | +0.15 | **+0.11** | -0.18 to +0.42 | +0.13 (92) |
| C2  = C1 with tight stop | 1m | 1,018 | 2.8 | 14% | +0.05 | **-0.19** | -0.40 to +0.04 | -0.08 (494) |
| C2  = C1 with tight stop | 3m | 660 | 1.8 | 18% | -0.05 | **-0.18** | -0.36 to +0.02 | -0.22 (459) |
| C2  = C1 with tight stop | 5m | 203 | 0.6 | 24% | -0.08 | **-0.17** | -0.43 to +0.12 | -0.16 (177) |
| C2  = C1 with tight stop | 10m | 402 | 1.1 | 26% | +0.13 | **+0.04** | -0.18 to +0.29 | +0.06 (350) |
| C2  = C1 with tight stop | 15m | 144 | 0.4 | 37% | +0.21 | **+0.15** | -0.14 to +0.45 | +0.18 (140) |

* The model run on the lower charts has no edge before costs (gross -0.08R to +0.10R) and the spread takes 0.1R (15m) to 0.5R (1m) of every
  trade: the median EURUSD stop is about 2 pips on the 1m chart, 4 on 3m, 6 on 5m, 10 on 10m and 12 on 15m against a 0.8 pip spread, and 89%
  of 1m signals have a spread above 15% of the stop. Net result: negative on every chart, worse the smaller it gets.
* Using the lower chart only to time a 1H setup (B, C1, C2) stays inside the noise. C1 10m/15m and C2 15m look positive (+0.06R to +0.15R) but
  have 93 to 308 trades and 95% ranges of roughly -0.15R to +0.45R, and they are the best looking of 25 variants tried, so expect them to shrink.
* Against entering at once on the very same setups (`--paired`), waiting for a lower-chart break (B) does not help (-0.00R to -0.14R). The
  pullback variants beat entering at once only on setups where price did pull back into the order block, and those are exactly the ones where
  entering at once lost (about -0.5R on 1m); the setups that never pulled back were entering-at-once winners. That is a run-or-pullback split,
  not a better entry technique.
* Entering at once (B0) is about +0.04R a trade, 1.6 trades a week over 9 markets, 95% range -0.07R to +0.14R, so not distinguishable from zero;
  by grade A+ +0.06R, A +0.18R, B +0.03R, C -0.04R (better for the higher grades, small samples); by year -0.09R to +0.28R.
* Not covered: news, discretionary reading of the lower charts, gold and indices at real-time prices, the Dow.

### Why the lower charts lose, and every fix tried (21 Dec 2026)
The model's win rate on the lower charts sits below the win rate those charts need. Is there a rule that lifts it to the level that pays after
the spread? `python scripts/ltf_market_proof.py rows.csv --delay 3 --charts docs` prints the tables below; the extra studies are
`scripts/ltf_candidates.py` with `scripts/ltf_candidates_report.py`, and `scripts/ltf_london_sweep.py`. Same data, costs and conventions as above.

![Win rate against the win rate needed](docs/ltf_win_rate_vs_needed.png)
![Average R per trade as the spread grows](docs/ltf_net_r_vs_spread.png)

Model on the lower chart, market order 3 minutes after the signal, only trades whose spread is at most 15% of the stop (the model's best case):

| Chart | Trades | Win | Needed to break even | Average R before spread | After spread | 95% range after spread |
|---|--:|--:|--:|--:|--:|---|
| 1m | 5,864 | 36% | 41% | -0.02 | **-0.12** | -0.15 to -0.09 |
| 3m | 3,605 | 37% | 42% | -0.01 | **-0.10** | -0.14 to -0.06 |
| 5m | 2,652 | 38% | 43% | -0.03 | **-0.11** | -0.17 to -0.06 |
| 10m | 1,779 | 38% | 43% | -0.04 | **-0.12** | -0.18 to -0.06 |
| 15m | 1,314 | 35% | 42% | -0.11 | **-0.19** | -0.25 to -0.11 |

Taking every signal instead, the win rates are 32%, 36%, 36%, 37% and 36% and they need 61%, 48%, 46%, 44% and 43% (spread 47%, 22%, 17%, 10%
and 8% of the median stop; 89%, 69%, 55%, 30% and 18% of signals have a spread above 15% of the stop).

* Before the spread the average trade is about zero (-0.11R to +0.10R across the charts and sets), so there is little for a better entry to keep.
  In the best-case set the spread takes 0.08R to 0.10R of every trade, and 0R or less is left even with a free spread (second chart). Over every
  signal the average spread is 1.35R on 1m (median 0.46R, because most stops are tiny), 0.34R on 3m, 0.23R on 5m, 0.13R on 10m and 0.10R on 15m.
* It loses in 6 or 7 of 7 years, in 6 to 9 of 9 markets and at every entry delay (1, 3 and 5 minutes).
* Stress tests do not change the sign (average R after spread, best-case set, 1m / 3m / 5m / 10m / 15m): counting every ambiguous 1-minute bar
  as a win -0.12 / -0.10 / -0.11 / -0.12 / -0.18; as half a win -0.12 / -0.10 / -0.11 / -0.12 / -0.18; swing length 8 -0.12 / -0.10 / -0.18 / -0.20 / -0.12;
  swing length 13 -0.12 / -0.14 / -0.18 / -0.13 / -0.05; stop of at least 1 ATR -0.13 / -0.14 / -0.12 / -0.11 / -0.18.
* **The win rate is a dial, not a goal.** Same entries and stops, only the target distance changed (5m chart, best-case set):

  | Target | Win | Needed | Net R |
  |---|--:|--:|--:|
  | model's own (nearest liquidity) | 38% | 43% | -0.12 |
  | fixed 0.5R | 66% | 73% | -0.10 |
  | fixed 1R | 48% | 54% | -0.11 |
  | fixed 2R | 30% | 34% | -0.12 |
  | fixed 3R | 21% | 24% | -0.12 |
  | the mirror trade (stop at the model's target, target at its stop) | 60% | 62% | -0.04 |

  A near target gives a win rate of 66% and needs 73%; a far one gives 21% and needs 24%. The gap, and the result, stay where they were
  (every chart: -0.06R to -0.22R). A strategy that "raises the win rate to the required level" by moving targets changes nothing.
* **Rules tried on the model's own trades** (all fixed before the run): daily trend agrees, 15-minute trend agrees, both (the 4-timeframe stack),
  volatility above or below normal, sweep plus displacement, change of character only, discount/premium, kill zone plus grade A or better, grade
  A+ only. Of 53 slices of 30+ trades one has an average above zero (10m, volatility above normal, +0.03R, range -0.13 to +0.18, negative in 2020-23),
  none has a 95% range above zero. The closest to break-even are kill-zone grade-A-or-better trades on 1m (win 40% against 41% needed, -0.02R,
  range -0.09 to +0.06) and 3m (41% against 42%, -0.03R, range -0.14 to +0.08): break-even, indistinguishable from zero, not profit.
* **The mirror trade** wins 59% to 64% of the time. On 15m it is +0.03R after the spread (range -0.01 to +0.07, 64% against 63% needed) because the
  model's own gross there is -0.11R; on 1m to 10m it is -0.04R to -0.05R. One slice of 40, and it contradicts the thesis, so it is a note, not a plan.
* **A different strategy: the London sweep of the Asian range** (`ltf_london_sweep.py`, rules fixed before the run): the Asian range (00:00-07:00 UTC)
  is swept in the 07:00-10:00 window, the first close back inside the range on a 1, 5 or 15 minute chart triggers a market order 3 minutes later,
  stop beyond the sweep, target the far end ("full") or the middle ("half") of the range. 6 variants, 9 markets, 36,828 trade rows: win 15% (full)
  or 30% to 31% (half) against 17% to 20% and 34% to 37% needed, average R before the spread -0.01 to +0.03, after it -0.06R to -0.09R in the best-case
  set (-0.14R to -0.19R every trade), negative in both 2020-23 and 2024-26 in all six; 5m/full is negative in 8 of 9 markets (NAS100 +0.02R).
* In this section's lower-chart studies more than 100 variants and slices were tried and none has a 95% range above zero after the spread. With
  that many tries one or two positive-looking slices are expected by luck, so a single one would be a lead for new data, never an edge.
* **Account type:** the cost table assumes about 0.8 pips on EURUSD. Entering the 1H setups at market (B0, ENTER NOW) is +0.08R with a free spread,
  +0.04R as modelled, 0.00R at twice the table and -0.04R at three times, so it only works if the broker's real spread is not much wider than the
  table. Check it in the platform's Market Watch.

Backtests showed no proven edge; this is a demo-account experiment, not advice.

### Scalping: seven classic rules, held 1 minute to 4 hours (21 Dec 2026)
Question: does any classic scalping rule earn more than the spread? `DATA1M=... python scripts/scalp_study.py all out.pkl`, then
`python scripts/scalp_study.py report out.pkl` (tables) or `... chart out.pkl docs` (the chart). Same 1-minute data (9 markets, 2020-2026) and cost
table as above. Seven signals, fixed before the run, each followed and faded: break of the 20-bar high/low (1m, 5m), 2-sigma Bollinger excursion
(1m, 5m), opening-range breakout (first 15 minutes after the 08:00 London and 09:30 New York opens, DST-aware), trend pullback to the 20 EMA (5m)
and a news-like spike bar (1m). Entry at the next minute's open (auto-execution) or 3 minutes later (a person); stop 1 five-minute ATR, target 0.5,
1 or 2 ATR, 30 minute time stop, one position per market at a time. "Best case" keeps only signals whose spread is at most 15% of the stop.

![The shorter the trade, the more often you have to be right](docs/scalp_accuracy_vs_hold.png)

What the spread demands, EURUSD at 0.8 pip round trip (win rate needed to break even):

| Stop | Spread as share of stop | Target 0.5x stop | Target 1x | Target 2x |
|--:|--:|--:|--:|--:|
| 3 pips | 27% | 84% | 63% | 42% |
| 5 pips | 16% | 77% | 58% | 39% |
| 8 pips | 10% | 73% | 55% | 37% |
| 12 pips | 7% | 71% | 53% | 36% |

Bracket trades, best case, target 1x the stop (3.4 million simulated trades over all cells; 19.5 million over every signal):

| Signal | Trades | Win (follow) | Needed | After spread | Win (fade) | Needed | After spread |
|---|--:|--:|--:|--:|--:|--:|--:|
| Break of the 20-bar high/low, 1m | 187,262 | 43% | 50% | **-0.12R** | 45% | 49% | **-0.08R** |
| Break of the 20-bar high/low, 5m | 58,081 | 44% | 50% | **-0.12R** | 45% | 50% | **-0.08R** |
| 2-sigma Bollinger excursion, 1m | 154,853 | 43% | 50% | **-0.12R** | 44% | 49% | **-0.08R** |
| 2-sigma Bollinger excursion, 5m | 44,384 | 45% | 51% | **-0.11R** | 45% | 50% | **-0.09R** |
| Opening-range breakout | 8,074 | 48% | 52% | **-0.09R** | 46% | 52% | **-0.11R** |
| Trend pullback to the 20 EMA, 5m | 65,052 | 43% | 49% | **-0.10R** | 44% | 49% | **-0.10R** |
| News-like spike bar, 1m | 36,643 | 47% | 53% | **-0.12R** | 48% | 53% | **-0.10R** |

* **No cell pays.** Of 42 bracket cells (7 signals x follow/fade x 3 targets) none has an average above zero after the spread: -0.07R to -0.15R in the
  best case, -0.24R to -0.52R over every signal (spread averages 0.36R of the stop there). Target 0.5x wins 62-66% but needs 72-73%; 1x wins 43-48% and needs
  49-53%; 2x wins 17-27% and needs 21-31%. The win rate is a dial: moving the target moves the win rate and the win rate needed together.
* **The signals move price by less than the spread.** After a signal the average move with it is between -0.08 and +0.08 ATR over 63 signal x holding-time cells
  (1 minute to 4 hours), against a spread of 0.10-0.11 ATR in the best case: none is above zero after the spread (-0.03 to -0.19 ATR followed; the best faded
  cell is -0.03 ATR). Closest: opening-range breakout held 60 minutes (+0.064 ATR against 0.098, net -0.03 ATR, range -0.09 to +0.03, +0.02 in 2020-23 and
  -0.10 in 2024-26) and the 5m pullback held 4 hours (+0.075 against 0.107).
* **The shorter the trade, the more often you must be right.** To cover the spread the direction call must be right 68% of the time over 1 minute, 59% over 5,
  54% over 30, 53% over 1 hour and 51% over 4 hours (best case). The best of the 14 signal directions manages 51-53% at every holding time (the best of 14, so
  flattering).
* **Speed is not the problem.** Entering 3 minutes late gives -0.101R against -0.102R on time, because there is no fast edge to lose. Edges that decay in
  seconds (order flow, news reaction, quote latency) cannot be seen in 1-minute bars; this study says nothing about them.
* 18 of the 42 best-case cells have a slightly positive result before the spread (up to +0.04R). The least bad (spike fade, 2x target) would need a
  spread of about 35% of the table (roughly 0.3 pip all-in on EURUSD), which retail accounts do not offer.
* Not covered: real spreads, which widen at news and the rollover (so real results are worse), slippage, sub-minute data, order flow, and a news calendar.
  The GitHub alert pipeline (30-minute schedule, often delayed by many minutes) and a person acting on a Telegram message (a minute or more) cannot scalp
  in any case; only an expert advisor with auto-execution could, and these tests give it nothing to automate.

Backtests showed no proven edge; this is a demo-account experiment, not advice.

### TJR's Boot Camp plan, coded from ten of his lessons (22 Dec 2026)

Ten lessons were pasted in (trading plan, three execution lessons, three daily-bias lessons, taking profits, stop losses, backtesting) and `scripts/tjr_rules_study.py` codes what they say. The rules are in the script's docstring and were fixed before the full run. Where a lesson is a judgement call, the nearest mechanical version is used and every variant is reported.

| The lessons say | Coded as |
|---|---|
| Daily bias is the daily market structure; 4H and 1H should agree; higher charts win | bias: none, `d1` (last daily break of structure, 17:00 ET candles), `d1`+4H, `d1`+weekly |
| Trade the first hour and a half of the New York open; one trade a day | entry 09:30-11:00 ET (sweep and break may start at 08:00 ET); first completed setup per market, chart and sweep type |
| Liquidity sweep: any high or low taken, including higher-chart ones | a bar trades beyond the newest 3-bar swing low (buys) or high (sells) of the chart one above (15m for a 5m entry), of its own chart, or beyond the overnight range |
| Break of structure | a close beyond the last swing before the sweep extreme |
| Four entries, riskiest to safest | (1) market order after the break, (2) limit at the order block, (3) limit at the fair value gap, (4) either one, in the discount half of the leg (equilibrium) |
| Stop above the sweep, plus the spread | sweep extreme +/- one round-trip spread |
| First target is the next liquidity one chart up, at least 1:1; three or four targets; partials | untouched swing highs/lows of the chart above plus the previous day's high/low; all at the first one, thirds at the first three, or a fixed 2R for comparison |

![Every version of his plan after the spread](docs/tjr_rules_variants_vs_spread.png)

**The simulator was checked before any strategy number was trusted.**
- *Coin-flip control.* Random orders at random times in the window, 2R target, through the same trade code, must average 0R. Market orders did at every stop size (+0.01R). Limit orders read about -0.06R when the stop was only one or two minutes of price noise wide, and about zero from three times the noise up (-0.03R at 3, -0.01R at 4). So a trade needs a stop of at least 3x the recent 1-minute range. That cut-off came from the control alone, never from a strategy result.
- *A bug the control exposed.* Real retrace entries still lost about -0.3R before the spread where the control read zero. About a third of the limit orders went live (09:30) after price had already fallen through the limit price, and the first version "filled" them at a price that no longer existed. Those fake fills lost -0.47R; genuine resting orders read +0.03R. They are now skipped, as is any setup whose stop level traded after the break.
- *Cross-checks.* 3,000 random trades re-computed from raw bars with a separate slow loop: all identical. Two trades (EURUSD long 9 Sep 2025, short 14 Apr 2020) rebuilt by hand from raw 5m/15m bars: swept level, break bar, gap edge, entry, stop and equilibrium all matched.
- *The first attempt (below) had the same flaw in a milder form.* It was fixed and its numbers corrected.

**Results** (9 markets, Jan 2020 - Nov 2026, 1-minute bid bars, spread charged, stop at least 3x the recent 1-minute range):
- **Headline** (named before the full run: 5m chart, 15m-liquidity sweep, daily bias, order block or gap entry in the discount, three targets): 336 trades, **-0.05R before the spread and -0.18R after** (95% range -0.34 to 0.00); -0.22R in 2020-23 and -0.12R in 2024-26. Cheapest-spread set (spread at most 15% of the stop): 218 trades, -0.10R (range -0.34 to +0.10).
- **All versions:** 573 with at least 100 trades; 18 average above zero after the spread (best +0.12R), **none has a 95% range wholly above zero**, none is positive in both halves. Cheapest-spread set: 526 versions, 39 above zero (best +0.19R), none wholly above zero, 17 positive in both halves.
- **Selection test:** the five versions with the best 2020-23 result averaged +0.09R then and -0.20R in 2024-26 (cheapest-spread set: +0.13R then -0.15R); the average version barely moved (-0.11R to -0.12R). What looked best did not persist.
- **Stress tests** (stop cut-off 2x, 4x and 6x the noise; order delay 0 and 10 minutes; longer daily swings): in none does a version have a range wholly above zero; the headline stays between -0.14R and -0.22R; the five best early picks reverse in all six.
- **By market.** Headline: EURUSD +0.17R on 29 trades and gold +0.08R on 22; the other seven are negative (-0.11R to -0.52R). Six of seven years are negative (2025 +0.07R). Buys -0.01R (173), sells -0.36R (163). The simplest rung (market order after sweep + break, 5m chart, 15m sweep, daily bias, 2R target) is the least bad: gold +0.11R on 282 trades (range 0.00 to +0.22; +0.16R in 2020-23 and +0.06R in 2024-26), NAS100 +0.06R on 484 (range -0.04 to +0.16; +0.10R then 0.00R), EURUSD +0.06R on 288, and the other six between -0.02R and -0.13R; all nine pooled -0.02R.
- **Random-entry controls** (`scripts/tjr_rules_checks.py controls`; same stop size in units of price noise, 2R target, spread charged). Entering at a random *later* minute of the same day in the same direction averages -0.02R over the nine markets, the same as the real trades (-0.02R): the timing of the sweep and break adds nothing on average. Gold beats that control by +0.05R and NAS100 by +0.03R; the other seven are a wash. Random entries in the daily-bias direction alone average -0.05R, so the real trades are +0.03R better, inside the noise. The best of nine markets looks as good as gold by luck about 9% of the time, and this rung was singled out after the results were seen, so gold is a lead to forward-test on a demo, not an edge. Gold and NAS100 are also the two markets that rose 156% and 218% in the sample.

**Does stacking his confluences help?** The entry ladder on the 5m chart with the 15m sweep, daily bias on, 2R target, after the spread:

| Rung | Trades | Net R per trade (95% range) | Spread cost per trade |
|---|---|---|---|
| 1 Sweep + break, enter at market | 2,942 | -0.02 (-0.05 to +0.02) | 0.05R |
| 2 + order block retrace | 740 | -0.16 (-0.24 to -0.07) | 0.12R |
| 3 + fair value gap retrace | 1,308 | -0.07 (-0.14 to -0.01) | 0.08R |
| 4 + either one, in the discount ("ultimate confluence") | 359 | -0.15 (-0.30 to -0.02) | 0.13R |

Before the spread every rung is about zero (+0.04R to -0.04R), so there is nothing for extra confluences to improve; the retrace entries only sit closer to the stop, so the spread takes a bigger share of each trade. Matched-version changes in net R per trade: daily bias 0.00, adding the 4H +0.02, adding the weekly -0.02, discount filter -0.05 to +0.03, retrace instead of market -0.06 to -0.10, thirds instead of one target 0.00.

**Not tested, or not testable here:** the news filter (no calendar); the S&P 500 and US30 (he trades the S&P; only NAS100 is in the data); the judgement parts (reading weekly and daily structure by eye, "no reaction, forget it", sizing by confidence); lower-chart confirmation sequences (15m break, 1m entry); moving stops after partials. A mechanical version showing no edge does not prove his discretionary version has none; it shows the written rules alone do not carry one.

Run it: `DATA1M=<1-minute bar folder> python scripts/tjr_rules_study.py all out.pkl`, then `TJR_K=3 python scripts/tjr_rules_study.py report out.pkl` and `... chart out.pkl docs`. The simulator control is `python scripts/tjr_rules_study.py placebo EURUSD,XAUUSD,NAS100 control.pkl`; the independent re-computation of 3,000 trades, the entry-ladder table and the random-entry controls are `python scripts/tjr_rules_checks.py verify|rungs|controls out.pkl`.

Backtests showed no proven edge; this is a demo-account experiment, not advice.

#### First attempt, from the lesson titles only (superseded)

Before the transcripts arrived, `scripts/tjr_style_study.py` tested a sequence rebuilt from the playlist titles (overnight-range sweep at the New York open, structure shift, fair value gap, limit entry, 2R / 3R / far-end targets, optional 4H trend and discount filters). With the marketable-order flaw fixed, its headline (overnight pool, 5m chart, gap edge, swing stop, 2R, 4H trend) is 849 trades, win 14.7% against 17.0% needed, +0.02R before the spread and **-0.05R after** (95% range -0.13 to +0.02). 87 versions with at least 100 trades: 4 above zero (best +0.08R), none wholly above zero. Chart: `docs/tjr_style_variants_vs_spread.png`.

### The same model on 4-hour and daily charts (22 Dec 2026)

The spread was the obvious suspect on the fast charts, so `scripts/htf_study.py` runs the scanner's own model (`detect_setups`, `backtest_symbol`, the COSTS table) on slower charts built from the same 1-minute data: 1h entries with 4h bias (the live setting), **4h entries with daily bias**, and **daily entries with weekly bias**. Bars roll at 17:00 New York time like MT5 and TradingView forex charts. The rules and the pass mark were written into the script before the first run (defaults as the headline; 48 variants per chart pair and market for sensitivity; a forward test is only justified if the headline's 95% range is above zero after the spread, positive in both halves and on at least six of nine markets, and it beats 95 of 100 shuffled histories).

![The model on slower charts, real prices against day-shuffled prices](docs/htf_model_vs_shuffled.png)

| Chart pair | Trades | Win rate (needed) | Per trade before the spread | After the spread (95% range) | 2020-23 / 2024-26 | Markets positive |
|---|---|---|---|---|---|---|
| 1h entries, 4h bias | 1,224 | 21.7% (26.7%) | -0.11R | **-0.20R** (-0.31 to -0.10) | -0.15R / -0.27R | 0 of 9 |
| 4h entries, daily bias | 276 | 19.9% (24.9%) | -0.17R | **-0.21R** (-0.41 to +0.03) | -0.26R / -0.15R | 4 of 9 |
| daily entries, weekly bias | 49 | 22.4% (24.9%) | -0.09R | **-0.10R** (-0.57 to +0.42) | -0.33R / +0.12R | 2 of 6 |

"Markets positive" counts markets with at least five trades.

- **The spread is not what holds it back on slower charts.** It costs 0.04R per trade at 4h and 0.015R at daily; the model is already below zero before it (-0.11R, -0.17R, -0.09R). Doubling the spread moves the 4h/daily headline from -0.21R to -0.25R.
- **Every variant loses.** After the spread, 0 of 48 variants (1h/4h), 0 of 38 (4h/daily, at least 100 trades) and 0 of 10 (daily/weekly, at least 50 trades) average above zero; the best are -0.05R, -0.01R and -0.04R. Picking the five best on 2020-23 gave -0.01R then and -0.15R in 2024-26 (4h/daily: -0.03R then -0.14R).
- **Shuffle control.** The order of whole trading days was shuffled (each day's moves stay together; drift and volatility unchanged; trends and swing structure across days destroyed) and the model re-run on 100 such histories. It averages -0.15R (1h/4h; middle 90% -0.21 to -0.07), -0.06R (4h/daily; -0.24 to +0.19) and -0.04R (daily/weekly; -0.51 to +0.40). The real results (-0.20R, -0.21R, -0.10R) are inside that range (the 1h/4h one at its lower edge): real prices give the model nothing that random-order days do not. Removing the markets' long-run drift gives -0.16R, -0.17R and -0.09R.
- **4h/daily by market:** EURUSD +0.04R (33 trades), GBPUSD +0.21R (22), gold +0.10R (32), NAS100 +0.03R (37); USDJPY, NZDUSD and USDCAD -0.58R to -0.67R (23 to 37 each). Buys -0.33R, sells -0.07R. None of this survives the variant test above.
- **The daily version barely trades:** 49 trades in seven years over nine markets (5 to 7 per market), so its 95% range is about +/-0.5R and it can neither confirm nor rule out a small edge. The looser 2-bar-swing version added for this reason does not trade more (47 trades, -0.08R); its 24 variants (13 to 71 trades each) scatter between -0.23R and +0.15R, which is noise at that size.
- **Checks:** the setups found are identical with and without the future bars (12 of 12 cut-offs, three chart pairs, two markets); the repo's own UTC-aligned bars on the live setting give 1,218 trades at -0.19R against 1,224 at -0.20R here. HistData has a few weeks that start an hour early on Sunday; those minutes were folded into the Sunday bar.
- **Not modelled:** swap (financing) on trades held for days (4h entries average 9 bars, about a day and a half; daily entries about ten trading days) and slippage.

Run it: `DATA1M=<1-minute bar folder> python scripts/htf_study.py run out.pkl`, `... shuffle out_sh.pkl 100`, `... detrend out_dt.pkl`, then `python scripts/htf_study.py report out.pkl out_sh.pkl out_dt.pkl docs`.

Backtests showed no proven edge; this is a demo-account experiment, not advice.

### A demo-test plan built from the lessons (22 Dec 2026)

[`docs/TJR_PLAN.md`](docs/TJR_PLAN.md) writes the ten lessons up as a routine in the order his Trading Plan lesson asks for: risk, time, news, instrument, confluences, then the steps. One instrument (NAS100), one trade a day inside the New York open (14:30 to 16:00 UTC), a daily-bias check, a 15m/5m sweep, a 5m break, an order-block or gap retrace limit order, a stop beyond the sweep and three targets. It marks every rule he left open and every rule I added, and it says plainly what the backtests found: the coded version lost 0.18R per trade after the spread, and only about 27 NAS100 days a year qualify (one in nine sessions, so roughly 2 to 5 trades a month), so a few weeks of demo trading can test whether the rules are clear and followable and what the spread really costs, but cannot show a profit.

- Phone cards: [before the open](docs/tjr_card_before_open.png), [in the window](docs/tjr_card_in_window.png).
- Journal: [`docs/tjr_journal_template.csv`](docs/tjr_journal_template.csv), scored with `python scripts/journal_stats.py my_journal.csv` (win rate, average R with a 95% range, plan adherence, real spread cost, and the agreed checkpoints: spread after 10 journal days, then 10, 30 and 100 trades).
- Homework pack: [`docs/tjr_target_practice_nas100.pdf`](docs/tjr_target_practice_nas100.pdf), the last ten NAS100 examples of each entry type the coded rules found, drawn with swept level, break, entry, stop and first target. Rebuild with `DATA1M=<1-minute bar folder> python scripts/tjr_target_practice.py rules_all.pkl NAS100 out.pdf`.

Backtests showed no proven edge; this is a demo-account experiment, not advice.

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
* Telegram group (optional): add the bot to the group, run the **Telegram group id** workflow from the
  Actions tab (it sends the group's id to your own chat, not to the public log), then add the secret
  `TELEGRAM_GROUP_CHAT_ID`. The group gets exactly the same messages as you, lot sizes included;
  several groups are separated by commas.
* Email: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `ALERT_EMAIL_TO`
  (Gmail: smtp.gmail.com, 587, and an App Password).

24/7 without your computer: push this folder to a GitHub repository, add the secrets under
Settings → Secrets and variables → Actions; `.github/workflows/alerts.yml` runs every 30 minutes (every hour until 22 Dec 2026).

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

### ENTER NOW (market-order view)
Every new-setup alert is still a limit order at the order block. When the price right now still pays at least `min_rr` (1:1) from the same stop
and target, the alert is headed `[A+ 90] SELL USDJPY - ENTER NOW at market  1:1.9` and starts with the market order: price, stop, target, lots for
1% risk, "skip it if price is already beyond ...", and the limit order as the alternative. When it does not, the normal limit alert gets one
extra line, e.g. `Market  not now: only 1:0.4 left from here (needs 1:1) - keep the limit`. The rules (`smc_scanner/execnow.py`): the quote must
be at most 5 minutes old (15 for gold and the index futures, see below), price between stop and target, reward at least 1R from here, stop no more than 4 ATR away.

* Gold has no real-time quote here (Yahoo's spot gold ticker has no data and the futures feed runs about 10 minutes late), and NAS100/US30 only have
  one while their cash market is open (14:30-21:00 UTC). Until 22 Dec 2026 those alerts said "price feed is N min old" instead of ENTER NOW. Since
  then a quote up to 15 minutes old is accepted for them and the alert adds `Quote   11 min old (delayed feed): enter only if your platform shows A to B`:
  check your platform's price is inside that band before you click. An FXCM feed would fix it properly.
* ENTER NOW is the B0 case above: about +0.04R a trade, not distinguishable from zero. It tells you the entry is still valid by the model's
  rules, not that the trade has an edge.
* Test messages from the workflow (`test: true`) start with `TEST - NOT A SIGNAL, DO NOT TRADE`.

### Every 30 minutes, with lower-chart ENTER NOW (22 Dec 2026)
The alert job now runs every 30 minutes (cron at :05 and :35; the price watcher starts it at :03 and :33 because GitHub's own cron arrives late).
After the 1H check it looks on the 1, 5 and 15 minute charts for an entry inside every 1H setup that is still alive
(`smc_scanner/ltf_entry.py`; `python -m smc_scanner alert --no-ltf` switches it off). The rules were written down before the first replay and are not tuned:

* **alive**: the setup formed in the last 24 hours and price has not touched its 1H stop or its target.
* **anchor**: the minute price first traded back to the order block (a *pullback*), or, if it has not, the close of the 1H signal candle (a *continuation*).
* **trigger**: the first candle after the anchor that closes beyond the highest high (long) or lowest low (short) of the previous 10 / 12 / 8 candles of the
  1m / 5m / 15m chart, within 60 / 60 / 120 minutes of the anchor. Only finished candles count.
* **stop**: beyond the lowest low since the anchor and the candles that made the break, plus 0.05 ATR; never wider than the 1H stop; never closer than ten
  spreads (a closer stop only adds cost: with no edge a trade costs spread / stop). **Target**: the 1H target.
* **ENTER NOW** is sent when the trigger is at most 40 minutes old, the price right now still pays at least 1R from that stop, and it is at least ten spreads from the stop.
  One alert per setup and one lower-chart trade per market at a time. A later scan follows it up (target, stop, or 36 hours) with a running record, which is how it gets judged forward.
* The message says the trigger, the stop, lots for 1% risk, "skip it if price is already beyond ...", whether your 1H limit order is still waiting (cancel it) or already filled (this replaces it, do not double up), and the spread as a share of the stop.

Replay on the 1-minute history (`scripts/ltf_replay.py`: the same `scan` and `market_view` as the alert job, run at the same :03 and :33 moments on candles that had finished by then,
market order 5 minutes after the alert, stop first when a 1-minute bar touches both, costs from the same spread table; Jan 2020 to Nov 2026, 9 markets, no US30):

| | trades | win | net R per trade (95% range) | same entries, 1H stop | same entries, opposite direction |
|---|---|---|---|---|---|
| **The rule as it runs** (spread floor of 10 spreads, checked at the price you trade at) | 1,011 (2.8 a week) | 28% | **-0.11R (-0.21 to -0.00)** | -0.07R | -0.04R |
| first run: the 15% spread floor checked only at the trigger candle | 2,077 | 23% | -0.34R (-0.47 to -0.21) | -0.07R | -0.32R |
| by chart (rule as it runs): 1m / 5m / 15m | 690 / 162 / 159 | 29 / 20 / 34% | -0.08 / -0.28 / -0.06R | | |
| by type: continuation / pullback | 815 / 196 | 29 / 25% | -0.12 / -0.03R | | |

What that says: **no edge.** The entries do no better than the same entries in the opposite direction (-0.04R), and the net result is about what the spread costs (0.07R a trade
at ten spreads from the stop). The first run shows why the floor matters: a stop a few pips from the price makes the spread 0.3R of every trade (-0.34R), and the opposite direction lost just as much (-0.32R).
Entering 3 minutes after the alert instead of 5 gives the same (-0.11R on 1,092 trades). Not in the replay: gold, NAS100 and US30 prices run about 10 minutes late live (the replay uses real-time bars), the
GitHub cron's own delays, real spreads (the table is a guess; widening at news and the rollover makes it worse), slippage, and the news calendar (not read; skip the minutes around red-folder news yourself).

Backtests showed no proven edge; this is a demo-account experiment, not advice.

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

## Pausing and announcements

- `SMC_PAUSED_UNTIL` in `.github/workflows/alerts.yml`: until that UTC time nothing is scanned and no signal is sent.
  Signals still waiting or running are dropped, so nothing more is said about them. Remove the line to resume early.
- Run the workflow with the `announce` input to send your own text to the chats (`---` on its own line starts a
  second message).
