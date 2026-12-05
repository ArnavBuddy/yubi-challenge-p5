"""Agent 3: Quantitative Portfolio Optimizer Agent.

Solves constrained mean-variance optimization with turnover regularization via SLSQP
using exact analytical objective and linear constraint Jacobians, with a deterministic
constraint-projected fallback if numerical convergence fails.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Dict, List, Tuple

import numpy as np
import warnings
from scipy.optimize import minimize

from src.agents.market_regime import MarketRegimeSignal
from src.agents.suitability import SuitabilityEnvelope
from src.models.domain import (
    AccountState,
    Asset,
    AssetClass,
    MarketSnapshot,
    OrderSide,
    ProposedOrder,
    QUANT_UNITS,
    ZERO,
)


class PortfolioOptimizerAgent:
    """Computes IPS-constrained target allocations and generates drift-filtered trade proposals."""

    def __init__(self, assets: List[Asset], turnover_penalty: float = 0.015) -> None:
        self.assets = assets
        self.asset_ids = [a.asset_id for a in assets]
        self.asset_map = {a.asset_id: a for a in assets}
        self.turnover_penalty = turnover_penalty

        # Precompute linear constraint vectors and analytical Jacobians once
        n = len(assets)
        self._ones = np.ones(n, dtype=np.float64)
        self._neg_ones = -self._ones
        self._eq_mask = np.array(
            [1.0 if a.asset_class == AssetClass.EQUITY else 0.0 for a in assets], dtype=np.float64
        )
        self._neg_eq_mask = -self._eq_mask
        self._has_equity = bool(np.any(self._eq_mask > 0))

        self._dur_vec = np.array([a.modified_duration for a in assets], dtype=np.float64)
        self._neg_dur_vec = -self._dur_vec
        self._has_duration = bool(np.any(self._dur_vec > 0))

        self._sectors = sorted({a.sector for a in assets})
        self._sector_masks: List[Tuple[str, np.ndarray, np.ndarray]] = []
        for sec in self._sectors:
            mask = np.array([1.0 if a.sector == sec else 0.0 for a in assets], dtype=np.float64)
            if np.sum(mask) > 1:
                self._sector_masks.append((sec, mask, -mask))

    def _feasible_fallback(
        self,
        eligible_idx: List[int],
        envelope: SuitabilityEnvelope,
        ips_max_issuer: float,
        ips_max_sector: float,
        cov: np.ndarray,
    ) -> np.ndarray:
        """Deterministic inverse-volatility allocator projected strictly inside all IPS bounds."""
        n = len(self.assets)
        w = np.zeros(n, dtype=np.float64)
        if not eligible_idx:
            return w

        max_invested = max(0.0, 1.0 - envelope.effective_min_cash - 0.01)
        vols = np.sqrt(np.maximum(np.diag(cov), 1e-6))
        inv_vol = np.array([1.0 / vols[i] for i in eligible_idx], dtype=np.float64)
        raw = inv_vol / np.sum(inv_vol) * max_invested

        for i, val in zip(eligible_idx, raw):
            w[i] = min(val, ips_max_issuer * 0.95)

        eq_idx = [i for i in eligible_idx if self.assets[i].asset_class == AssetClass.EQUITY]
        eq_sum = float(np.sum(w[eq_idx])) if eq_idx else 0.0
        if eq_sum > envelope.effective_max_equity and eq_sum > 0:
            w[eq_idx] *= (envelope.effective_max_equity * 0.95) / eq_sum

        for sec in self._sectors:
            sec_idx = [i for i in eligible_idx if self.assets[i].sector == sec]
            sec_sum = float(np.sum(w[sec_idx])) if sec_idx else 0.0
            if sec_sum > ips_max_sector and sec_sum > 0:
                w[sec_idx] *= (ips_max_sector * 0.95) / sec_sum

        port_dur = float(np.dot(w, self._dur_vec))
        if port_dur > envelope.effective_max_duration and port_dur > 0:
            fi_idx = [i for i in eligible_idx if self.assets[i].modified_duration > 0]
            w[fi_idx] *= (envelope.effective_max_duration * 0.95) / port_dur

        total = float(np.sum(w))
        if total > max_invested and total > 0:
            w *= max_invested / total

        return np.clip(w, 0.0, 1.0)

    def optimize_weights(
        self,
        account: AccountState,
        current_weights: Dict[str, float],
        envelope: SuitabilityEnvelope,
        regime_signal: MarketRegimeSignal,
    ) -> Dict[str, float]:
        ips = account.ips
        w_curr = np.array([current_weights.get(aid, 0.0) for aid in self.asset_ids], dtype=np.float64)
        eligible_idx = [i for i, aid in enumerate(self.asset_ids) if aid in envelope.eligible_asset_ids]

        if not eligible_idx:
            return {aid: 0.0 for aid in self.asset_ids}

        mu = regime_signal.expected_returns
        cov = regime_signal.cov_matrix
        lam = envelope.effective_risk_aversion
        gamma = self.turnover_penalty

        # Safety margin inside hard compliance bounds (prevents price-tick edge breaches)
        margin = 0.005
        max_invested = max(0.0, 1.0 - envelope.effective_min_cash - margin)
        max_issuer = max(0.0, ips.max_single_issuer_weight - margin)
        max_sector = max(0.0, ips.max_sector_weight - margin)
        max_equity = (
            max(0.0, envelope.effective_max_equity - margin)
            if envelope.effective_max_equity > margin
            else envelope.effective_max_equity
        )
        max_duration = max(0.0, envelope.effective_max_duration - 0.05)

        w0 = self._feasible_fallback(eligible_idx, envelope, max_issuer, max_sector, cov)

        def objective(w: np.ndarray) -> float:
            diff = w - w_curr
            return -(float(mu @ w) - 0.5 * lam * float(w @ (cov @ w)) - gamma * float(diff @ diff))

        def jac(w: np.ndarray) -> np.ndarray:
            return -(mu - lam * (cov @ w) - 2.0 * gamma * (w - w_curr))

        bounds = [
            (0.0, max_issuer if aid in envelope.eligible_asset_ids else 0.0)
            for aid in self.asset_ids
        ]

        # Exact analytical Jacobians on all linear constraints eliminate finite-difference overhead
        constraints = [
            {
                "type": "ineq",
                "fun": lambda w, mi=max_invested, ones=self._ones: mi - float(ones @ w),
                "jac": lambda w, neg=self._neg_ones: neg,
            },
        ]

        if self._has_equity:
            constraints.append(
                {
                    "type": "ineq",
                    "fun": lambda w, m=self._eq_mask, me=max_equity: me - float(m @ w),
                    "jac": lambda w, neg=self._neg_eq_mask: neg,
                }
            )

        for _, mask, neg_mask in self._sector_masks:
            constraints.append(
                {
                    "type": "ineq",
                    "fun": lambda w, m=mask, ms=max_sector: ms - float(m @ w),
                    "jac": lambda w, neg=neg_mask: neg,
                }
            )

        if self._has_duration:
            constraints.append(
                {
                    "type": "ineq",
                    "fun": lambda w, d=self._dur_vec, md=max_duration: md - float(d @ w),
                    "jac": lambda w, neg=self._neg_dur_vec: neg,
                }
            )

        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Values in x were outside bounds", category=RuntimeWarning)
            res = minimize(
                objective,
                w0,
                method="SLSQP",
                jac=jac,
                bounds=bounds,
                constraints=constraints,
                options={"maxiter": 40, "ftol": 1e-5, "disp": False},
            )

        w_opt = res.x if (res.success and np.all(np.isfinite(res.x))) else w0
        w_opt = np.clip(w_opt, 0.0, max_issuer)
        for i, aid in enumerate(self.asset_ids):
            if aid not in envelope.eligible_asset_ids:
                w_opt[i] = 0.0

        return {aid: float(w_opt[i]) for i, aid in enumerate(self.asset_ids)}

    def propose_orders(
        self,
        account: AccountState,
        snapshot: MarketSnapshot,
        envelope: SuitabilityEnvelope,
        regime_signal: MarketRegimeSignal,
        force_rebalance: bool = False,
    ) -> List[ProposedOrder]:
        nav = account.nav(snapshot.prices)
        if nav <= ZERO:
            return []

        current_weights = account.weights(snapshot.prices)
        cash_w = account.cash_weight(snapshot.prices)
        ips = account.ips

        needs_action = (
            force_rebalance
            or bool(envelope.mandatory_liquidations)
            or cash_w < envelope.effective_min_cash
            or envelope.circuit_breaker_active
        )

        if not needs_action:
            eq_w = sum(
                w for aid, w in current_weights.items()
                if self.asset_map[aid].asset_class == AssetClass.EQUITY
            )
            dur = sum(
                w * self.asset_map[aid].modified_duration
                for aid, w in current_weights.items()
            )
            if eq_w > envelope.effective_max_equity or dur > envelope.effective_max_duration:
                needs_action = True
            elif any(w > ips.max_single_issuer_weight for w in current_weights.values()):
                needs_action = True
            else:
                sec_totals: Dict[str, float] = {}
                for aid, w in current_weights.items():
                    sec = self.asset_map[aid].sector
                    sec_totals[sec] = sec_totals.get(sec, 0.0) + w
                if any(v > ips.max_sector_weight for v in sec_totals.values()):
                    needs_action = True

        if not needs_action and snapshot.day % 5 != 0:
            return []

        target_weights = self.optimize_weights(account, current_weights, envelope, regime_signal)

        l1_drift = sum(abs(target_weights.get(aid, 0.0) - current_weights.get(aid, 0.0)) for aid in self.asset_ids)
        if not needs_action and l1_drift < ips.rebalance_drift_threshold and snapshot.day > 0:
            return []

        orders: List[ProposedOrder] = []
        seq = 0

        # 1. Mandatory liquidations first (full position exit)
        for aid in sorted(envelope.mandatory_liquidations):
            units = account.holdings.get(aid, ZERO)
            if units > ZERO:
                seq += 1
                orders.append(
                    ProposedOrder(
                        idempotency_key=f"D{snapshot.day:04d}-{ips.account_id}-{seq:03d}",
                        day=snapshot.day,
                        account_id=ips.account_id,
                        asset_id=aid,
                        side=OrderSide.SELL,
                        units=units,
                        limit_price=snapshot.prices[aid],
                        reason="MANDATORY_SUITABILITY_LIQUIDATION",
                    )
                )

        # 2. Target weight adjustments (SELLs before BUYs)
        deltas: List[tuple[str, Decimal]] = []
        for aid in self.asset_ids:
            if aid in envelope.mandatory_liquidations:
                continue
            target_val = Decimal(str(target_weights.get(aid, 0.0))) * nav
            curr_units = account.holdings.get(aid, ZERO)
            curr_val = curr_units * snapshot.prices[aid]
            delta_val = target_val - curr_val
            if abs(delta_val) < nav * Decimal("0.0025"):
                continue
            deltas.append((aid, delta_val))

        for aid, delta_val in deltas:
            if delta_val < ZERO:
                price = snapshot.prices[aid]
                sell_units = (abs(delta_val) / price).quantize(QUANT_UNITS, rounding=ROUND_DOWN)
                sell_units = min(sell_units, account.holdings.get(aid, ZERO))
                if sell_units > ZERO:
                    seq += 1
                    orders.append(
                        ProposedOrder(
                            idempotency_key=f"D{snapshot.day:04d}-{ips.account_id}-{seq:03d}",
                            day=snapshot.day,
                            account_id=ips.account_id,
                            asset_id=aid,
                            side=OrderSide.SELL,
                            units=sell_units,
                            limit_price=price,
                            reason="REBALANCE_SELL" if not envelope.circuit_breaker_active else "CIRCUIT_BREAKER_DERISK",
                        )
                    )

        for aid, delta_val in deltas:
            if delta_val > ZERO:
                price = snapshot.prices[aid]
                buy_units = (delta_val / price).quantize(QUANT_UNITS, rounding=ROUND_DOWN)
                if buy_units > ZERO:
                    seq += 1
                    orders.append(
                        ProposedOrder(
                            idempotency_key=f"D{snapshot.day:04d}-{ips.account_id}-{seq:03d}",
                            day=snapshot.day,
                            account_id=ips.account_id,
                            asset_id=aid,
                            side=OrderSide.BUY,
                            units=buy_units,
                            limit_price=price,
                            reason="REBALANCE_BUY",
                        )
                    )

        return orders
