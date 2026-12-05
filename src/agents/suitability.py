"""Agent 2: Client Suitability & Risk Profiler Agent.

Translates each client's static Investment Policy Statement (IPS) plus live market
conditions and drawdown state into a dynamic daily SuitabilityEnvelope.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Set

from src.agents.market_regime import MarketRegimeSignal
from src.models.domain import (
    AccountState,
    Asset,
    AssetClass,
    CreditRating,
    MarketRegime,
    MarketSnapshot,
)


@dataclass(frozen=True)
class SuitabilityEnvelope:
    account_id: str
    day: int
    eligible_asset_ids: Set[str]
    mandatory_liquidations: Set[str]
    effective_max_equity: float
    effective_min_cash: float
    effective_risk_aversion: float
    effective_max_duration: float
    circuit_breaker_active: bool
    current_drawdown: float


class SuitabilityAgent:
    """Evaluates client suitability, credit floors, and drawdown circuit-breakers."""

    def __init__(self, assets: List[Asset]) -> None:
        self.asset_map: Dict[str, Asset] = {a.asset_id: a for a in assets}

    @staticmethod
    def is_asset_suitable(
        asset: Asset,
        live_rating: CreditRating,
        account: AccountState,
    ) -> bool:
        ips = account.ips
        if asset.asset_class not in ips.allowed_asset_classes:
            return False
        if asset.sector in ips.restricted_sectors:
            return False
        # Fixed income instruments must satisfy the client's live credit rating floor
        if asset.asset_class in (AssetClass.CORPORATE_BOND, AssetClass.SOVEREIGN_BOND, AssetClass.MONEY_MARKET):
            if live_rating < ips.min_credit_rating:
                return False
        return True

    def evaluate(
        self,
        account: AccountState,
        snapshot: MarketSnapshot,
        regime_signal: MarketRegimeSignal,
    ) -> SuitabilityEnvelope:
        ips = account.ips
        nav = account.nav(snapshot.prices)
        if nav > account.high_water_mark:
            account.high_water_mark = nav

        if account.high_water_mark > 0:
            current_dd = float((account.high_water_mark - nav) / account.high_water_mark)
        else:
            current_dd = 0.0
        current_dd = max(0.0, current_dd)

        eligible: Set[str] = set()
        for aid, asset in self.asset_map.items():
            if self.is_asset_suitable(asset, snapshot.ratings[aid], account):
                eligible.add(aid)

        # Any currently held position that is no longer suitable MUST be liquidated immediately
        mandatory_liquidations: Set[str] = set()
        for aid, units in account.holdings.items():
            if units > 0 and aid not in eligible:
                mandatory_liquidations.add(aid)

        # Drawdown circuit-breaker & macro stress de-risking
        effective_max_equity = ips.max_equity_weight
        effective_min_cash = ips.min_cash_weight
        effective_risk_aversion = ips.risk_aversion
        effective_max_duration = ips.max_portfolio_duration
        circuit_breaker_active = False

        if current_dd >= 0.70 * ips.max_drawdown_limit:
            circuit_breaker_active = True
            effective_max_equity = ips.max_equity_weight * 0.50
            effective_min_cash = min(0.25, ips.min_cash_weight + 0.05)
            effective_risk_aversion = ips.risk_aversion * 2.0
            effective_max_duration = ips.max_portfolio_duration * 0.80
        elif regime_signal.regime == MarketRegime.CRASH:
            effective_max_equity = ips.max_equity_weight * 0.70
            effective_min_cash = min(0.20, ips.min_cash_weight + 0.03)
            effective_risk_aversion = ips.risk_aversion * 1.5
        elif regime_signal.regime == MarketRegime.CREDIT_STRESS:
            effective_min_cash = min(0.20, ips.min_cash_weight + 0.02)
            effective_risk_aversion = ips.risk_aversion * 1.25

        return SuitabilityEnvelope(
            account_id=ips.account_id,
            day=snapshot.day,
            eligible_asset_ids=eligible,
            mandatory_liquidations=mandatory_liquidations,
            effective_max_equity=effective_max_equity,
            effective_min_cash=effective_min_cash,
            effective_risk_aversion=effective_risk_aversion,
            effective_max_duration=effective_max_duration,
            circuit_breaker_active=circuit_breaker_active,
            current_drawdown=current_dd,
        )
