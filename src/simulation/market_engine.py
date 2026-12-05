"""Stochastic Multi-Asset Market Simulator with Adversarial Stress Regimes.

Simulates 2 years (504 trading days) of correlated multi-asset prices, Vasicek
interest-rate dynamics (affecting bonds via modified duration), and configurable
adversarial stress events (credit downgrades, flash crashes, rate spikes).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Dict, List, Optional, Tuple

import numpy as np

from src.models.domain import Asset, AssetClass, CreditRating, MarketSnapshot, d_money


class MarketSimulationEngine:
    """Generates seedable, out-of-sample market trajectories with realistic stress shocks."""

    def __init__(
        self,
        assets: List[Asset],
        days: int = 504,
        seed: int = 42,
        enable_adversarial_shocks: bool = True,
    ) -> None:
        self.assets = assets
        self.days = days
        self.seed = seed
        self.enable_adversarial_shocks = enable_adversarial_shocks

    def _build_correlation_matrix(self) -> np.ndarray:
        n = len(self.assets)
        corr = np.eye(n, dtype=np.float64)
        for i in range(n):
            for j in range(i + 1, n):
                ci, cj = self.assets[i].asset_class, self.assets[j].asset_class
                if ci == cj == AssetClass.EQUITY:
                    rho = 0.78
                elif ci == cj == AssetClass.CORPORATE_BOND:
                    rho = 0.55
                elif ci == cj == AssetClass.SOVEREIGN_BOND:
                    rho = 0.80
                elif {ci, cj} == {AssetClass.SOVEREIGN_BOND, AssetClass.CORPORATE_BOND}:
                    rho = 0.50
                elif AssetClass.EQUITY in (ci, cj) and AssetClass.CORPORATE_BOND in (ci, cj):
                    rho = 0.25
                elif AssetClass.GOLD in (ci, cj) and AssetClass.EQUITY in (ci, cj):
                    rho = -0.15
                else:
                    rho = 0.10
                corr[i, j] = corr[j, i] = rho
        # Ensure strict positive definiteness
        eigvals, eigvecs = np.linalg.eigh(corr)
        eigvals = np.maximum(eigvals, 1e-4)
        pd_corr = eigvecs @ np.diag(eigvals) @ eigvecs.T
        d_inv = np.diag(1.0 / np.sqrt(np.diag(pd_corr)))
        return d_inv @ pd_corr @ d_inv

    def generate_snapshots(self) -> List[MarketSnapshot]:
        rng = np.random.default_rng(self.seed)
        n = len(self.assets)
        dt = 1.0 / 252.0
        sqrt_dt = np.sqrt(dt)

        corr = self._build_correlation_matrix()
        chol = np.linalg.cholesky(corr)

        prices_f = np.full(n, 100.0, dtype=np.float64)
        # Differentiate initial prices realistically
        for i, a in enumerate(self.assets):
            if a.asset_class == AssetClass.CORPORATE_BOND:
                prices_f[i] = 1000.0
            elif a.asset_class == AssetClass.SOVEREIGN_BOND:
                prices_f[i] = 100.0
            elif a.asset_class == AssetClass.MONEY_MARKET:
                prices_f[i] = 1000.0
            elif a.asset_class == AssetClass.EQUITY:
                prices_f[i] = 250.0
            else:
                prices_f[i] = 600.0

        ratings: Dict[str, CreditRating] = {a.asset_id: a.credit_rating for a in self.assets}
        yield_10y = 0.072  # 7.2% initial 10Y benchmark yield

        # Schedule adversarial shocks dynamically based on horizon length
        downgrade_day = max(30, int(self.days * 0.28))
        crash_start = max(60, int(self.days * 0.55))
        rate_hike_start = max(90, int(self.days * 0.78))

        snapshots: List[MarketSnapshot] = []
        # Day 0 initial snapshot
        snapshots.append(
            MarketSnapshot(
                day=0,
                prices={a.asset_id: d_money(prices_f[i]) for i, a in enumerate(self.assets)},
                returns={a.asset_id: 0.0 for a in self.assets},
                ratings=dict(ratings),
                yield_10y=yield_10y,
                shock_events=(),
            )
        )

        for day in range(1, self.days):
            shocks: List[str] = []
            z = chol @ rng.standard_normal(n)

            # Vasicek interest rate step: dy = kappa*(theta - y)*dt + sigma_y*dW
            dy = 0.35 * (0.072 - yield_10y) * dt + 0.0085 * sqrt_dt * rng.standard_normal()

            vol_mult = 1.0
            eq_shock = 0.0
            credit_spread_shock = 0.0

            if self.enable_adversarial_shocks:
                # Shock 1: Sudden corporate credit downgrade (AA -> BB)
                if day == downgrade_day and "CORP_NBFC_AA" in ratings:
                    ratings["CORP_NBFC_AA"] = CreditRating.BB
                    shocks.append("CREDIT_DOWNGRADE:CORP_NBFC_AA->BB")
                    credit_spread_shock = -0.055  # Immediate price repricing on downgrade

                # Shock 2: 5-day Equity Flash Crash + Volatility Spike
                if crash_start <= day < crash_start + 5:
                    vol_mult = 2.8
                    eq_shock = -0.032
                    if day == crash_start:
                        shocks.append("EQUITY_FLASH_CRASH_START")

                # Shock 3: 5-day Sovereign Rate Spike (+125 bps total)
                if rate_hike_start <= day < rate_hike_start + 5:
                    dy += 0.0025  # +25 bps/day
                    if day == rate_hike_start:
                        shocks.append("RATE_HIKE_SHOCK_START")

            yield_10y = float(np.clip(yield_10y + dy, 0.025, 0.14))
            day_returns: Dict[str, float] = {}

            for i, asset in enumerate(self.assets):
                mu_d = asset.expected_return * dt
                sig_d = asset.base_volatility * vol_mult * sqrt_dt
                r = mu_d + sig_d * z[i]

                if asset.modified_duration > 0:
                    # Bond price sensitivity to benchmark rate change
                    r += -asset.modified_duration * dy * 0.85

                if asset.asset_class == AssetClass.EQUITY:
                    r += eq_shock

                if asset.asset_id == "CORP_NBFC_AA" and credit_spread_shock != 0.0:
                    r += credit_spread_shock

                # Clamp extreme single-day moves for numerical realism
                r = float(np.clip(r, -0.25, 0.25))
                prices_f[i] = max(1.0, prices_f[i] * (1.0 + r))
                day_returns[asset.asset_id] = r

            snapshots.append(
                MarketSnapshot(
                    day=day,
                    prices={a.asset_id: d_money(prices_f[i]) for i, a in enumerate(self.assets)},
                    returns=day_returns,
                    ratings=dict(ratings),
                    yield_10y=yield_10y,
                    shock_events=tuple(shocks),
                )
            )

        return snapshots

    def generate_client_cashflows(
        self,
        account_ids: List[str],
        days: int,
    ) -> Dict[Tuple[int, str], float]:
        """Generates exogenous client cashflow events as fraction of current NAV (+inflow / -withdrawal)."""
        rng = np.random.default_rng(self.seed + 999)
        events: Dict[Tuple[int, str], float] = {}
        withdrawal_shock_day = max(45, int(days * 0.62))

        for idx, acc_id in enumerate(account_ids):
            # Quarterly SIP inflows
            for d in range(63, days, 63):
                if (idx + d) % 3 == 0:
                    events[(d, acc_id)] = 0.05  # +5% inflow
            # Exogenous withdrawal shock across 10 accounts simultaneously
            if self.enable_adversarial_shocks and idx % 5 == 0:
                events[(withdrawal_shock_day, acc_id)] = -0.12  # -12% sudden redemption
            # Random minor liquidity withdrawals
            w_day = int(rng.integers(20, max(21, days - 5)))
            if (w_day, acc_id) not in events:
                events[(w_day, acc_id)] = -0.04

        return events
