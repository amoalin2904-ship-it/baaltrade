import io
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import journal_stats as J  # noqa: E402

CSV = """date,instrument,no_trade_reason,tag,entry_type,sweep_type,spread_points,stop_points,slippage_points,result_R_after_costs,followed_plan
2026-12-22,NAS100,,A,FVG,15m,2,80,0,-1.0,Y
2026-12-23,NAS100,news,,,,2,,,,
2026-12-28,NAS100,,A+,OB,overnight,2,100,1,2.0,Y
2026-12-29,NAS100,,A,OB,5m,2,60,0,-1.1,N
"""


def test_summary_counts_and_averages():
    s = J.summary(pd.read_csv(io.StringIO(CSV)))
    assert s["days"] == 4 and s["trade_days"] == 3 and s["n"] == 3
    assert s["no_trade_reasons"] == {"news": 1}
    assert abs(s["avg"] - (-1.0 + 2.0 - 1.1) / 3) < 1e-9
    assert abs(s["adherence"] - 100 * 2 / 3) < 1e-9
    assert s["groups"]["tag"]["A"][0] == 2
    # cost: (2+0)/80, (2+1)/100, (2+0)/60 averaged
    assert abs(s["cost_r"] - (2 / 80 + 3 / 100 + 2 / 60) / 3) < 1e-9


def test_checkpoint_before_first_checkpoint_and_empty_journal():
    s = J.summary(pd.read_csv(io.StringIO(CSV)))
    assert "first trade checkpoint is at 10" in J.checkpoints(s)[0]
    empty = J.summary(pd.read_csv(io.StringIO(CSV.split("\n")[0] + "\n")))
    assert empty["trade_days"] == 0


def test_spread_check_uses_all_days_and_flags_a_wide_spread():
    rows = ["date,spread_points,result_R_after_costs"] + [f"2026-12-{d:02d},{sp},"
                                                      for d, sp in zip(range(1, 13), [2, 2, 3, 2, 12, 11, 12, 10, 12, 11, 12, 12])]
    df = pd.read_csv(io.StringIO("\n".join(rows)))
    k, mean, r = J.spread_check(df)
    assert k == 12 and abs(mean - sum([2, 2, 3, 2, 12, 11, 12, 10, 12, 11, 12, 12]) / 12) < 1e-9
    msgs = J.checkpoints(J.summary(df), (k, mean, r))
    assert any("ABOVE the 0.10R limit" in m for m in msgs)
    narrow = df.assign(spread_points=2.0)
    assert any("within the 0.10R limit" in m for m in J.checkpoints(J.summary(narrow), J.spread_check(narrow)))
