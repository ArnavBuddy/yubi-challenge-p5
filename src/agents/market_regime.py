"""Agent 1: Market Regime & Macro Risk Agent.

Tracks rolling asset returns, computes positive-definite shrunk covariance matrices,
detects market stress regimes, and flags live credit rating downgrades.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Set

import numpy as np

from src.models.domain import Asset, AssetClass, CreditRating, MarketRegime, MarketSnapshot


@dataclass(frozen=True)
class MarketRegimeSignal:
    day: int
    regime: MarketRegime
    asset_ids: List[str]
    expected_returns: np.ndarray     # Annualized expected returns vector (N,)
    cov_matrix: np.ndarray           # Annualized shrunk covariance matrix (N, N)
    realized_equity_vol: float       # Annualized rolling equity vol
    downgraded_assets: Set[str]      # Assets downgraded on or before current day vs initial rating
    newly_downgraded: Set[str]       # Assets downgraded specifically on this day


class MarketRegimeAgent:
    """Computes regime classification and robust risk estimates from live market snapshots."""

    def __init__(self, assets: List[Asset], window: int = 30, shrinkage: float = 0.25) -> None:
        self.assets = assets
        self.asset_ids = [a.asset_id for a in assets]
        self.asset_map = {a.asset_id: a for a in assets}
        self.window = window
        self.shrinkage = shrinkage
        self._return_history: Deque[np.ndarray] = deque(maxlen=window)
        self._prev_ratings: Dict[str, CreditRating] = {a.asset_id: a.credit_rating for a in assets}
        self._initial_ratings: Dict[str, CreditRating] = {a.asset_id: a.credit_rating for a in assets}
        self._equity_indices = [
            i for i, a in enumerate(assets) if a.asset_class == AssetClass.EQUITY
        ]
        self._corp_indices = [
            i for i, a in enumerate(assets) if a.asset_class == AssetClass.CORPORATE_BOND
        ]

    def observe(self, snapshot: MarketSnapshot) -> MarketRegimeSignal:
        ret_vec = np.array([snapshot.returns.get(aid, 0.0) for aid in self.asset_ids], dtype=np.float64)
        self._return_history.append(ret_vec)

        newly_downgraded: Set[str] = set()
        downgraded_assets: Set[str] = set()
        for aid in self.asset_ids:
            curr_r = snapshot.ratings[aid]
            if curr_r < self._prev_ratings[aid]:
                newly_downgraded.add(aid)
            if curr_r < self._initial_ratings[aid]:
                downgraded_assets.add(aid)
            self._prev_ratings[aid] = curr_r

        n = len(self.asset_ids)
        base_mu = np.array([self.asset_map[aid].expected_return for aid in self.asset_ids], dtype=np.float64)
        base_vol = np.array([self.asset_map[aid].base_volatility for aid in self.asset_ids], dtype=np.float64)

        if len(self._return_history) < 10:
            cov = np.diag(base_vol ** 2)
            eq_vol = float(np.mean(base_vol[self._equity_indices])) if self._equity_indices else 0.15
            regime = MarketRegime.NORMAL
            mu = base_mu.copy()
        else:
            mat = np.vstack(self._return_history)  # (T, N)
            sample_cov = np.cov(mat, rowvar=False) * 252.0
            if sample_cov.ndim == 0:
                sample_cov = np.array([[float(sample_cov)]])
            diag_cov = np.diag(np.maximum(np.diag(sample_cov), 1e-6))
            # Ledoit-Wolf-style diagonal shrinkage guarantees positive-definiteness
            cov = (1.0 - self.shrinkage) * sample_cov + self.shrinkage * diag_cov
            cov += np.eye(n) * 1e-6

            eq_returns = mat[:, self._equity_indices].mean(axis=1) if self._equity_indices else mat.mean(axis=1)
            eq_vol = float(np.std(eq_returns) * np.sqrt(252.0))
            recent_5d_eq = float(np.sum(eq_returns[-5:]))

            corp_returns = mat[:, self._corp_indices].mean(axis=1) if self._corp_indices else np.zeros(len(mat))
            recent_5d_corp = float(np.sum(corp_returns[-5:]))

            if recent_5d_eq <= -0.07 or eq_vol >= 0.35:
                regime = MarketRegime.CRASH
            elif newly_downgraded or recent_5d_corp <= -0.03:
                regime = MarketRegime.CREDIT_STRESS
            elif eq_vol >= 0.22:
                regime = MarketRegime.HIGH_VOLATILITY
            else:
                regime = MarketRegime.NORMAL

            # Blend prior expected returns with short-horizon momentum/regime haircut
            emp_mu = np.mean(mat, axis=0) * 252.0
            mu = 0.75 * base_mu + 0.25 * np.clip(emp_mu, -0.25, 0.30)
            if regime == MarketRegime.CRASH:
                for idx in self._equity_indices:
                    mu[idx] -= 0.04
            elif regime == MarketRegime.CREDIT_STRESS:
                for idx in self._corp_indices:
                    mu[idx] -= 0.02

        return MarketRegimeSignal(
            day=snapshot.day,
            regime=regime,
            asset_ids=self.asset_ids,
            expected_returns=mu,
            cov_matrix=cov,
            realized_equity_vol=eq_vol,
            downgraded_assets=downgraded_assets,
            newly_downgraded=newly_downgraded,
        )
