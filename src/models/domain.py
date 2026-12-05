"""Core domain models for the Autonomous Portfolio Management System.

Uses exact Decimal arithmetic for monetary quantities, prices, and unit holdings
to eliminate floating-point drift in accounting and compliance verification.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_EVEN
from enum import Enum, IntEnum
from typing import Dict, List, Optional, Set, Tuple

QUANT_MONEY = Decimal("0.01")
QUANT_UNITS = Decimal("0.0001")
QUANT_WEIGHT = Decimal("0.000001")
ZERO = Decimal("0")
ONE = Decimal("1")


def d_money(val: float | int | str | Decimal) -> Decimal:
    return Decimal(str(val)).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)


def d_units(val: float | int | str | Decimal) -> Decimal:
    return Decimal(str(val)).quantize(QUANT_UNITS, rounding=ROUND_HALF_EVEN)


def d_dec(val: float | int | str | Decimal) -> Decimal:
    return Decimal(str(val))


class AssetClass(str, Enum):
    SOVEREIGN_BOND = "SOVEREIGN_BOND"
    CORPORATE_BOND = "CORPORATE_BOND"
    MONEY_MARKET = "MONEY_MARKET"
    EQUITY = "EQUITY"
    GOLD = "GOLD"


class CreditRating(IntEnum):
    """Ordinal credit rating scale (higher = safer). Used for suitability floors."""
    D = 1
    CCC = 2
    B = 3
    BB = 4
    BBB = 5
    A = 6
    AA = 7
    AAA = 8
    SOV = 9  # Sovereign / Risk-free / Unrated non-credit (Gold/Equity handled by AssetClass)


class RiskProfile(str, Enum):
    CONSERVATIVE = "CONSERVATIVE"
    MODERATE = "MODERATE"
    GROWTH = "GROWTH"
    AGGRESSIVE = "AGGRESSIVE"


class MarketRegime(str, Enum):
    NORMAL = "NORMAL"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    CREDIT_STRESS = "CREDIT_STRESS"
    CRASH = "CRASH"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class ComplianceStatus(str, Enum):
    APPROVED = "APPROVED"
    REPAIRED = "REPAIRED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class Asset:
    asset_id: str
    name: str
    asset_class: AssetClass
    sector: str
    credit_rating: CreditRating
    modified_duration: float  # Years (0.0 for Equity/Gold)
    coupon_rate: float        # Annual coupon rate (0.0 for Equity/Gold)
    base_volatility: float    # Annualized vol
    expected_return: float    # Annualized base expected return
    daily_liquidity_cap: Decimal  # Max aggregate units tradeable per day across all accounts
    spread_bps: float         # Half bid-ask spread in basis points


@dataclass
class ClientIPS:
    """Investment Policy Statement (IPS) defining non-negotiable client suitability rules."""
    account_id: str
    client_name: str
    risk_profile: RiskProfile
    risk_aversion: float               # Lambda in mean-variance objective
    min_credit_rating: CreditRating    # Minimum credit rating for fixed-income instruments
    allowed_asset_classes: Set[AssetClass]
    restricted_sectors: Set[str]
    max_equity_weight: float           # Hard ceiling on Equity exposure
    max_single_issuer_weight: float    # Hard ceiling on any single instrument
    max_sector_weight: float           # Hard ceiling on any single sector
    max_portfolio_duration: float      # Hard ceiling on weighted fixed-income duration (years)
    min_cash_weight: float             # Minimum liquidity cash buffer
    max_drawdown_limit: float          # Drawdown trigger for automatic de-risking circuit breaker
    rebalance_drift_threshold: float = 0.025


@dataclass
class AccountState:
    """Mutable state of a single client account with exact Decimal accounting."""
    ips: ClientIPS
    cash: Decimal
    holdings: Dict[str, Decimal] = field(default_factory=dict)  # asset_id -> units
    high_water_mark: Decimal = ZERO
    cumulative_inflows: Decimal = ZERO
    cumulative_outflows: Decimal = ZERO
    cumulative_tx_costs: Decimal = ZERO
    nav_history: List[float] = field(default_factory=list)
    twr_index: float = 1.0
    twr_high_water_mark: float = 1.0
    twr_history: List[float] = field(default_factory=list)
    drawdown_history: List[float] = field(default_factory=list)
    breach_count: int = 0
    trades_executed: int = 0

    def market_value(self, prices: Dict[str, Decimal]) -> Decimal:
        total = ZERO
        for aid, units in self.holdings.items():
            if units > ZERO:
                total += units * prices[aid]
        return total

    def nav(self, prices: Dict[str, Decimal]) -> Decimal:
        return (self.cash + self.market_value(prices)).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)

    def weights(self, prices: Dict[str, Decimal]) -> Dict[str, float]:
        total_nav = self.nav(prices)
        if total_nav <= ZERO:
            return {}
        w: Dict[str, float] = {}
        for aid, units in self.holdings.items():
            if units > ZERO:
                w[aid] = float((units * prices[aid]) / total_nav)
        return w

    def cash_weight(self, prices: Dict[str, Decimal]) -> float:
        total_nav = self.nav(prices)
        if total_nav <= ZERO:
            return 1.0
        return float(self.cash / total_nav)


@dataclass(frozen=True)
class ProposedOrder:
    idempotency_key: str
    day: int
    account_id: str
    asset_id: str
    side: OrderSide
    units: Decimal
    limit_price: Decimal
    reason: str


@dataclass(frozen=True)
class ExecutedTrade:
    idempotency_key: str
    day: int
    account_id: str
    asset_id: str
    side: OrderSide
    units: Decimal
    execution_price: Decimal
    notional: Decimal
    tx_cost: Decimal
    reason: str


@dataclass(frozen=True)
class ComplianceDecision:
    day: int
    account_id: str
    status: ComplianceStatus
    original_order_count: int
    approved_order_count: int
    triggered_rules: Tuple[str, ...]
    notes: str


@dataclass(frozen=True)
class MarketSnapshot:
    day: int
    prices: Dict[str, Decimal]
    returns: Dict[str, float]
    ratings: Dict[str, CreditRating]
    yield_10y: float
    shock_events: Tuple[str, ...] = ()
