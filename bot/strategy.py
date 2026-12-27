"""Northstar Calibration: pure strategy math for MPPM(gamma=10).

The race is scored on daily equity splits by
    MPPM = (365 / (1 - gamma)) * ln(mean_t ((1 + r_t) / (1 + rf_t))^(1 - gamma))
with gamma = 10, so each day contributes g_t = (1 + r_t)^-9 (rf ~ 0).
Two consequences drive every number below:

1. Variance is taxed at roughly (gamma/2) * sigma^2 per day, annualised
   x365. A 1% daily sigma costs 5 * 0.0001 * 365 = 0.18 of MPPM; a 3%
   daily sigma costs 1.64. Steady and small beats bold.
2. The left tail is taxed far harder than the right tail is paid: one
   -2% day gives g = 0.98^-9 = 1.20, which over 8 splits moves mean g
   by +0.025 and MPPM by about -1.0. One +2% day gives g = 0.84 and
   moves MPPM by only about +0.83. A single position that can lose
   more than ~2.5% of equity in one day is therefore a liability even
   when its expected value is positive.

Edge assumption (stated, not hidden): high-probability favourites on
prediction markets are systematically a little underpriced relative to
longshots (the favourite-longshot bias), and contracts resolving inside
the race window converge to $1 as the feared event fails to happen.
We only buy the favourite side, only when the book is tight, and we
size as if the true probability were just the market price plus a
small calibration margin. If that margin is really zero, the sizing
below keeps the variance tax near zero, so the score stays near par
instead of digging a hole; if the margin is real, twenty small
independent positions harvest it with a thin left tail.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

GAMMA = 10.0
# Favourite band: below 0.80 the contract is a coin-flip with real daily
# variance; above 0.985 the remaining upside (<=1.5c) cannot pay for the
# tail (a loss is 65x the gain) under gamma=10.
MIN_MID = 0.80
MAX_ASK = 0.985
MAX_SPREAD = 0.012
# Exposure caps, as fractions of equity. Per-market 2.5% bounds one bad
# resolution to about -1.0 MPPM (see module docstring); total 40% across
# >=16 markets keeps portfolio daily sigma near 0.2% in normal marks.
PER_MARKET_CAP = 0.025
TOTAL_CAP = 0.40
MAX_POSITIONS = 24
# Correlated themes (five Cuba contracts, three Iran ceasefires) can
# resolve against the book on the same day; gamma=10 prices that joint
# tail, so one theme may hold at most 6% of equity in total.
THEME_CAP = 0.06
THEMES = ("CUBA", "IRAN", "BITCOIN", "FRENCH", "FED", "UKRAINE", "CEASEFIRE")
# Assumed calibration margin of true probability over market mid, used
# only for ranking candidates, never for leverage.
CALIBRATION_MARGIN = 0.01
# Exit rules: lock in near-certain contracts (free the tail), and cut a
# position whose probability has collapsed instead of riding it to $0.
TAKE_PROFIT_BID = 0.99
CUT_LOSS_MID = 0.70


@dataclass(frozen=True)
class Candidate:
    symbol: str
    bid: float
    ask: float
    ends_at: float  # unix seconds, 0 if unknown
    volume24: float

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self) -> float:
        return self.ask - self.bid


def certainty_equivalent_daily(mu: float, sigma: float, gamma: float = GAMMA) -> float:
    """Second-order approximation of one day's MPPM contribution, annualised."""
    return 365.0 * (mu - 0.5 * gamma * sigma * sigma)


def mppm(daily_returns: list[float], gamma: float = GAMMA) -> float:
    """Exact MPPM over daily splits, rf = 0, with the -100 ruin floor."""
    if not daily_returns:
        return 0.0
    total = 0.0
    for r in daily_returns:
        if 1.0 + r <= 0.0:
            return -100.0
        total += (1.0 + r) ** (1.0 - gamma)
    score = (365.0 / (1.0 - gamma)) * math.log(total / len(daily_returns))
    return max(score, -100.0)


def eligible(c: Candidate) -> bool:
    return (
        MIN_MID <= c.mid
        and c.ask <= MAX_ASK
        and 0.0 < c.bid < c.ask < 1.0
        and c.spread <= MAX_SPREAD
    )


def rank_key(c: Candidate, race_end: float) -> tuple:
    """Best first: resolving inside the window, then edge per unit tail.

    Edge per contract at the ask is (q - ask) with q = mid + margin;
    tail per contract is ask (what a loss costs). Their ratio is the
    return on the capital actually at risk, which is what gamma=10
    prices. Volume breaks ties toward books that will fill.
    """
    resolves_in_window = 0 if (c.ends_at and c.ends_at <= race_end) else 1
    edge = max(c.mid + CALIBRATION_MARGIN - c.ask, 0.0)
    return (resolves_in_window, -(edge / c.ask), -c.volume24)


def target_fraction(c: Candidate) -> float:
    """Equity fraction to hold in one market.

    Scales down as price rises toward the cap: at ask 0.80 the full
    per-market cap is used; at ask 0.985 only 60% of it, because the
    gain/loss asymmetry (1.5c vs 98.5c) is worst exactly there.
    """
    t = (c.ask - MIN_MID) / max(MAX_ASK - MIN_MID, 1e-9)
    return PER_MARKET_CAP * (1.0 - 0.4 * min(max(t, 0.0), 1.0))


def plan_buys(
    candidates: list[Candidate],
    held: dict[str, float],
    equity: float,
    race_end: float,
) -> list[tuple[Candidate, float]]:
    """Decide new buys: (candidate, notional_usd), caps enforced.

    held maps symbol -> current market value in USD. One side per
    market: a symbol whose opposite side is held is skipped, so the
    book never pays spread to hedge itself.
    """
    if equity <= 0:
        return []
    held_total = sum(held.values())
    held_markets = {market_key(s) for s in held}
    theme_used: dict[str, float] = {}
    for sym, value in held.items():
        theme_used[theme_key(sym)] = theme_used.get(theme_key(sym), 0.0) + value
    room_total = TOTAL_CAP * equity - held_total
    plan: list[tuple[Candidate, float]] = []
    for c in sorted((c for c in candidates if eligible(c)), key=lambda c: rank_key(c, race_end)):
        if len(held) + len(plan) >= MAX_POSITIONS or room_total <= 0:
            break
        if c.symbol in held or market_key(c.symbol) in held_markets:
            continue
        theme_room = THEME_CAP * equity - theme_used.get(theme_key(c.symbol), 0.0)
        notional = min(target_fraction(c) * equity, room_total, theme_room)
        if notional < 25.0:  # dust orders waste fills and spread
            continue
        plan.append((c, notional))
        room_total -= notional
        theme_used[theme_key(c.symbol)] = theme_used.get(theme_key(c.symbol), 0.0) + notional
        held_markets.add(market_key(c.symbol))
    return plan


def theme_key(symbol: str) -> str:
    for theme in THEMES:
        if theme in symbol:
            return theme
    return market_key(symbol)


def market_key(symbol: str) -> str:
    """Strip the side/venue suffix so YES and NO of one market collide."""
    base = symbol.rsplit(".", 1)[0]
    for side in ("_YES", "_NO"):
        if base.endswith(side):
            return base[: -len(side)]
    return base


def exit_reason(mid: float, bid: float) -> str | None:
    if bid >= TAKE_PROFIT_BID:
        return "take-profit"
    if mid <= CUT_LOSS_MID:
        return "cut-loss"
    return None
