# TJR Boot Camp plan, filled in for a demo test (version 1, 22 Dec 2026)

Built from the ten Boot Camp lessons you pasted (trading plan, putting the pieces together x3, daily bias x3, taking profits, stop losses, how to backtest), in the order his Trading Plan lesson tells you to write it: **risk, time, news, instrument, confluences, then step by step**. Where he left a number open ("you determine this yourself"), I picked one and say so. Where I added something he did not say, it is marked **(mine)**.

> **Read this first.**
> 1. The written rules are his. My coded version of them lost money over seven years and nine markets (-0.18R per trade after the spread, 95% range -0.34 to 0.00, 336 trades; none of 573 versions beat the spread with confidence). The rules alone carry no proven edge. His real trading also contains judgement the code cannot copy, and this test is how we find out whether *your* reading of them adds something.
> 2. By the coded rules a setup that meets every condition shows up on NAS100 about once in nine sessions, so a month of this routine is **about 2 to 5 trades** (a looser reading of the rules will find more, which is itself worth learning). That cannot show whether the plan makes money (see section 7). What it *can* show: whether the rules are clear enough that I would draw the same setup from your screenshots, what spread and slippage really cost on your IC Markets demo, and whether you can follow the plan without bending it.
> 3. Demo account only. Backtests showed no proven edge; this is a demo-account experiment, not advice.

**Phone cards:** [before the open](tjr_card_before_open.png) and [in the window](tjr_card_in_window.png). **Journal:** [template](tjr_journal_template.csv), scored with `python scripts/journal_stats.py my_journal.csv`. **Homework pack:** [40 NAS100 examples](tjr_target_practice_nas100.pdf).

First session it can be used on: **today, Tuesday 22 December, New York open = 14:30 UTC** (after the 07:00 UTC rest). The routine is identical every weekday. Calendar for the next days: Wed 23 Dec normal (thin holiday volume); **Thu 24 Dec US markets close early (13:00 ET): no trade**; **Fri 25 Dec US holiday: no trade**; 28-31 Dec thin; Fri 1 Jan holiday.

---

## 1. The plan on one page

| His question | The answer for this test | Source |
|---|---|---|
| **What do I risk?** | **1R = a fixed cash amount you write down before the session** (suggestion: 0.25% to 0.5% of the demo balance). One trade a day, so the day's risk is 1R. Lot size is calculated from the stop (section 4). Christmas week and news-heavy days: **0.5R** (he halves his size on high-news and pre-holiday days). | Trading plan; stop-loss lesson |
| **How many trades?** | **One.** Win or lose, done for the day. A second trade only if the two together risk 1R in total (he does this; he says beginners should not). | Trading plan |
| **When?** | New York open: **09:30 to 11:00 ET = 14:30 to 16:00 UTC** (UK time in winter; the times move when the US changes its clocks on 14 Mar 2027). In IC Markets MT5 this should read **16:30 to 18:00** server time (the server follows New York; check against a candle you know). Prepare from 13:00 UTC. **You must be in a trade by 16:00 UTC or you are done for the day**; an unfilled limit order is cancelled at 16:00. A trade already open may run on. | Trading plan |
| **News?** | Skip the whole day on **CPI, NFP, FOMC (decision, minutes or press conference), PPI**, on any day the Fed chair speaks, and on US holidays and early-close days. Other red-folder USD news inside the window: **no new order from 5 minutes before to 15 minutes after** (your own rule from earlier; he says beginners should avoid news altogether). **Spike rule: if a news candle's 5-minute range is 3 times the average 5-minute range of the previous hour or more, you are done for the day (mine; he says pick your own number).** | Trading plan; the Powell day in the confluence lesson |
| **What do I trade?** | **One instrument: NAS100.** He trades the S&P 500; NAS100 is the closest market this project has seven years of data for, and its spread is a small share of its stop. (IC Markets Nasdaq symbol is usually USTEC; the S&P is US500. Pick one and do not change it during the test.) Everything else: look, do not trade. | Trading plan ("delete your watch list") |
| **What are my confluences?** | **Daily bias + a liquidity sweep + a break of structure + an order-block or fair-value-gap retrace entry.** If the entry also sits in the discount half of the leg (equilibrium), tag it **A+**; otherwise **A**. Both are traded; the tag is for the journal. | Putting the pieces together 1 to 3; daily bias |
| **Entry** | Limit order at the order block's body top or the fair value gap's near edge, whichever price reaches first (section 3). | Putting the pieces together |
| **Stop** | Beyond the sweep extreme by the spread. Never inside the sweep. Never on the exact price. | Stop-loss lesson |
| **Targets** | Three: first = next liquidity on the chart one above your entry chart (15m), at least 1R away; then the next two untouched levels. A third off at each. | Taking-profits lesson |
| **I do not trade if...** | The plan is not met, I already traded today, 1R is already lost today, it is a holiday/early close/news day, there is no sweep *and* break, price is not in line with the daily bias, it is after 16:00 UTC, or I feel FOMO. **Any trade that is not this plan, including the scanner's Telegram alerts (a different strategy; keep them off this journal, or run them on a separate demo account).** | Trading plan |

