"""Asset universe and heterogeneous 50-client account generator.

Models a realistic Yubi Wealth multi-asset ecosystem spanning sovereign bonds,
investment-grade & high-yield corporate bonds, money market instruments, equities, and gold.
"""

from __future__ import annotations

from decimal import Decimal
from typing import List, Set

import numpy as np

from src.models.domain import (
    AccountState,
    Asset,
    AssetClass,
    ClientIPS,
    CreditRating,
    RiskProfile,
    d_money,
)


def build_default_universe() -> List[Asset]:
    """Returns a 16-instrument multi-asset universe with realistic duration, ratings, and liquidity."""
    return [
        # Sovereign & Money Market
        Asset("TBILL_91D", "91-Day Sovereign T-Bill", AssetClass.MONEY_MARKET, "SOVEREIGN", CreditRating.SOV, 0.25, 0.068, 0.008, 0.068, Decimal("500000"), 1.0),
        Asset("LIQ_MMF", "Overnight Liquid Money Market", AssetClass.MONEY_MARKET, "SOVEREIGN", CreditRating.SOV, 0.10, 0.065, 0.005, 0.065, Decimal("800000"), 0.5),
        Asset("GSEC_5Y", "5Y Sovereign G-Sec Bond", AssetClass.SOVEREIGN_BOND, "SOVEREIGN", CreditRating.SOV, 4.10, 0.071, 0.042, 0.071, Decimal("400000"), 2.0),
        Asset("GSEC_10Y", "10Y Sovereign G-Sec Bond", AssetClass.SOVEREIGN_BOND, "SOVEREIGN", CreditRating.SOV, 7.20, 0.073, 0.068, 0.074, Decimal("400000"), 2.5),
        # AAA Corporate Bonds
        Asset("CORP_PSU_AAA", "National Grid PSU AAA Bond", AssetClass.CORPORATE_BOND, "UTILITIES", CreditRating.AAA, 3.80, 0.077, 0.045, 0.078, Decimal("250000"), 4.0),
        Asset("CORP_BANK_AAA", "Premier Bank AAA Senior Bond", AssetClass.CORPORATE_BOND, "BFSI", CreditRating.AAA, 3.20, 0.078, 0.043, 0.079, Decimal("250000"), 4.0),
        Asset("CORP_TECH_AAA", "Apex Cloud AAA Debenture", AssetClass.CORPORATE_BOND, "TECH", CreditRating.AAA, 2.90, 0.076, 0.040, 0.077, Decimal("200000"), 4.5),
        # AA Corporate Bonds
        Asset("CORP_INFRA_AA", "Metro Infra AA Secured NCD", AssetClass.CORPORATE_BOND, "INFRA", CreditRating.AA, 4.60, 0.088, 0.062, 0.089, Decimal("180000"), 6.0),
        Asset("CORP_NBFC_AA", "CreditFin NBFC AA Bond", AssetClass.CORPORATE_BOND, "BFSI", CreditRating.AA, 3.40, 0.091, 0.068, 0.092, Decimal("180000"), 6.5),
        Asset("CORP_ENER_AA", "HydroPower Energy AA Bond", AssetClass.CORPORATE_BOND, "ENERGY", CreditRating.AA, 5.10, 0.089, 0.065, 0.090, Decimal("160000"), 6.0),
        # A & BBB Corporate Bonds
        Asset("CORP_AUTO_A", "Velocity Auto A+ Bond", AssetClass.CORPORATE_BOND, "AUTO", CreditRating.A, 3.60, 0.102, 0.085, 0.103, Decimal("120000"), 9.0),
        Asset("CORP_RE_BBB", "UrbanRealty BBB+ High-Yield NCD", AssetClass.CORPORATE_BOND, "REALTY", CreditRating.BBB, 4.20, 0.118, 0.115, 0.116, Decimal("90000"), 14.0),
        # Equities & Gold
        Asset("EQ_LARGE", "Nifty 50 Large-Cap Equity ETF", AssetClass.EQUITY, "BROAD_EQUITY", CreditRating.SOV, 0.0, 0.0, 0.165, 0.125, Decimal("500000"), 3.0),
        Asset("EQ_MID", "Mid-Cap Growth Equity ETF", AssetClass.EQUITY, "MIDCAP_EQUITY", CreditRating.SOV, 0.0, 0.0, 0.225, 0.148, Decimal("350000"), 5.0),
        Asset("EQ_FIN", "Banking & Financial Equity ETF", AssetClass.EQUITY, "BFSI", CreditRating.SOV, 0.0, 0.0, 0.205, 0.135, Decimal("350000"), 4.0),
        Asset("GOLD_ETF", "Sovereign Gold ETF", AssetClass.GOLD, "COMMODITIES", CreditRating.SOV, 0.0, 0.0, 0.130, 0.088, Decimal("400000"), 3.5),
    ]


