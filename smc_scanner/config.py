"""Instruments and strategy parameters."""
from dataclasses import dataclass

# display name -> Yahoo Finance ticker
FOREX_MAJORS = {
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "JPY=X",
    "USDCHF": "CHF=X",
    "AUDUSD": "AUDUSD=X",
    "USDCAD": "CAD=X",
    "NZDUSD": "NZDUSD=X",
}
FOREX_CROSSES = {
    "EURJPY": "EURJPY=X",
    "GBPJPY": "GBPJPY=X",
    "EURGBP": "EURGBP=X",
    "AUDJPY": "AUDJPY=X",
    "EURAUD": "EURAUD=X",
    "GBPAUD": "GBPAUD=X",
}
# Futures track spot closely and trade ~23h/day, so sessions and kill zones line up.
GOLD = {"XAUUSD": "GC=F"}
INDICES = {"NAS100": "NQ=F", "US30": "YM=F"}

# Typical retail round-trip cost in price units (spread + commission estimate).
# Charged against every backtested trade. Edit to match your broker.
COSTS = {
    "EURUSD": 0.00008, "GBPUSD": 0.00012, "USDJPY": 0.010, "USDCHF": 0.00014,
    "AUDUSD": 0.00010, "USDCAD": 0.00015, "NZDUSD": 0.00016,
    "EURJPY": 0.018, "GBPJPY": 0.028, "EURGBP": 0.00012, "AUDJPY": 0.018,
    "EURAUD": 0.00020, "GBPAUD": 0.00028,
    "XAUUSD": 0.30, "NAS100": 1.5, "US30": 3.0,
}


def universe(include_crosses: bool = False) -> dict:
    u = dict(FOREX_MAJORS)
    if include_crosses:
        u.update(FOREX_CROSSES)
    u.update(GOLD)
    u.update(INDICES)
    return u


def price_decimals(symbol: str) -> int:
    if symbol.endswith("JPY"):
        return 3
    if symbol == "XAUUSD":
        return 2
    if symbol in INDICES:
        return 1
    return 5


@dataclass
class Params:
    # timeframes
    ltf: str = "1h"            # entry / execution timeframe
    htf: str = "4h"            # bias timeframe (resampled from the LTF data)
    # structure
    swing_len: int = 3         # fractal bars left/right for LTF swings
    htf_swing_len: int = 3     # fractal bars left/right for HTF swings
    atr_len: int = 14
    # setup filters
    require_htf: bool = True   # only trade in the direction of HTF structure
    require_sweep: bool = False  # True = only setups that follow a liquidity grab; off since 16 Dec 2026 (it scores 20)
    sweep_lookback: int = 40   # bars back to look for the swing that got swept
    min_fvg_atr: float = 0.10  # minimum fair-value-gap size, in ATRs
    disp_atr: float = 1.20     # candle body (in ATRs) that counts as displacement
    entry_mode: str = "ob_body"  # ob_body | ob_mid | fvg
    sl_buffer_atr: float = 0.10
    # lower-timeframe discipline (all off by default, so the 1H/4H model is unchanged)
    confirm_htf: str = ""        # a middle timeframe whose trend must also agree (e.g. "1h" with htf "4h")
    fvg_stop: bool = False       # stop just beyond the far edge of the entry gap: if it is hit, the gap failed
    require_killzone: bool = False
    require_discount: bool = False  # buys only in the discount half of the HTF range, sells in the premium half
    max_cost_r: float = 9.9      # skip setups whose round-trip cost is above this share of the stop distance
    min_risk_atr: float = 0.30
    max_risk_atr: float = 4.00
    # reward
    min_rr: float = 1.0        # target must be resting liquidity at least this many R away (3.0 until 16 Dec 2026)
    max_rr: float = 10.0       # ignore liquidity further than this
    tp_frontrun_atr: float = 0.05  # exit slightly before the liquidity level
    # trade management
    fill_window: int = 24      # bars the limit order stays live
    max_hold: int = 150        # bars before a filled trade is closed at market
    # sessions (UTC hours, [start, end))
    killzones: tuple = ((7, 10), (12, 15))
    # reporting
    min_score: int = 40        # C grade and up (it was 55 until 16 Dec 2026)