---

## 2. Before the session: 13:00 to 14:25 UTC (about 20 minutes)

Do this on your chart, by eye. This is his "daily bias" and "mark out your building blocks" routine. Screenshot the result and send it to me before 14:25 (I will check it against these rules).

1. **Calendar (2 min).** ForexFactory, USD, red folder, 13:30 to 16:00 UTC. Note release times. Any skip-the-day event, holiday or early close? Then stop here and journal "no trade: reason".
2. **Weekly (1 min).** Line chart of closes: up or down? Context only. It tells you how far a daily move may run.
3. **Daily bias (3 min).** Daily chart (on IC Markets' server time the D1 candle rolls at 17:00 New York, which is what the backtest used). Mark the last swing high and swing low (a candle whose high is above the two candles either side; likewise for lows). **Bias = the direction of the most recent daily candle that *closed* beyond a swing point.** Closed above the last swing high: bullish, **buys only**. Closed below the last swing low: bearish, **sells only**. It changes only when the other side breaks. No clear bias (just flipped, sideways, two conflicting breaks): **no trade today**. Higher charts win: a 1-minute or 15-minute break against the daily bias is only a retrace.
4. **4-hour check (1 min).** Does the 4H trend agree? If not, you may still trade the daily direction but **take everything off at the first target** ("be tentative with the take profits").
5. **Mark the liquidity (5 min).** Draw a line at each of these (on a bullish day you want the *lows* swept, then buy; on a bearish day the highs):
   - the latest **15-minute swing low/high** from the last 24 hours (a candle with a lower low than the three candles either side),
   - the latest **5-minute swing low/high** (same rule) from the last 24 hours,
   - the **overnight range** low and high (17:00 to 08:00 New York = 22:00 to 13:00 UTC),
   - the **previous day's** low and high (counted only as targets in the backtest; using them as sweep levels is my addition).
   Also mark the **untouched swing highs** (bullish day) or lows (bearish day) on the 15m chart from the last 48 hours, above/below price, plus yesterday's high/low: those are your **target candidates**.
6. **Set price alerts** at the sweep levels so you are not staring at the screen.
7. **Write the plan header in your journal:** date, 1R in cash, bias (W/D/4H), news result, today's liquidity levels, today's spread (Market Watch).

---

## 3. In the window: 14:30 to 16:00 UTC (the five steps)

All on the **5-minute chart** (execution), with the **15-minute chart** for liquidity and targets. Written for a bullish day; sells are the mirror image. Do not skip a step.

| Step | What must have happened | Exact definition used in the backtest | If not |
|---|---|---|---|
| **1 Sweep** | Price took out a marked low (section 2, step 5). Sweeps from 08:00 ET (13:00 UTC in winter) on count, so the sweep can happen before the open. | A 5m candle trades below the level (a wick is enough). The lowest point reached afterwards is the **sweep extreme**; it keeps updating until the break. | No sweep: no trade. |
| **2 Break** | A candle **closes** back above the last 5m swing high that formed before the sweep extreme (three candles each side, not older than 3 hours before the sweep). | Close, not wick. This is the confirmation that orders were filled. | No close above: wait. If price makes a new lower low, the extreme moves down. |
| **3 Mark** | Draw the leg from the sweep extreme up to the highest point reached by the break. Mark its **midpoint (equilibrium)**; below it is discount. Mark the **order block**: the last red (down-closing) candle among the four candles ending at the sweep extreme; its **body** (open to close) is the zone. Mark the **newest fair value gap** inside the up-move (candle 3's low above candle 1's high, and at least a tenth of the average 5-minute candle range). | Entry candidates: **OB body top** (the open of that red candle) and **FVG top edge** (low of candle 3). Whichever is nearer to price is the entry. | No OB and no gap: no trade. |
| **4 Entry** | Place a **limit buy** at the entry level. Stop and targets set at the same time (section 4). | Live from a few minutes after the break candle closes until 16:00 UTC. | **If price already traded through the entry level before you placed the order: skip. Do not chase.** If price trades below the stop level before the order fills: the setup is dead, delete the order. |
| **5 Manage** | Filled. | Stop at the sweep extreme minus spread. Targets as below. | See section 4. |

Quality tags (journal only): **A+** = entry in the discount half of the leg; **sweep type** = 15m swing / 5m swing / overnight / previous day (the last is my addition); **reaction** = did price visibly react at the order block or gap? He says: **if price comes into your area and gives no reaction, forget it, it was never there.**

---

## 4. Stop, size and targets

**Stop.** Sweep extreme minus the current spread (sells: plus). That is exactly what the backtest used; he puts it just beyond the sweep and adds the spread (about half a point on the S&P) because the ask and bid would otherwise tag you. Why there: if price goes back below the sweep, the sweep was not valid and the idea is dead. It is an invalidation, not a pip count.

**Checks before you click** (the first came out of the backtest, not from him):
- **Stop at least about 65 points on NAS100 right now.** Rule: at least 3 times the typical 1-minute candle range at the open (last 12 months: median 22 points, so 3 times = about 65), and at least 2 times the spread. Tighter stops than that are mostly noise, and my simulator cannot judge them: in the random-entry control (same simulator, coin-flip orders), a stop of one typical 1-minute range was hit in the very minute of the fill on 1 trade in 6 (1 in 4 on NAS100), at two ranges on 2% to 7%, and at three or more on under 3%; limit orders also showed a small bias against them (-0.06R) below three ranges. If your stop would be tighter, skip (do not move the stop).
- **Stop not wider than about 300 points on NAS100** (4 times the 1-hour ATR just before the open, which has a median of 75 points over the last 12 months). Wider than that: use his exception (stop beyond a closer order block or gap inside the move, a weaker invalidation) or skip. Typical qualifying stops in the last 12 months: median 72 points, middle half 60 to 94.
- **Target 1 at least 1R away.** If the nearest untouched level is closer, use the next one.

**Size.** `lots = 1R in cash / ((stop distance / tick size) x tick value)`. In MT5: Market Watch, right-click the symbol, Specification: read **Tick size** and **Tick value** (for one lot, in your account currency). Round the lot size **down** to the lot step. Write the cash risk in the journal.

**Targets** (his taking-profits lesson; the three-way split is the one I tested):
- **T1** = the nearest untouched 15m swing high (sells: low) from the last 48 hours, or yesterday's high (sells: low), above entry and at least 1R away.
- **T2** = the next untouched level at least half an R beyond T1. **T3** = the next after that. (He uses three or four; building blocks such as an old order block edge or a gap edge also count. Maximum 10R.)
- Take **a third off at each**. If fewer than three levels exist, split what there is.
- If the 4H disagrees with the daily: take everything off at T1.
- **After T1 is hit, move the stop to your entry (mine; he mentions closing a trade for break-even, the backtest did not move stops: log it if you do anything else).**
- Anything still open at **21:00 UTC (16:00 ET)** is closed. He does not hold over the weekend.

Typical numbers from the backtest of this exact style of trade (5-minute chart, order-block or gap retrace entry, daily bias, three targets), so nothing surprises you. Across the nine markets: **half of the trades were stopped out before the first target, the first target came first on about 2 in 10, and about 3 in 10 had neither happen by 16:00 ET and were closed there**. On NAS100 alone: 58% stopped first, 31% first target first, 12% neither. About 38% of trades finish positive (36% on NAS100): the positive ones average +1.3R (+1.6R on NAS100) and the negative ones -1.0R, all after the spread. Expect losing runs: at a 55% loss rate, 100 trades contain a run of 5 losses in a row about 9 times in 10, and a run of 8 about 3 times in 10.

---

## 5. After the session

1. **Journal** (columns in `docs/tjr_journal_template.csv`): date, 1R cash, bias, news, spread, sweep type, tag A/A+, planned R to T1, lots, entry/stop/T1-T3, time of entry, result in R after costs (include the real spread and any slippage), exit reason, **followed the plan: yes/no, and which rule if no**, one line on how you felt.
2. **Screenshots:** before the order (with the marks), at the fill, at the exit. Send them to me.
3. **No-trade days count too.** For every day with no trade, one line: why (news, no bias, no sweep, no break, no retrace, outside the window). Also write down any setup you saw but did not take ("target practice").
4. I will check each trade against the rules and tell you whether *I* would have drawn the same setup.

---

## 6. His backtesting advice, applied (the "target practice" homework)

He says bar replay is the wrong tool (one chart only, no real daily bias, no emotions), and recommends: scroll back over a full chart, **find 10 examples of each building** (sweep + break, then + order block, then + gap, then + equilibrium), and note what happened. Then demo-trade live. Concretely:

- **Before today's session:** on your NAS100 chart pick the last ten trading days, and for each find what the plan would have done (or "no trade"). Use the definitions in section 3.
- **Each weekend:** go back over the previous week, one or two plan-valid trades per day, mark every building block, work out what happened. That is the work that makes it fast on the day.
- [`tjr_target_practice_nas100.pdf`](tjr_target_practice_nas100.pdf) shows the coded rules' 40 most recent NAS100 examples, ten per entry type (the last ten, wins and losses alike), with the swept low, break, entry, stop, first target and equilibrium drawn and the outcome. Find the same candles on your MT5 chart (server time = New York time + 7 hours) and compare them with how you would have marked them. Rebuild it any time with `python scripts/tjr_target_practice.py`.

---

## 7. The test protocol (agreed before we start, so the results cannot be argued with later)

**What a number of trades can tell you.** Average result per trade has a spread of roughly +/-1.96 x 1.7R / square root of n just by luck:

| Trades | Your measured average can be off by (95%) |
|---|---|
| 10 | +/-1.05R |
| 30 | +/-0.61R |
| 100 | +/-0.33R |
| 300 | +/-0.19R |
| 1,000 | +/-0.11R |

By my coded rules NAS100 produced a plan-style trade (daily bias, order block or gap retrace, any of the three sweep types) on **about 11% of days: roughly one every nine sessions, 27 in the last 12 months**. So 100 trades is nearly **four years** on one instrument. A demo cannot settle profitability. It settles *process*.

**Checkpoints.**
- **Every trade:** did the setup meet every written rule? (I review the screenshots.) Two plan breaks in a week: no trading for the rest of that week, review.
- **After 10 journal days (no trades needed):** the spread you wrote down at the open, average it. As a share of the typical 72-point NAS100 stop it must be under 0.10R, which is **about 7 points**; if it is above, the plan as written cannot work on this account at this stop size. Also count how many days had a plan-valid setup against the backtest's one in nine.
- **After 10 trades:** compare against the backtest numbers above (typical stop, real spread-plus-slippage cost in R, how often T1 is hit, how often a setup appears).
- **After 30 trades:** if the average is below -0.3R, stop and rethink. Do not conclude anything positive.
- **Going to a live account** needs, at the very least, 100 demo trades, an average whose 95% range is above zero after costs, and 90% or more of trades marked "followed the plan". Nothing in the first month changes that.
- **Do not change a rule mid-test.** Write each idea in the journal ("change next version") and test it afterwards, the way he tells you to journal each confluence set for a fixed period before judging it.

**The faster way to learn something real** (I can build it if you want): a blind quiz. I show you 60 to 100 past New York opens on NAS100 as multi-timeframe charts cut at the decision time (so you see daily, 4H, 1H, 15m and 5m exactly as you would live), you reply with trade/skip, entry, stop and targets, and I score you against what price actually did, after costs. That tests your *reading* of the plan, which my code cannot, with enough decisions to mean something, in an evening instead of years.

---

## 8. What the backtests say, so your expectations are right

All on 1-minute bid data, January 2020 to November 2026, nine markets, with a spread charged (my guess for NAS100: 1.5 points round trip, about 0.02R per trade at these stop sizes; your real spread is still to be measured). Details and charts are in the README.

- **The mechanical version of this plan:** headline (5-minute chart, 15-minute-liquidity sweep, daily bias, order-block-or-gap entry in the discount, three targets) **-0.18R per trade after the spread** (95% range -0.34 to 0.00). Of 573 versions with at least 100 trades, none had a range wholly above zero; the five that looked best in 2020-23 averaged +0.09R then and -0.20R in 2024-26.
- **Which part of the ladder helps:** sweep + break at market -0.02R; + order block retrace -0.16R; + gap retrace -0.07R; + equilibrium -0.15R. Before the spread every rung is about zero, and the retrace entries only sit closer to the stop, so the spread takes a bigger bite. Daily bias added 0.00R.
- **Where he is strongest in my numbers:** gold (+0.11R, 282 trades, range 0.00 to +0.22) and NAS100 (+0.06R, 484 trades) on the simplest rung. Those two markets also rose 156% and 218% in the sample, and the pick was made after seeing the results: a lead to check, not an edge.
- **The same SMC scanner model on 4-hour and daily charts** (done today): -0.21R (4h entries, daily bias, 276 trades) and -0.10R (daily entries, weekly bias, 49 trades); no variant above zero; real prices no better than shuffled ones. Slower charts do not rescue it.
- **Not testable in code:** news filter, the S&P 500 itself, reading structure by eye, "no reaction, forget it", sizing by confidence, partial-profit management, his lower-chart confirmation (a 1-minute or 5-minute break before entering). That is the part your demo trades test.

---

## 9. Where each rule comes from

| Rule | Lesson |
|---|---|
| Pre-set risk, one trade a day, fixed window, news policy, one instrument, write the confluences down, robotic | Trading plan |
| Five building blocks and what each tells you; the four entry combinations; equilibrium = "ultimate confluence" | Putting the pieces together 1 |
| Sweep + break; add the order block (execute when price comes back into it, wicks count); find ten examples | Putting the pieces together 2 |
| Gap entry, gap + equilibrium line up = high confluence; gaps and equilibrium are "last-chance entries"; scale down for confirmation | Putting the pieces together 3 |
| Top-down: weekly, daily structure sets bias, 4H, 1H; trade the extension not the retrace; higher chart holds higher power; no reaction, forget it; most of the S&P's daily move is the New York session | Daily bias 1, 2 (live), 3 |
| First target = the next liquidity one chart above the execution chart, at least 1:1; three or four targets; building blocks are price magnets; partials; typical 1:1 to 1:4 | Taking profits |
| Stop beyond the sweep plus spread; it is the invalidation; exception when too wide; size by risk tolerance, halve it around news and holidays | Stop losses |
| Scroll a full chart, find ten examples of each, demo or tiny live, not bar replay | How to backtest |

Rules I added: noise-based minimum stop; the 300-point cap; spike threshold; move stop to break-even after T1; 21:00 UTC flat; the checkpoints in section 7.