def generate_client_accounts(num_accounts: int = 50, seed: int = 42) -> List[AccountState]:
    """Generates `num_accounts` heterogeneous client accounts with distinct IPS constraints."""
    rng = np.random.default_rng(seed)
    profiles = [
        RiskProfile.CONSERVATIVE,
        RiskProfile.MODERATE,
        RiskProfile.GROWTH,
        RiskProfile.AGGRESSIVE,
    ]
    # Distribution across 50 clients: ~24% Conservative, ~30% Moderate, ~26% Growth, ~20% Aggressive
    weights = [0.24, 0.30, 0.26, 0.20]

    accounts: List[AccountState] = []
    for i in range(num_accounts):
        acc_id = f"ACC-{i + 1:03d}"
        profile = profiles[int(rng.choice(len(profiles), p=weights))]
        initial_cash = d_money(round(float(rng.uniform(1_000_000, 15_000_000)), 2))

        # Optional ESG or client-specific sector restrictions
        restricted: Set[str] = set()
        if i % 5 == 0:
            restricted.add("ENERGY")
        if i % 7 == 0:
            restricted.add("REALTY")

        if profile == RiskProfile.CONSERVATIVE:
            ips = ClientIPS(
                account_id=acc_id,
                client_name=f"Client {i + 1:03d} (Conservative Treasury)",
                risk_profile=profile,
                risk_aversion=8.0 + float(rng.uniform(0.0, 2.0)),
                min_credit_rating=CreditRating.AA,
                allowed_asset_classes={
                    AssetClass.SOVEREIGN_BOND,
                    AssetClass.CORPORATE_BOND,
                    AssetClass.MONEY_MARKET,
                    AssetClass.GOLD,
                },
                restricted_sectors=restricted,
                max_equity_weight=0.0,
                max_single_issuer_weight=0.22,
                max_sector_weight=0.45,
                max_portfolio_duration=3.8,
                min_cash_weight=0.08,
                max_drawdown_limit=0.06,
            )
        elif profile == RiskProfile.MODERATE:
            ips = ClientIPS(
                account_id=acc_id,
                client_name=f"Client {i + 1:03d} (Balanced Wealth)",
                risk_profile=profile,
                risk_aversion=4.5 + float(rng.uniform(0.0, 1.5)),
                min_credit_rating=CreditRating.A,
                allowed_asset_classes={
                    AssetClass.SOVEREIGN_BOND,
                    AssetClass.CORPORATE_BOND,
                    AssetClass.MONEY_MARKET,
                    AssetClass.EQUITY,
                    AssetClass.GOLD,
                },
                restricted_sectors=restricted,
                max_equity_weight=0.35,
                max_single_issuer_weight=0.22,
                max_sector_weight=0.40,
                max_portfolio_duration=5.0,
                min_cash_weight=0.06,
                max_drawdown_limit=0.10,
            )
        elif profile == RiskProfile.GROWTH:
            ips = ClientIPS(
                account_id=acc_id,
                client_name=f"Client {i + 1:03d} (Growth HNI)",
                risk_profile=profile,
                risk_aversion=2.5 + float(rng.uniform(0.0, 1.0)),
                min_credit_rating=CreditRating.BBB,
                allowed_asset_classes={
                    AssetClass.SOVEREIGN_BOND,
                    AssetClass.CORPORATE_BOND,
                    AssetClass.MONEY_MARKET,
                    AssetClass.EQUITY,
                    AssetClass.GOLD,
                },
                restricted_sectors=restricted,
                max_equity_weight=0.60,
                max_single_issuer_weight=0.25,
                max_sector_weight=0.42,
                max_portfolio_duration=6.5,
                min_cash_weight=0.05,
                max_drawdown_limit=0.16,
            )
        else:
            ips = ClientIPS(
                account_id=acc_id,
                client_name=f"Client {i + 1:03d} (Aggressive Alpha)",
                risk_profile=profile,
                risk_aversion=1.4 + float(rng.uniform(0.0, 0.6)),
                min_credit_rating=CreditRating.BBB,
                allowed_asset_classes={
                    AssetClass.SOVEREIGN_BOND,
                    AssetClass.CORPORATE_BOND,
                    AssetClass.MONEY_MARKET,
                    AssetClass.EQUITY,
                    AssetClass.GOLD,
                },
                restricted_sectors=restricted,
                max_equity_weight=0.80,
                max_single_issuer_weight=0.28,
                max_sector_weight=0.45,
                max_portfolio_duration=7.5,
                min_cash_weight=0.04,
                max_drawdown_limit=0.22,
            )

        accounts.append(
            AccountState(
                ips=ips,
                cash=initial_cash,
                high_water_mark=initial_cash,
            )
        )

    return accounts
